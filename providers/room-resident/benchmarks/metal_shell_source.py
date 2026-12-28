"""Generate the actual shared native binary64 shell functions for global Metal buffers.

Only address-space annotations, exact scalar representation, and Metal
entry points are adapted. No physical constitutive expression is copied
or replaced. The current source's occupancy/contact functions remain
explicitly outside this shell-only generator.
"""
import argparse
import pathlib
import re
import struct
import metal_precision as probe

def scalar(code):
    code=code.replace('HD ','').replace('double','Real').replace('std::isfinite','isFinite')
    def bits(m):
        value=struct.unpack('>Q',struct.pack('>d',float(m[0])))[0]
        return f'Soft64::raw(0x{value:016x}ul)'
    code=re.sub(r'(?<![\w.])(?:\d+\.\d*|\.\d+|\d+[eE][+-]?\d+)(?:[eE][+-]?\d+)?(?![\w.])',bits,code)
    code=code.replace('INFINITY','Soft64::inf(false)').replace('NAN','Soft64::nan()').replace('constexpr Real','const Real')
    for fn,pretty in [('sqrt','Sqrt'),('atan2','Atan2'),('exp','Exp'),('expm1','Expm1'),('floor','Floor'),('ceil','Ceil'),('hypot','Hypot'),('log1p','Log1p'),('fabs','Abs')]:
        code=re.sub(r'\b'+fn+r'\(', 'soft'+pretty+'(',code)
    return code

def ordered_contact():
    code=(probe.ROOT/'native/textile_gpu/ordered_contact.hpp').read_text().split('// Candidate storage is a device workspace')[0]
    code=scalar(code)
    # Every ContactScene address belongs to the shared persistent arena.
    start=code.index('struct ContactScene {');end=code.index('};',start)+2
    scene=code[start:end]
    scene=re.sub(r'\b(const )?(Vec|U|Real|EdgeIds|ContactNode|Bounds|ContactStats)\s*\*',r'device \1\2*',scene)
    # Narrow-phase scratch is private to the exact ordered traversal.
    head=code[:start];tail=code[end:]
    tail=re.sub(r'\b(const )?(Vec|U|Real|ContactNode|Bounds)\s*([*&])',r'thread \1\2\3',tail)
    for a,b in [('thread const ContactNode* nodes','device const ContactNode* nodes'),('thread Bounds* out','device Bounds* out'),('thread const ContactNode* tree','device const ContactNode* tree'),('thread const Bounds* boxes','device const Bounds* boxes')]:
        tail=tail.replace(a,b)
    return head+scene+tail

def device_scene(code,name,types):
    start=code.index('struct '+name+' {');end=code.index('};',start)+2
    scene=code[start:end]
    scene=re.sub(r'\b(const )?('+types+r')\s*\*',r'device \1\2*',scene)
    return code[:start]+scene+code[end:]

def kinematic_contact():
    code=scalar((probe.ROOT/'native/textile_gpu/kinematic_contact.hpp').read_text())
    code=re.sub(r'#ifdef __CUDACC__.*?#endif','',code,flags=re.S)
    code=re.sub(r'\b(const )?(Vec|U|Real|CapsuleInput|Face|EdgeIds|Bounds|KinematicStats|ContactStats)\s*([*&])',r'thread \1\2\3',code)
    # The scene's pointers are device; local narrow-phase ids/weights are thread.
    code=code.replace('struct CapsuleScene {','struct CapsuleScene {')
    a=code.index('struct CapsuleScene {');b=code.index('};',a)+2
    scene=code[a:b].replace('thread ','device ')
    code=code[:a]+scene+code[b:]
    code=code.replace('thread const CapsuleInput& shape','device const CapsuleInput& shape').replace('thread U& rank=s.ranks','device U& rank=s.ranks')
    code=code.replace('thread const U* f=s.materialFaces[k].idx;','U f[3]={s.materialFaces[k].idx[0],s.materialFaces[k].idx[1],s.materialFaces[k].idx[2]};')
    code=code.replace('const auto& shape=s.bodies','device const auto& shape=s.bodies').replace('const auto& c=s.bodies','device const auto& c=s.bodies')
    return code

