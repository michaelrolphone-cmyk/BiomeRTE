"""Differential arithmetic gate for the variational solver. Never selects a backend.

Run from any directory with Python 3.9+ and C++17. On macOS pass --metal to
require an actual hardware run (no substitution). The same local element test
is useful in ordinary CI, where the report is explicitly CPU-only.
"""
import argparse
import array
import hashlib
import json
import math
import pathlib
import platform
import re
import subprocess
import struct
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'native/textile_gpu/solver.cpp'
PRESETS = ROOT / 'web/textile_presets.js'
SOFT64 = ROOT / 'native/textile_gpu/metal_binary64.hpp'

# A float pair carries roughly 48 significand bits. Use explicit product and
# sum residuals. Compare binary32 transcendentals to paired evaluation too.
# Do not treat storage width as arithmetic width.
# Avoid relying on a platform-specific expm1 intrinsic.
EXPM1 = r"""
inline float probeExpm1(float x) {
    if(fabs(x) > .125f) return exp(x)-1.f;
    float v=1.f;
    for(int i=9;i>=2;--i)v=1.f+x*v/float(i);
    return x*v;
}
"""
PAIR = r"""
struct Pair {
    float a,b;
    Pair(float x=0, float y=0) : a(x), b(y) {}
    explicit operator bool() const { return a!=0 || b!=0; }
};
inline Pair renorm(float a,float b) { float s=a+b; return Pair(s,b-(s-a)); }
inline Pair operator+(Pair x,Pair y) {
    float s=x.a+y.a, t=s-x.a;
    return renorm(s,((x.a-(s-t))+(y.a-t))+(x.b+y.b));
}
inline Pair operator-(Pair x) { return Pair(-x.a,-x.b); }
inline Pair operator-(Pair x,Pair y) { return x+(-y); }
inline Pair operator*(Pair x,Pair y) {
    float p=x.a*y.a;
    return renorm(p,fma(x.a,y.a,-p)+(x.a*y.b+x.b*y.a));
}
inline Pair operator/(Pair x,Pair y) {
    float q=x.a/y.a;
    Pair r=x-y*Pair(q);
    return renorm(q,(r.a+r.b)/y.a);
}
inline bool operator<(Pair x,Pair y){return x.a<y.a || (x.a==y.a && x.b<y.b);}
inline bool operator>(Pair x,Pair y){return y<x;}
inline bool operator<=(Pair x,Pair y){return x.a==y.a ? x.b<=y.b : x.a<y.a;}
inline bool operator>=(Pair x,Pair y){return y<=x;}
inline void operator+=(LOC Pair& x,Pair y){ x=x+y; }
inline void operator-=(LOC Pair& x,Pair y){ x=x-y; }
inline void operator*=(LOC Pair& x,Pair y){ x=x*y; }
inline Pair pairedSqrt(Pair x){
    float a=sqrt(x.a);
    if(a==0)return Pair(0);
    Pair e=x-Pair(a)*Pair(a);
    return renorm(a,(e.a+e.b)/(a+a));
}
inline bool pairedFinite(Pair x){return isfinite(x.a) && isfinite(x.b);}
inline Pair pairedFloor(Pair x){
    float a=floor(x.a);
    return Pair(x.a==a && x.b<0 ? a-1 : a);
}
"""
FAST = r"""
inline Pair pairedAtan2(Pair y,Pair x){return Pair(atan2(y.a,x.a));}
inline Pair pairedExp(Pair x){return Pair(exp(x.a));}
inline Pair pairedExpm1(Pair x){return Pair(probeExpm1(x.a));}
"""
# Exponential arguments are nonpositive for the supported physical laws.
# Use range reduction and restore with expm1(2x) = y*(2+y), y=expm1(x).
COMPENSATED = r"""
inline Pair pairedExpm1(Pair x){
    int reductions=0;
    while(fabs(x.a)>.125f && reductions<128){x*=.5f;reductions++;}
    Pair v=1;
    for(int i=14;i>=2;--i)v=1+x*v/Pair(float(i));
    v*=x;
    while(reductions-- > 0)v*=2+v;
    return v;
}
inline Pair pairedExp(Pair x){return 1+pairedExpm1(x);}
inline Pair pairedAtan2(Pair y,Pair x){
    Pair pi(3.1415927410125732f,-8.742277657347586e-8f);
    Pair ax=x<0?-x:x, ay=y<0?-y:y;
    if(!ax && !ay)return Pair(atan2(y.a,x.a));
    bool swapAxes=ay>ax;
    Pair q=swapAxes?ax/ay:ay/ax;
    bool shift=q>.41421356f;
    if(shift)q=(q-1)/(q+1);
    // atan on |q| <= sqrt(2)-1, then undo the octant reductions.
    Pair q2=q*q, a=0;
    for(int i=39;i>0;i-=2)a=1/Pair(float(i))-a*q2;
    a*=q;
    if(shift)a+=pi*.25f;
    if(swapAxes)a=pi*.5f-a;
    if(x<0)a=pi-a;
    return (y<0 || (y.a==0 && signbit(y.a))) ? -a:a;
}
"""


