"""Actual integer binary64 arithmetic proof on Metal; no backend selection."""
import argparse
import hashlib
import json
import pathlib
import platform
import subprocess
import tempfile

ROOT=pathlib.Path(__file__).resolve().parents[1]
HEADER=ROOT/'native/textile_gpu/metal_binary64.hpp'

DRIVER=r"""
#include <cstdint>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <random>
#include <vector>
#include <chrono>
#define LOC
""" 
MAIN=r"""
static double d(uint64_t a){double x;memcpy(&x,&a,8);return x;}
static uint64_t b(double a){uint64_t x;memcpy(&x,&a,8);return x;}
#ifdef RUN_METAL
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
static std::vector<uint64_t> metal(const char* text,const std::vector<uint64_t>& input,double& seconds){
 @autoreleasepool{
   id<MTLDevice> gpu=MTLCreateSystemDefaultDevice();if(!gpu)exit(2);
   MTLCompileOptions* opts=[MTLCompileOptions new];opts.fastMathEnabled=NO;NSError* err=nil;
   id<MTLLibrary> lib=[gpu newLibraryWithSource:[NSString stringWithUTF8String:text] options:opts error:&err];
   if(!lib){fprintf(stderr,"%s\n",err.localizedDescription.UTF8String);exit(3);}
   id<MTLFunction> fn=[lib newFunctionWithName:@"basic"];
   id<MTLComputePipelineState> pipe=[gpu newComputePipelineStateWithFunction:fn error:&err];
   if(!pipe){fprintf(stderr,"%s\n",err.localizedDescription.UTF8String);exit(4);}
   id<MTLBuffer> in=[gpu newBufferWithBytes:input.data() length:input.size()*8 options:MTLResourceStorageModeShared];
   id<MTLBuffer> out=[gpu newBufferWithLength:input.size()/2*6*8 options:MTLResourceStorageModeShared];
   id<MTLCommandQueue> queue=[gpu newCommandQueue];id<MTLCommandBuffer> cmd=[queue commandBuffer];id<MTLComputeCommandEncoder> enc=[cmd computeCommandEncoder];
   if(!in||!out||!enc)exit(5);
   [enc setComputePipelineState:pipe];[enc setBuffer:in offset:0 atIndex:0];[enc setBuffer:out offset:0 atIndex:1];
   [enc dispatchThreads:MTLSizeMake(input.size()/2,1,1) threadsPerThreadgroup:MTLSizeMake(pipe.threadExecutionWidth,1,1)];
   [enc endEncoding];auto first=std::chrono::steady_clock::now();[cmd commit];[cmd waitUntilCompleted];
   if(cmd.status!=MTLCommandBufferStatusCompleted){fprintf(stderr,"%s\n",cmd.error.localizedDescription.UTF8String);exit(6);}
   seconds=std::chrono::duration<double>(std::chrono::steady_clock::now()-first).count();
   fprintf(stderr,"%s\n",gpu.name.UTF8String);auto p=static_cast<const uint64_t*>(out.contents);return {p,p+input.size()/2*6};
 }
}
#endif
int main(int argc,char** argv){
 const int count=atoi(argv[1]);std::mt19937_64 gen(419);std::vector<uint64_t> input,reference;unsigned bad[6]={},gpuBad[6]={};
 auto test=[&](uint64_t a,uint64_t c){
   auto x=Soft64::raw(a),y=Soft64::raw(c);
   Soft64 soft[]={x+y,x-y,x*y,x/y,softSqrt(x),softFloor(x)};
   double values[]={d(a)+d(c),d(a)-d(c),d(a)*d(c),d(a)/d(c),std::sqrt(d(a)),std::floor(d(a))};
   input.push_back(a);input.push_back(c);
   for(int op=0;op<6;op++){
     reference.push_back(b(values[op]));
     if(std::isnan(values[op])&&soft[op].isNan())continue;
     if(soft[op].bits!=b(values[op]))bad[op]++;
   }
 };
 // Explicit IEEE boundaries, cancellation, infinities, signed zeros,
 // subnormals, maximum finite, halfway round-to-even and near powers.
 uint64_t edge[]={0,0x8000000000000000ULL,1,2,0x000fffffffffffffULL,0x0010000000000000ULL,0x0010000000000001ULL,
   0x3fefffffffffffffULL,0x3ff0000000000000ULL,0x3ff0000000000001ULL,0x3ca0000000000000ULL,
   0x7fefffffffffffffULL,0x7ff0000000000000ULL,0xfff0000000000000ULL,0x7ff8000000000000ULL};
 for(auto a:edge)for(auto c:edge){test(a,c);test(a^0x8000000000000000ULL,c);}
 for(int i=0;i<count;i++)test(gen(),gen());
 double seconds=0;
#ifdef RUN_METAL
 auto gpu=metal(METAL_SOURCE,input,seconds);
 for(size_t i=0;i<reference.size();i++)if(gpu[i]!=reference[i]&&!(std::isnan(d(gpu[i]))&&std::isnan(d(reference[i]))))gpuBad[i%6]++;
#endif
 printf("{\"cases\":%zu,\"cpu\":[%u,%u,%u,%u,%u,%u],\"metal\":[%u,%u,%u,%u,%u,%u],\"metalSeconds\":%.9g}\n",
 input.size()/2,bad[0],bad[1],bad[2],bad[3],bad[4],bad[5],gpuBad[0],gpuBad[1],gpuBad[2],gpuBad[3],gpuBad[4],gpuBad[5],seconds);
}
"""
METAL=r"""
#include <metal_stdlib>
using namespace metal;
#define LOC thread
"""
KERNEL=r"""
kernel void basic(device const ulong* in [[buffer(0)]],device ulong* out [[buffer(1)]],uint id [[thread_position_in_grid]]){
 Soft64 a=Soft64::raw(in[2*id]),b=Soft64::raw(in[2*id+1]);
 Soft64 values[]={a+b,a-b,a*b,a/b,softSqrt(a),softFloor(a)};
 for(uint i=0;i<6;i++)out[6*id+i]=values[i].bits;
}
"""

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--metal',action='store_true')
    ap.add_argument('--cases',type=int,default=500000)
    args=ap.parse_args()
    if args.cases<1:ap.error('need positive fixture count')
    if args.metal and platform.system()!='Darwin':ap.error('requires actual Metal')
    src=HEADER.read_text()
    with tempfile.TemporaryDirectory() as temp:
        p=pathlib.Path(temp);exe=p/'proof';code=p/('proof.mm' if args.metal else 'proof.cpp')
        code.write_text(DRIVER+src+'\n#define METAL_SOURCE R"METAL('+METAL+src+KERNEL+')METAL"\n'+MAIN)
        flags=['-DRUN_METAL','-fobjc-arc','-framework','Foundation','-framework','Metal'] if args.metal else []
        subprocess.run(['c++','-O2','-std=c++17','-ffp-contract=off',*flags,str(code),'-o',str(exe)],check=True)
        proc=subprocess.run([str(exe),str(args.cases)],capture_output=True,text=True)
        if proc.returncode:raise RuntimeError(proc.stderr)
    report=json.loads(proc.stdout);report['sourceSha256']=hashlib.sha256(src.encode()).hexdigest()
    report['metalDevice']=proc.stderr.splitlines()[-1] if args.metal else None
    if not args.metal:report['metal']=None
    report['operations']=['add','subtract','multiply','divide','sqrt','floor']
    print(json.dumps(report,indent=2))
    if any(report['cpu']) or args.metal and any(report['metal']):raise SystemExit(1)

if __name__=='__main__':main()