def skin_contact():
    code=scalar((probe.ROOT/'native/textile_gpu/skin_contact.hpp').read_text())
    code=re.sub(r'\b(const )?(Vec|U|Real|ContactScene|ContactNode|Bounds|KinematicStats|ContactStats)\s*([*&])',r'thread \1\2\3',code)
    a=code.index('struct SkinContactScene {');b=code.index('};',a)+2
    code=code[:a]+code[a:b].replace('thread ','device ')+code[b:]
    for a,b in [('thread const U* face=s.authoredFaces','device const U* face=s.authoredFaces'),('thread const ContactNode* nodes','device const ContactNode* nodes'),('thread const Bounds* bounds','device const Bounds* bounds'),('thread U& rank=s.ranks','device U& rank=s.ranks')]:
        code=code.replace(a,b)
    return code

def coupled_contact():
    code=scalar((probe.ROOT/'native/textile_gpu/coupled_contact.hpp').read_text())
    code=re.sub(r'\b(const )?(Vec|U|Real|ContactScene|ContactNode|Bounds|BoundaryJoin)\s*([*&])',r'thread \1\2\3',code)
    a=code.index('struct CrossContact {');b=code.index('};',a)+2
    code=code[:a]+code[a:b].replace('thread ','device ')+code[b:]
    for a,b in [('const auto& row=c.joins','device const auto& row=c.joins'),('thread const ContactNode* nodes','device const ContactNode* nodes'),('thread const Bounds* bounds','device const Bounds* bounds'),('thread U& rank=(i<split?','device U& rank=(i<split?')]:
        code=code.replace(a,b)
    code=code.replace('const auto& o=i<split?','thread const auto& o=i<split?')
    # A boundary row lives on the device, so the includes helper's feature
    # argument always remains the actual private narrow-phase ids.
    return code

def attachment_source():
    cpp=probe.SOURCE.read_text()
    code=scalar(cpp[cpp.index('struct Attachment {'):cpp.index('#ifdef __CUDACC__',cpp.index('struct DrivenInput'))])
    code=re.sub(r'\b(const )?(Vec|U|Real|Attachment|MaterialSample|DrivenInput)\s*([*&])',r'device \1\2\3',code)
    code=re.sub(r'\bvertex\b','nodeIndex',code)
    code=code.replace('const auto& r=t.rows','device const auto& r=t.rows').replace('auto& link=links','device auto& link=links')
    return code

def support_source():
    cpp=probe.SOURCE.read_text()
    a=cpp.index('struct RigidBox {');b=cpp.index('#include "rigid_scene.hpp"',a)
    code=scalar(cpp[a:b]);code=re.sub(r'\bhalf\b','halfExtent',code);code=re.sub(r'#ifdef __CUDACC__.*?#endif','',code,flags=re.S)
    code=re.sub(r'\b(const )?(Vec|U|Real|RigidBox)\s*([*&])',r'device \1\2\3',code)
    # projection mutates the actual device point; callers passing a
    # transformed compound-local point use a separate thread overload.
    box=code[code.index('static bool projectBox'):code.index('static void projectBoxes')]
    code=code.replace(box,box+box.replace('device Vec& p','thread Vec& p'))
    a=cpp.index('struct Support {');b=cpp.index('#ifdef __CUDACC__',a)
    support=scalar(cpp[a:b]);support=re.sub(r'\b(const )?(Vec|U|Real|Support)\s*([*&])',r'device \1\2\3',support)
    return code+support