def functions(src, mode):
    """Use actual checked-in kernels. Adjust only address spaces and scalar type."""
    a = src.index('struct Vec {')
    b = src.index('#ifdef __CUDACC__', src.index('static void finalEnergy('))
    code = src[a:b].replace('HD ', '').replace('std::isfinite','isfinite')
    code = re.sub(r'struct Header .*?struct FaceWork', 'struct FaceWork', code, flags=re.S)
    # Ordered contact is a separate path, outside this arithmetic probe.
    code = re.sub(r'#include "[^"]+\.hpp"', '', code)
    # Explicitly exclude the independent contact, swept bounds and device
    # ownership paths from this *shell arithmetic only* fixture.
    code = re.sub(r' const OccupancyGrid\* occupancy=.*?bool occupancyProjected=false;', '', code, flags=re.S)
    code = re.sub(r'static Bounds emptyBounds\(\).*?(?=static void initialFace\()', '', code, flags=re.S)
    code = re.sub(r'static void occupancyTrialPoint\(.*?(?=static void propose\()', '', code, flags=re.S)
    code=code.replace('occupancyTrialPoint(s,i);','').replace('acceptOccupancyTrials(s);','')
    code=code.replace('#ifndef __CUDACC__','').replace('#endif','')

    if '#' in code:
        raise RuntimeError('Inspect new device-specific solver branches before translation')
    code = re.sub(r'\b(const )?(Vec|U|double|Face|Hinge|Material|Incident|FaceWork|HingeWork|Control) *([*&])',
                  r'LOC \1\2\3', code)
    code = code.replace('double', 'Real')
    if mode == 'Soft64':
        # Metal has no double literals. Preserve the exact original binary64
        # constant bits, not a float-converted version.
        def bits(match):
            value=struct.unpack('>Q',struct.pack('>d',float(match[0])))[0]
            return f'Soft64::raw(0x{value:016x}ul)'
        code=re.sub(r'(?<![\w.])(?:\d+\.\d*|\.\d+|\d+[eE][+-]?\d+)(?:[eE][+-]?\d+)?(?![\w.])',bits,code)
        code=code.replace('INFINITY','Soft64::inf(false)').replace('NAN','Soft64::nan()')
        for fn,pretty in [('sqrt','Sqrt'),('atan2','Atan2'),('exp','Exp'),('expm1','Expm1'),('floor','Floor'),('isfinite','Finite'),('fabs','Abs')]:
            code=re.sub(r'\b'+fn+r'\(', 'soft'+pretty+'(',code)
    elif mode != 'double':
        # Keep literal precision identical in the C++ and Metal arithmetic probes.
        code = re.sub(r'(?<![\w.])(\d*\.\d+|\d+e-\d+)(?![\w.])', r'\1f', code)
    if mode == 'float':
        code=code.replace('expm1(', 'probeExpm1(')
    if mode in ('Pair','Compensated'):
        # Preserve the low words even for the initial line step and Armijo constant.
        code = code.replace('.4f','Pair(.4f,-5.9604645663569045e-9f)')
        code = code.replace('1e-4f','Pair(1e-4f,2.526212488436659e-12f)')
        code = code.replace('1e-12f','Pair(1e-12f,3.995802779636629e-21f)')
        for fn in ('sqrt','atan2','exp','expm1','floor','isfinite'):
            pretty = 'Finite' if fn == 'isfinite' else fn.capitalize()
            code = re.sub(r'\b'+fn+r'\(', 'paired'+pretty+'(', code)
    return code