def source():
    code=probe.functions(probe.SOURCE.read_text(),'Soft64')
    start=code.index('struct Vec {')
    end=code.index('};',start)+2
    # Vec has an embedded brace in each method. Find the whole declaration
    # up to the next known shared scalar function.
    end=code.index('static Real maxd',start)
    base=code[start:end]
    members=[]
    for line in base.splitlines()[2:]:
        line=line.strip()
        if line=='};':break
        if not line:continue
        if 'const{' in line:
            members.extend(line.replace('const{',f'const {space}'+'{') for space in ['thread','device'])
        elif 'LOC Vec& operator+=' in line:
            members.extend(line.replace('LOC',space).replace('(Vec b){',f'(Vec b) {space}'+'{') for space in ['thread','device'])
        else:raise ValueError('Unrecognized shared Vec member: '+line)
    code='struct Vec { Real x,y,z;\n'+'\n'.join(members)+'\n};\n'+code[end:]
    code=code.replace('LOC ','device ')
    # response evaluates device strain/history into this invocation's
    # private stress and diagonal arrays.
    code=code.replace('device Real* stress,device Real* diag','thread Real* stress,thread Real* diag')
    # The common source declares a local q pointer and a scalar alpha on
    # one line; in MSL only the pointer has the device address space.
    code=code.replace('device Real* q=s.q+3*i,alpha=', 'device Real* q=s.q+3*i;Real alpha=')
    pre='''#include <metal_stdlib>
using namespace metal;
#define LOC thread
#define UINT32_MAX 0xffffffffu
using U=unsigned int;
'''+probe.SOFT64.read_text()+'''
inline void operator+=(device Soft64& a,Soft64 b){a=a+b;}
inline void operator-=(device Soft64& a,Soft64 b){a=a-b;}
inline void operator*=(device Soft64& a,Soft64 b){a=a*b;}
inline void operator/=(device Soft64& a,Soft64 b){a=a/b;}
using Real=Soft64;
#define PI Soft64::raw(0x400921fb54442d18ul)
#define EPS Soft64::raw(0x3cb0000000000000ul)
'''
    return pre+code+ordered_contact()+kinematic_contact()+skin_contact()+coupled_contact()+attachment_source()+support_source()+r'''
kernel void shellPredict(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.n)predict(s,i);}
kernel void shellInitialFace(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.f)initialFace(s,i);}
kernel void shellInitialHinge(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.h)initialHinge(s,i);}
kernel void shellGradientFace(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.f&&!s.control->failure)evaluateFace(s,i,true);}
kernel void shellGradientHinge(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.h&&!s.control->failure)evaluateHinge(s,i,true);}
kernel void shellGather(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.n&&!s.control->failure)gather(s,i);}
kernel void shellBegin(constant Scene& s [[buffer(0)]]){if(!s.control->failure)beginLine(s);}
kernel void shellPropose(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.n&&!s.control->failure)propose(s,i);}
kernel void shellTrialFace(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.f&&!s.control->failure&&s.control->active)evaluateFace(s,i,false);}
kernel void shellTrialHinge(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.h&&!s.control->failure&&s.control->active)evaluateHinge(s,i,false);}
kernel void shellAccept(constant Scene& s [[buffer(0)]]){if(!s.control->failure&&s.control->active)acceptLine(s);}
// A whole-group exact line search keeps accepted early exits on GPU
// instead of submitting all remaining inactive search stages.
kernel void shellDescentGroup(constant Scene& s [[buffer(0)]],uint lane [[thread_index_in_threadgroup]],uint3 threads [[threads_per_threadgroup]]){
 uint count=threads.x;if(s.control->failure)return;
 for(U i=lane;i<s.f;i+=count)evaluateFace(s,i,true);
 for(U i=lane;i<s.h;i+=count)evaluateHinge(s,i,true);
 threadgroup_barrier(mem_flags::mem_device);
 for(U i=lane;i<s.n;i+=count)gather(s,i);
 threadgroup_barrier(mem_flags::mem_device);
 if(!lane)beginLine(s);
 threadgroup_barrier(mem_flags::mem_device);
 while(s.control->active){
   for(U i=lane;i<s.n;i+=count)propose(s,i);
   threadgroup_barrier(mem_flags::mem_device);
   for(U i=lane;i<s.f;i+=count)evaluateFace(s,i,false);
   for(U i=lane;i<s.h;i+=count)evaluateHinge(s,i,false);
   threadgroup_barrier(mem_flags::mem_device);
   if(!lane)acceptLine(s);
   threadgroup_barrier(mem_flags::mem_device);
 }
}
kernel void shellHistory(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.f&&!s.control->failure)history(s,i);}
kernel void shellFinal(constant Scene& s [[buffer(0)]]){if(!s.control->failure)finalEnergy(s);}
kernel void contactPoints(constant ContactScene& c [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<c.n)pointBounds(c,i);}
kernel void contactRefit(constant ContactScene& c [[buffer(0)]],constant U& depth [[buffer(1)]],uint i [[thread_position_in_grid]]){
 if(i<c.triNodes)treeBounds(c,c.triTree,c.triangles,i,depth);
 if(i<c.edgeNodes)treeBounds(c,c.edgeTree,c.edgeBounds,i,depth);
}
kernel void contactSelf(constant ContactScene& c [[buffer(0)]]){orderedSelf(c);}
kernel void capsulePoints(constant CapsuleScene& c [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<c.n)capsulePointBounds(c,i);}
kernel void capsuleContact(constant CapsuleScene& c [[buffer(0)]]){projectKinematicCapsules(c);}
kernel void skinContact(constant SkinContactScene& c [[buffer(0)]]){orderedSkin(c);}
kernel void crossContactKernel(constant CrossContact& c [[buffer(0)]],constant U& edges [[buffer(1)]]){orderedCross(c,bool(edges));}
struct LinkArguments {device Attachment* links;SampleTable samples;U count;};
struct SupportArguments {device Support* support;Real radius,muS,muK;U continuous;};
struct BoxArguments {device const RigidBox* boxes;device Real* reactions;device const U* admitted;U count,first;Real muS,muK;};
kernel void projectLinksKernel(constant Scene& s [[buffer(0)]],constant LinkArguments& a [[buffer(1)]]){projectLinks(s,a.links,a.count,a.samples);}
kernel void floorContactKernel(constant Scene& s [[buffer(0)]],constant SupportArguments& a [[buffer(1)]],uint i [[thread_position_in_grid]]){if(i<s.n)floorContact(s,i,a.support,a.radius,a.muS,a.muK,bool(a.continuous));}
kernel void finishSupportKernel(constant Scene& s [[buffer(0)]],constant SupportArguments& a [[buffer(1)]],uint i [[thread_position_in_grid]]){if(i<s.n)finishSupport(s,i,a.support);}
kernel void projectBoxesKernel(constant Scene& s [[buffer(0)]],constant BoxArguments& a [[buffer(1)]],uint i [[thread_position_in_grid]]){if(i<s.n)projectBoxes(s,i,a.boxes,a.count,a.reactions,a.muS,a.muK,bool(a.first),a.admitted);}
kernel void shellLayout(device ulong* out [[buffer(0)]]){out[0]=sizeof(Scene);out[1]=sizeof(Vec);out[2]=sizeof(Material);out[3]=sizeof(Face);out[4]=sizeof(Hinge);out[5]=sizeof(FaceWork);out[6]=sizeof(HingeWork);out[7]=sizeof(Control);out[8]=sizeof(ContactScene);out[9]=sizeof(ContactNode);out[10]=sizeof(Bounds);out[11]=sizeof(ContactStats);out[12]=sizeof(CapsuleScene);out[13]=sizeof(SkinContactScene);out[14]=sizeof(CrossContact);out[15]=sizeof(KinematicStats);out[16]=sizeof(Attachment);out[17]=sizeof(SampleTable);out[18]=sizeof(Support);out[19]=sizeof(RigidBox);out[20]=sizeof(LinkArguments);out[21]=sizeof(SupportArguments);out[22]=sizeof(BoxArguments);}
'''

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output',type=pathlib.Path);p.add_argument('--header',action='store_true');args=p.parse_args();text=source();args.output.write_text('static constexpr const char* biomeMetalSource=R"METAL('+text+')METAL";\n' if args.header else text)