# Two triangles, a shared signed hinge and four real nonlinear node unknowns.
# Same ordering and pass count as device-shell-parity.mjs. The second interval
# reads the actual prior accepted positions and history of the same patch.
SCENE = r"""
static void advance(LOC const Real* input,LOC Real* out) {
    U pos=0;
    Vec p[4],prev[4],predicted[4],old[4],direction[4];
    for(U j=0;j<4;j++){p[j]={input[pos],input[pos+1],input[pos+2]};pos+=3;}
    for(U j=0;j<4;j++){prev[j]={input[pos],input[pos+1],input[pos+2]};pos+=3;}
    Material mat{};
    for(U j=0;j<9;j++)mat.C[j]=input[pos++];
    for(U j=0;j<3;j++)mat.compression[j]=input[pos++];
    for(U j=0;j<3;j++)mat.hardening[j]=input[pos++];
    for(U j=0;j<3;j++)mat.loss[j]=input[pos++];
    mat.relax=input[pos++];mat.relaxTime=input[pos++];mat.viscosity=input[pos++];
    Real k=input[pos++],mass=input[pos++],dt=input[pos++],drag=input[pos++],g=input[pos++];
    Real scale=input[pos++],area=input[pos++];
    Face faces[2]={{{0,1,2},0,{-scale,scale,0},{0,-scale,scale},area},
                   {{0,2,3},0,{0,scale,-scale},{-scale,0,scale},area}};
    Hinge hinge={{0,2,3,1},k,0};
    U offsets[5]={0,3,5,8,10};
    Incident inc[10]={{0,0,0,0},{0,1,0,0},{1,0,0,0},
                      {0,0,1,0},{1,0,3,0},
                      {0,0,2,0},{0,1,1,0},{1,0,1,0},
                      {0,1,2,0},{1,0,2,0}};
    Real inv[4]={1/(2*mass),1/mass,1/(2*mass),1/mass},q[6],diag[4],energy[4];
    for(U j=0;j<6;j++)q[j]=input[pos++];
    FaceWork fw[2];HingeWork hw;Control ctl{};
    Scene scene{4,2,1,faces,&hinge,&mat,offsets,inc,inv,
                p,prev,predicted,old,direction,q,diag,energy,fw,&hw,&ctl,
                dt,g,drag,dt,mat.viscosity};
    U w=0;
    for(U n=0;n<2;n++) {
        ctl=Control{};
        for(U j=0;j<4;j++)predict(scene,j);
        for(U j=0;j<2;j++)initialFace(scene,j);
        initialHinge(scene,0);
        for(U pass=0;pass<6 && !ctl.failure;pass++){
            for(U j=0;j<2;j++)evaluateFace(scene,j,true);
            evaluateHinge(scene,0,true);
            for(U j=0;j<4;j++)gather(scene,j);
            beginLine(scene);
            while(ctl.active){
                for(U j=0;j<4;j++)propose(scene,j);
                for(U j=0;j<2;j++)evaluateFace(scene,j,false);
                evaluateHinge(scene,0,false);
                acceptLine(scene);
            }
            out[w++]=Real(ctl.accepted);out[w++]=Real(ctl.tries);
        }
        if(ctl.failure){out[0]=-1;return;}
        for(U j=0;j<2;j++)history(scene,j);
        finalEnergy(scene);
        if(ctl.failure){out[0]=-1;return;}
        for(U j=0;j<4;j++){out[w++]=p[j].x;out[w++]=p[j].y;out[w++]=p[j].z;}
        for(U j=0;j<6;j++)out[w++]=q[j];
        out[w++]=ctl.newEnergy;out[w++]=ctl.tension;
    }
}
"""
NI, NO = 58, 64


def kernel(src, mode, metal):
    pre = '#include <metal_stdlib>\nusing namespace metal;\n#define LOC thread\n' if metal else '#define LOC\n'
    original=mode
    pre += 'using U=unsigned int;\n'
    if mode == 'Soft64':
        pre += SOFT64.read_text()
    elif mode != 'double':
        pre += EXPM1
    if mode in ('Pair','Compensated'):
        pre += PAIR + (FAST if mode == 'Pair' else COMPENSATED)
        mode='Pair'
    pre += 'using Real='+mode+';\n'
    if mode == 'double':
        pre += '#define PI 3.1415926535897932384626433832795\n'
    elif mode == 'Soft64':
        pre += '#define PI Soft64::raw(0x400921fb54442d18ul)\n'
    elif mode == 'Pair':
        pre += '#define PI Pair(3.1415927410125732f,-8.742277657347586e-8f)\n'
    else:
        pre += '#define PI 3.1415927410125732f\n'
    pre += '#define EPS Soft64::raw(0x3cb0000000000000ul)\n' if mode=='Soft64' else '#define EPS 2.220446049250313e-16f\n'
    pre += functions(src,original) + SCENE
    if mode == 'Soft64':
        if metal:
            return pre+f"""
kernel void runPatch(device const ulong* input [[buffer(0)]],device ulong* output [[buffer(1)]],uint id [[thread_position_in_grid]]) {{
    Real a[{NI}],out[{NO}]{{}};
    for(uint i=0;i<{NI};i++)a[i]=Soft64::raw(input[id*{NI}+i]);
    advance(a,out);
    for(uint i=0;i<{NO};i++)output[id*{NO}+i]=out[i].bits;
}}
"""
        return pre+f"""
static void run(const double* input,double* result){{
    Real a[{NI}],out[{NO}]{{}};
    for(U i=0;i<{NI};i++){{Bits64 b;memcpy(&b,input+i,8);a[i]=Soft64::raw(b);}}
    advance(a,out);
    for(U i=0;i<{NO};i++)memcpy(result+i,&out[i].bits,8);
}}
#undef LOC
#undef PI
#undef EPS
"""
    if metal:
        init = 'input[i].x' if mode == 'float' else 'Pair(input[i].x,input[i].y)'
        emit = 'float2(out[i],0)' if mode == 'float' else 'float2(out[i].a,out[i].b)'
        return pre + f"""
kernel void runPatch(device const float2* inBase [[buffer(0)]],
                     device float2* outBase [[buffer(1)]], uint id [[thread_position_in_grid]]) {{
    device const float2* input=inBase+id*{NI};
    Real a[{NI}],out[{NO}]{{}};
    for(uint i=0;i<{NI};i++)a[i]={init};
    advance(a,out);
    for(uint i=0;i<{NO};i++)outBase[id*{NO}+i]={emit};
}}
"""
    init = {'double':'input[i]', 'float':'float(input[i])',
            'Pair':'Pair(float(input[i]),float(input[i]-double(float(input[i]))))'}[mode]
    emit = 'double(out[i].a)+out[i].b' if mode == 'Pair' else 'double(out[i])'
    return pre+f"""
static void run(const double* input,double* result){{
    Real a[{NI}],out[{NO}]{{}};
    for(U i=0;i<{NI};i++)a[i]={init};
    advance(a,out);
    for(U i=0;i<{NO};i++)result[i]={emit};
}}
#undef LOC
#undef PI
#undef EPS
"""


# Keep production selectors and installed catalogs untouched. Each Metal arm
# must actually compile, dispatch and return a complete finite result buffer.
DRIVER = r"""
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <vector>
using namespace std;
#ifdef RUN_METAL
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
static void metalRun(const char* src,const vector<double>& data,unsigned count,bool raw=false) {
    @autoreleasepool {
        id<MTLDevice> gpu=MTLCreateSystemDefaultDevice();
        if(!gpu) {fprintf(stderr,"No Metal device");exit(2);}
        MTLCompileOptions *opts=[MTLCompileOptions new];
        opts.fastMathEnabled=NO;
        NSError *err=nil;
        id<MTLLibrary> lib=[gpu newLibraryWithSource:[NSString stringWithUTF8String:src] options:opts error:&err];
        if(!lib){fprintf(stderr,"%s\n",err.localizedDescription.UTF8String);exit(3);}
        id<MTLFunction> fn=[lib newFunctionWithName:@"runPatch"];
        id<MTLComputePipelineState> pipeline=[gpu newComputePipelineStateWithFunction:fn error:&err];
        if(!pipeline){fprintf(stderr,"%s\n",err.localizedDescription.UTF8String);exit(4);}
        vector<float> input;
        for(double d:data){float a=float(d);input.push_back(a);input.push_back(float(d-double(a)));}
        id<MTLBuffer> in=raw?[gpu newBufferWithBytes:data.data() length:data.size()*sizeof(double) options:MTLResourceStorageModeShared]:[gpu newBufferWithBytes:input.data() length:input.size()*sizeof(float) options:MTLResourceStorageModeShared];
        id<MTLBuffer> out=[gpu newBufferWithLength:2*count*NO_OUT*sizeof(float) options:MTLResourceStorageModeShared];
        id<MTLCommandQueue> queue=[gpu newCommandQueue];
        id<MTLCommandBuffer> buf=[queue commandBuffer];
        id<MTLComputeCommandEncoder> enc=[buf computeCommandEncoder];
        if(!in||!out||!enc){fprintf(stderr,"No Metal buffer or encoder");exit(5);}
        for(unsigned i=0;i<2*count*NO_OUT;i++)static_cast<float*>(out.contents)[i]=NAN;
        [enc setComputePipelineState:pipeline];
        [enc setBuffer:in offset:0 atIndex:0];
        [enc setBuffer:out offset:0 atIndex:1];
        NSUInteger group=min(pipeline.maxTotalThreadsPerThreadgroup,pipeline.threadExecutionWidth);
        [enc dispatchThreads:MTLSizeMake(count,1,1) threadsPerThreadgroup:MTLSizeMake(group,1,1)];
        [enc endEncoding];[buf commit];[buf waitUntilCompleted];
        if(buf.status!=MTLCommandBufferStatusCompleted){fprintf(stderr,"%s\n",buf.error.localizedDescription.UTF8String);exit(6);}
        fprintf(stderr,"%s\n",gpu.name.UTF8String);
        auto p=static_cast<const float*>(out.contents);
        for(unsigned i=0;i<count*NO_OUT;i++){
            double d;if(raw)memcpy(&d,p+2*i,8);else d=double(p[2*i])+p[2*i+1];fwrite(&d,sizeof(d),1,stdout);
        }
    }
}
#endif
"""
MODES = ['double', 'float', 'Pair', 'Compensated', 'Soft64']


def harness(src, metal):
    code = f'#define NO_OUT {NO}\n'+DRIVER
    for m in MODES:
        code += 'namespace arm'+m+' {\n'+kernel(src,m,False)+'\n}\n'
    code += f"""
int main(int argc,char** argv) {{
    const unsigned count=atoi(argv[1]);vector<double> data(count*{NI});
    if(fread(data.data(),sizeof(double),data.size(),stdin)!=data.size())return 1;
    for(auto run: {{armdouble::run,armfloat::run,armPair::run,armCompensated::run,armSoft64::run}}){{
        for(unsigned i=0;i<count;i++){{
            double values[{NO}];run(data.data()+i*{NI},values);
            fwrite(values,sizeof(double),{NO},stdout);
        }}
    }}
"""
    if metal:
        for mode in MODES[1:]:
            code += 'metalRun(R"METAL('+kernel(src,mode,True)+')METAL", data, count, '+('true' if mode=='Soft64' else 'false')+');\n'
    return code+'return 0;}\n'


def cases():
    presets = json.loads(re.sub(r',\s*}', '}', PRESETS.read_text().split('export const PRESETS = ',1)[1].split(';',1)[0]))
    for name in ['cotton','denim','jersey']:
        mat=presets[name]
        r=mat['response']
        for world in [0., 1.6, 7.5]:
            for length in [0.005,0.02]:
                for strain in [0., 1e-8, 0.027, -0.045]:
                    for dt in [1/240,1/60]:
                        p=[]
                        for i,j in [(0,0),(1,0),(1,1),(0,1)]:
                            p.extend([world+length*(i*(1+strain)+j*strain*0.3),
                                      world+length*j*(1-strain*.1),
                                      -world+length*(i*j*strain*2.5)])
                        prev=[x+(1e-5,0.,-2e-5)[j%3] for j,x in enumerate(p)]
                        area=length*length*.5
                        row=[*p,*prev,*sum(r['membrane'],[]),*r['compression'],*r['hardening'],
                             *r.get('tensileSoftening',[0.]*3),r['relaxationFraction'],r['relaxationTime'],
                             r['viscosity'],r['bending'][0][0],mat['density']*area/3,dt,r['drag'],
                             9.81,1/length,area,*([strain*.5,0.,strain*.15]*2)]
                        if len(row)!=NI:
                            raise ValueError('Material schema changed')
                        yield row


def compare(base,trial):
    err=[0.]*4
    paths=0
    for off in range(0,len(base),NO//2):
        a=base[off:off+NO//2]
        b=trial[off:off+NO//2]
        if a[0]<0 or b[0]<0 or not all(map(math.isfinite,[*a,*b])):
            raise ValueError('Invalid patch result')
        paths+=a[:12]!=b[:12]
        for i,(lo,hi) in enumerate([(12,24),(24,30),(30,31),(31,32)]):
            err[i]=max(err[i],max(abs(x-y) for x,y in zip(a[lo:hi],b[lo:hi])))
    return dict(zip(['maxPositionM','maxHistory','maxEnergyJ','maxTension'],err),
                linePathDifferences=paths,
                passesShellParity=paths==0 and err[0]<1e-12 and err[1]<1e-12 and err[2]<1e-10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metal', action='store_true')
    metal = parser.parse_args().metal
    if metal and platform.system()!='Darwin':
        parser.error('--metal requires macOS and Metal hardware')
    rows = list(cases())
    src = SOURCE.read_text()
    with tempfile.TemporaryDirectory() as td:
        path = pathlib.Path(td)
        exe = path/'run'
        binary = path/('probe.mm' if metal else 'probe.cpp')
        binary.write_text(harness(src,metal))
        flags = (['-DRUN_METAL','-fobjc-arc','-framework','Foundation','-framework','Metal'] if metal else [])
        subprocess.run(['c++','-std=c++17','-ffp-contract=off','-O2',*flags,str(binary),'-o',str(exe)],check=True)
        proc = subprocess.run([str(exe),str(len(rows))],input=array.array('d',sum(rows,[])).tobytes(),capture_output=True)
        if proc.returncode:
            raise RuntimeError(proc.stderr.decode())
    result = array.array('d',proc.stdout)
    count = len(rows)*NO
    names = ['cpuFloat32','cpuFloatPair','cpuCompensated','cpuSoft64'] + (['metalFloat32','metalFloatPair','metalCompensated','metalSoft64'] if metal else [])
    if len(result)!=count*(len(names)+1):
        raise ValueError('Incomplete precision comparison')
    info = dict(scope='Synthetic variational patches only, two intervals per patch. No contact, enrolled or timing claim.',
                sourceSha256=hashlib.sha256(src.encode()).hexdigest(),
                patchCount=len(rows),intervalCount=len(rows)*2,system=platform.system(),
                arch=platform.machine(),metalDevice=proc.stderr.decode().splitlines()[-1] if metal else None)
    for i,name in enumerate(names,1):
        info[name]=compare(result[:count],result[count*i:count*(i+1)])
    print(json.dumps(info,indent=2,allow_nan=False))


if __name__=='__main__':
    main()
