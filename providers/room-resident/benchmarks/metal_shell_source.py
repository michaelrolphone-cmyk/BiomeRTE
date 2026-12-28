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


def contact_workspace_source():
    code=scalar((probe.ROOT/'native/textile_gpu/ordered_contact.hpp').read_text().split('// Candidate storage is a device workspace')[1])
    code=re.sub(r'\b(const )?(U|ContactPair|ContactStats|ContactPlan|ContactNode|Bounds)\s*\*',r'device \1\2*',code)
    code=code.replace('bool* potential','thread bool* potential').replace('const ContactPair& pair','thread const ContactPair& pair').replace('ContactPair&q=w.pairs','device ContactPair&q=w.pairs')
    # Each independent pair writes its actual device-owned row. The native
    # local row's operation sequence and ordered reduction are unmodified.
    code=code.replace('ContactStats row{};c.report=&row;ContactPair q=w.pairs[i];narrowContact(c,q.ids,q.split);w.rows[i]=row;','w.rows[i]={};c.report=w.rows+i;ContactPair q=w.pairs[i];narrowContact(c,q.ids,q.split);')
    code=code.replace('ContactStats r=w.rows[i],&d=*c.report;','ContactStats r=w.rows[i];device ContactStats& d=*c.report;')
    return '//'+code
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
    code=scalar((probe.ROOT/'native/textile_gpu/skin_contact.hpp').read_text().split('#ifdef __CUDACC__')[0])
    code=re.sub(r'\b(const )?(Vec|U|Real|ContactScene|ContactNode|Bounds|KinematicStats|ContactStats)\s*([*&])',r'thread \1\2\3',code)
    a=code.index('struct SkinContactScene {');b=code.index('};',a)+2
    code=code[:a]+code[a:b].replace('thread ','device ')+code[b:]
    for a,b in [('thread const U* face=s.authoredFaces','device const U* face=s.authoredFaces'),('thread const ContactNode* nodes','device const ContactNode* nodes'),('thread const Bounds* bounds','device const Bounds* bounds'),('thread U& rank=s.ranks','device U& rank=s.ranks')]:
        code=code.replace(a,b)
    start=code.index('struct SkinWorkspace {');end=code.index('};',start)+2
    workspace=code[start:end].replace('thread ','device ')
    workspace=workspace.replace('SkinPair*','device SkinPair*').replace('SkinPlan*','device SkinPlan*')
    code=code[:start]+workspace+code[end:]
    code=code.replace('SkinPair* out','device SkinPair* out').replace('thread const ContactNode* tree','device const ContactNode* tree')
    return code

def coupled_contact():
    code=scalar((probe.ROOT/'native/textile_gpu/coupled_contact.hpp').read_text().split("#ifdef __CUDACC__")[0])
    code=re.sub(r'\b(const )?(Vec|U|Real|ContactScene|ContactNode|Bounds|BoundaryJoin)\s*([*&])',r'thread \1\2\3',code)
    a=code.index('struct CrossContact {');b=code.index('};',a)+2
    code=code[:a]+code[a:b].replace('thread ','device ')+code[b:]
    for a,b in [('const auto& row=c.joins','device const auto& row=c.joins'),('thread const ContactNode* nodes','device const ContactNode* nodes'),('thread const Bounds* bounds','device const Bounds* bounds'),('thread U& rank=(i<split?','device U& rank=(i<split?')]:
        code=code.replace(a,b)
    code=code.replace('const auto& o=i<split?','thread const auto& o=i<split?')
    # A boundary row lives on the device, so the includes helper's feature
    # argument always remains the actual private narrow-phase ids.
    start=code.index('struct CrossWorkspace {');end=code.index('};',start)+2
    workspace=code[start:end].replace('thread ','device ')
    workspace=workspace.replace('CrossPair*','device CrossPair*').replace('CrossPlan*','device CrossPlan*')
    code=code[:start]+workspace+code[end:]
    code=code.replace('CrossPair* out','device CrossPair* out').replace('thread const ContactNode* tree','device const ContactNode* tree')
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





def deferred_order_source():
    cpp=probe.SOURCE.read_text()
    code=scalar(cpp[cpp.index('struct DeferredOrderScene {'):cpp.index('#ifdef __CUDACC__',cpp.index('struct DeferredOrderScene {'))])
    code=re.sub(r'\b(const )?(Bounds|U)\s*\*',r'device \1\2*',code)
    return code

def outer_contact_source():
    code=scalar((probe.ROOT/'native/textile_gpu/outer_contact.hpp').read_text().split('#ifdef __CUDACC__')[0])
    code=re.sub(r'\b(const )?(Real|Support|U|KinematicStats|OuterHit|ContactReceipt|Control|DrivenWork|OuterTrialWork)\s*\*',r'device \1\2*',code)
    code=code.replace('ContactReceipt& r','thread ContactReceipt& r')
    return code

def envelope_source():
    cpp=probe.SOURCE.read_text()
    code=scalar(cpp[cpp.index('HD static Bounds emptyBounds'):cpp.index('#ifdef __CUDACC__',cpp.index('HD static Bounds emptyBounds'))]+cpp[cpp.index('HD static void expandAdmission'):cpp.index('#ifdef __CUDACC__',cpp.index('HD static void expandAdmission'))])
    code=re.sub(r'\b(const )?(Bounds|Attachment|U|Vec)\s*([*&])',r'device \1\2\3',code)
    code=code.replace('const auto& link=links','device const auto& link=links')
    return code
def skin_interval_source():
    code=scalar((probe.ROOT/'native/textile_gpu/skin_interval.hpp').read_text().split('struct SkinTreeBuild')[0])
    code=re.sub(r'#ifdef __CUDA_ARCH__.*?#else\s*\*out=1;\s*#endif','atomic_store_explicit((device atomic_uint*)out,1u,memory_order_relaxed);',code,flags=re.S)
    code=re.sub(r'#ifdef __CUDACC__.*?#endif','',code,flags=re.S)
    code=re.sub(r'\b(const )?(Bounds|Vec|U|SkinBranch|EdgeIds|ContactNode)\s*([*&])',r'device \1\2\3',code)
    return code
def legacy_fine_source(shell):
    # XPBD and fine detail use private face/hinge scratch while reading
    # the same persistent material arrays. Specialize only address spaces.
    frame=shell[shell.index('static bool frame('):shell.index('static Real response(')]
    response=shell[shell.index('static Real response('):shell.index('static bool hingeFrame(')]
    hinge=shell[shell.index('static bool hingeFrame('):shell.index('static void',shell.index('static bool hingeFrame('))]
    overloads=frame.replace('device FaceWork&','thread FaceWork&')+response.replace('device const Real* e','thread const Real* e')+hinge.replace('device HingeWork&','thread HingeWork&')
    legacy=scalar((probe.ROOT/'native/textile_gpu/legacy_shell.hpp').read_text().split('#ifdef __CUDACC__')[0])
    legacy=re.sub(r'\b(const )?(Face|Material|Hinge|Vec|Real|U)\s*([*&])',r'device \1\2\3',legacy)
    fine=scalar((probe.ROOT/'native/textile_gpu/fine_history.hpp').read_text().split('#ifdef __CUDACC__')[0])
    fine=re.sub(r'#ifdef __CUDA_ARCH__.*?#else\s*\*s.invalid=1;\s*#endif','atomic_store_explicit((device atomic_uint*)s.invalid,1u,memory_order_relaxed);',fine,flags=re.S)
    fine=re.sub(r'\b(const )?(Vec|U|Real|Face|FineBind|FineLaw)\s*([*&])',r'device \1\2\3',fine)
    fine=fine.replace('alpha=law.fraction?-softExpm1(-s.seconds/law.time):0,*q=s.q+3*i;','alpha=law.fraction?-softExpm1(-s.seconds/law.time):0;device Real* q=s.q+3*i;')
    return overloads+legacy+fine

def rigid_source():
    code=scalar((probe.ROOT/'native/textile_gpu/rigid_scene.hpp').read_text())
    code=re.sub(r'#ifdef __CUDACC__.*?#endif','',code,flags=re.S)
    code=re.sub(r'\b(const )?(Vec|U|Real|RigidNode|RigidPlane|SurfaceCell)\s*([*&])',r'device \1\2\3',code)
    code=code.replace('constexpr Real pitch','const Real pitch')
    code=code.replace('const auto& root=shapes.nodes','device const auto& root=shapes.nodes').replace('const auto& trial=s.occupancyAccepted','device const auto& trial=s.occupancyAccepted')
    code=code.replace('struct RigidScene {','struct RigidFrame {Vec p,old;U node,next,remaining,hit;};\nstruct RigidScene {')
    code=code.replace('U count;};\nstatic bool spans','U count;device RigidFrame* stack;U depth;};\nstatic bool spans')
    a=code.index('static bool projectRigid(');b=code.index('static void projectRigidNode',a)
    code=code[:a]+r'''
static bool projectPrimitive(RigidScene s,U index,device Vec& p,Vec old){
 device const auto& r=s.nodes[index];
 if(r.type==0)return projectBox(p,old,r.box);
 if(r.type==1)return projectDisk(p,old,s.planes+r.start,r.count);
 return projectSurface(p,old,r.count?s.cells+r.start:nullptr,r.count);
}
static bool projectRigid(RigidScene s,U index,device Vec& p,Vec old,device RigidFrame* stack){
 device const auto& r=s.nodes[index];
 if(!spans(r.bounds,p,old))return false;
 if(r.type!=3)return projectPrimitive(s,index,p,old);
 stack[0]={transform(p,r.inverse),transform(old,r.inverse),index,r.start,r.count,0};U depth=0;
 for(;;){
   device auto& f=stack[depth];
   if(f.remaining){
     U j=f.next;device const auto& child=s.nodes[j];f.next=child.next;f.remaining--;
     if(!spans(child.bounds,f.p,f.old))continue;
     if(child.type==3){Vec a=transform(f.p,child.inverse),b=transform(f.old,child.inverse);depth++;stack[depth]={a,b,j,child.start,child.count,0};}
     else if(projectPrimitive(s,j,f.p,f.old))f.hit=1;
   }else{
     bool hit=bool(f.hit);Vec result=hit?transform(f.p,s.nodes[f.node].matrix):f.p;
     if(!depth){if(hit)p=result;return hit;}
     depth--;if(hit){stack[depth].p=result;stack[depth].hit=1;}
   }
 }
}
'''+code[b:]
    code=code.replace('projectRigid(shapes,shapes.roots[j],p,old)','projectRigid(shapes,shapes.roots[j],p,old,shapes.stack?shapes.stack+size_t(i)*shapes.depth:nullptr)')
    return code

def occupancy_code():
    code=scalar((probe.ROOT/'native/textile_gpu/occupancy_contact.hpp').read_text())
    code=re.sub(r'#ifdef __CUDA_ARCH__.*?#else\s*\*fault=1;\s*#endif','atomic_store_explicit((device atomic_uint*)fault,1u,memory_order_relaxed);',code,flags=re.S)
    code=re.sub(r'\b(const )?(Vec|U|Real|OccupancyArm|unsigned char)\s*([*&])',r'device \1\2\3',code)
    code=code.replace('occupancyRelative(OccupancyGrid g,device Vec& from','occupancyRelative(OccupancyGrid g,thread Vec& from').replace('occupancyLimit(OccupancyGrid g,Vec from,device Vec& to','occupancyLimit(OccupancyGrid g,Vec from,thread Vec& to')
    code=code.replace('const auto& a=g.arms','device const auto& a=g.arms').replace('const auto* f=g.field','device const auto* f=g.field')
    code=re.sub(r'\bcomponent\b','occupancyComponent',code).replace('i<=last;i++','i<=last;i+=1')
    return code

def occupancy_shell(code):
    cpp=probe.SOURCE.read_text()
    fields=cpp[cpp.index(' const OccupancyGrid* occupancy='):cpp.index('bool occupancyProjected=false;')+len('bool occupancyProjected=false;')]
    fields=scalar(fields)
    fields=re.sub(r'\b(const )?(OccupancyGrid|OccupancyTrial|U|Real)\s*\*',r'device \1\2*',fields)
    code=code.replace('struct Scene {','struct Bounds {Vec lo,hi;};\n'+occupancy_code()+'\nstruct Scene {')
    # Append the exact original trailing Scene fields, retaining ABI.
    a=code.index('struct Scene {');b=code.index('};',a)
    code=code[:b]+fields+'\n'+code[b:]
    helpers=cpp[cpp.index('HD static void occupancyTrialPoint('):cpp.index('#ifdef __CUDACC__',cpp.index('HD static void occupancyFinishSweep('))]
    helpers=scalar(helpers)
    helpers=re.sub(r'\b(Vec|U|Real)\s*&',r'device \1&',helpers)
    helpers=helpers.replace('auto& row=s.occupancyTrial','device auto& row=s.occupancyTrial').replace('const auto& row=s.occupancyTrial','device const auto& row=s.occupancyTrial').replace('auto& accepted=s.occupancyAccepted','device auto& accepted=s.occupancyAccepted')
    # Correct adjective order after explicit device substitution.
    helpers=helpers.replace('const device auto&','device const auto&')
    a=code.index('static void propose(');code=code[:a]+helpers+code[a:]
    code=code.replace('s.p[i]=s.old[i]+s.direction[i]*s.control->step;}','s.p[i]=s.old[i]+s.direction[i]*s.control->step;occupancyTrialPoint(s,i);}')
    code=code.replace('c.active=0;c.accepted++;return;','c.active=0;c.accepted++;acceptOccupancyTrials(s);return;')
    return code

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
    return pre+occupancy_shell(code)+ordered_contact().replace("struct Bounds {Vec lo,hi;};","")+contact_workspace_source()+kinematic_contact()+skin_contact()+coupled_contact()+attachment_source()+support_source()+rigid_source()+legacy_fine_source(code)+skin_interval_source()+envelope_source()+outer_contact_source()+deferred_order_source()+r'''
struct GateState {U allowed,sweeps;};
struct GateArgs {device GateState* state;};
struct GateCheck {device GateState* state;device const Control* control;};
static bool allows(constant GateArgs& gate){return !gate.state||gate.state->allowed;}
kernel void gateReset(constant GateArgs& gate [[buffer(0)]]){gate.state->allowed=1;gate.state->sweeps=0;}
kernel void gatePass(constant GateArgs& gate [[buffer(0)]]){gate.state->allowed=1;}
kernel void gateCheck(constant GateCheck& gate [[buffer(0)]]){if(gate.control->failure)gate.state->allowed=0;}
kernel void gateCount(constant GateArgs& gate [[buffer(0)]]){if(gate.state->allowed)gate.state->sweeps++;}
kernel void shellOccupancyInit(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){occupancyInit(s,i);}
kernel void shellOccupancySweep(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;occupancySweep(s,i);}
kernel void shellOccupancyFinish(constant Scene& s [[buffer(0)]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;occupancyFinishSweep(s);}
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
enum MetalTerm {InertiaTerm,SlopeTerm,FaceTerm,HingeTerm,TrialTerm,KineticTerm,GravityTerm,TensionTerm};
static Real orderedMetalTerms(Scene s,U count,Real start,U term,U lane,U lanes,threadgroup ulong* tile,threadgroup U* present){
 for(U offset=0;offset<count;){
   U n=min(count-offset,U(1024));
   for(U j=lane;j<n;j+=lanes){
     U i=offset+j;Real value=0;bool valid=true;
     if(term==InertiaTerm)value=s.nodeEnergy[i];
     else if(term==SlopeTerm)value=s.nodeDiag[i];
     else if(term==FaceTerm)value=s.fw[i].energy;
     else if(term==HingeTerm)value=s.hw[i].energy;
     else if(term==TensionTerm)value=maxd(s.fw[i].e[0],s.fw[i].e[1]);
     else {
       valid=bool(s.inv[i]);
       if(valid&&term==TrialTerm)value=Soft64::raw(0x3fe0000000000000ul)*(s.p[i]-s.predicted[i]).sq()/s.inv[i];
       else if(valid&&term==KineticTerm)value=Soft64::raw(0x3fe0000000000000ul)*(s.p[i]-s.prev[i]).sq()/(s.inv[i]*s.dt*s.dt);
       else if(valid&&term==GravityTerm)value=Soft64::raw(0x40239eb851eb851ful)*s.p[i].y/s.inv[i];
     }
     tile[j]=value.bits;present[j]=U(valid);
   }
   threadgroup_barrier(mem_flags::mem_threadgroup);
   if(!lane)for(U j=0;j<n;j++)if(present[j]){
     Real value=Soft64::raw(tile[j]);if(term==TensionTerm)start=maxd(start,value);else start+=value;
   }
   threadgroup_barrier(mem_flags::mem_threadgroup);offset+=n;
 }
 return start;
}
static void metalStartBlock(Scene s,U lane,U lanes,threadgroup ulong* tile,threadgroup U* present){
 Real e=orderedMetalTerms(s,s.n,0,InertiaTerm,lane,lanes,tile,present);
 Real slope=orderedMetalTerms(s,s.n,0,SlopeTerm,lane,lanes,tile,present);
 e=orderedMetalTerms(s,s.f,e,FaceTerm,lane,lanes,tile,present);
 e=orderedMetalTerms(s,s.h,e,HingeTerm,lane,lanes,tile,present);
 if(!lane)startSearch(*s.control,e,slope);
}
static void metalAcceptBlock(Scene s,U lane,U lanes,threadgroup ulong* tile,threadgroup U* present){
 Real e=orderedMetalTerms(s,s.f,0,FaceTerm,lane,lanes,tile,present);
 e=orderedMetalTerms(s,s.h,e,HingeTerm,lane,lanes,tile,present);
 e=orderedMetalTerms(s,s.n,e*(s.dt*s.dt),TrialTerm,lane,lanes,tile,present);
 if(!lane)decideSearch(s,e);
}
// A whole-group exact line search keeps accepted early exits on GPU
// instead of submitting all remaining inactive search stages.
kernel void shellDescentGroup(constant Scene& s [[buffer(0)]],uint lane [[thread_index_in_threadgroup]],uint3 threads [[threads_per_threadgroup]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;
 uint count=threads.x;if(s.control->failure)return;threadgroup ulong tile[1024];threadgroup U present[1024];
 for(U i=lane;i<s.f;i+=count)evaluateFace(s,i,true);
 for(U i=lane;i<s.h;i+=count)evaluateHinge(s,i,true);
 threadgroup_barrier(mem_flags::mem_device);
 for(U i=lane;i<s.n;i+=count)gather(s,i);
 threadgroup_barrier(mem_flags::mem_device);
 metalStartBlock(s,lane,count,tile,present);
 threadgroup_barrier(mem_flags::mem_device);
 while(s.control->active){
   for(U i=lane;i<s.n;i+=count)propose(s,i);
   threadgroup_barrier(mem_flags::mem_device);
   for(U i=lane;i<s.f;i+=count)evaluateFace(s,i,false);
   for(U i=lane;i<s.h;i+=count)evaluateHinge(s,i,false);
   threadgroup_barrier(mem_flags::mem_device);
   metalAcceptBlock(s,lane,count,tile,present);
   threadgroup_barrier(mem_flags::mem_device);
 }
}
kernel void shellHistory(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.f&&!s.control->failure)history(s,i);}
kernel void shellFinalHinge(constant Scene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){
 if(i>=s.h||s.control->failure)return;device HingeWork& r=s.hw[i];r.energy=Soft64::inf(false);
 if(hingeFrame(s.hinges[i],s.p,r)){Real x=wrap(r.theta-s.hinges[i].rest);r.energy=Soft64::raw(0x3fe0000000000000ul)*s.hinges[i].k*(x*x);}
}
kernel void shellFinalGroup(constant Scene& s [[buffer(0)]],uint lane [[thread_index_in_threadgroup]],uint3 group [[threads_per_threadgroup]]){
 if(s.control->failure)return;threadgroup ulong tile[1024];threadgroup U present[1024];U lanes=group.x;
 Real membrane=orderedMetalTerms(s,s.f,0,FaceTerm,lane,lanes,tile,present);
 Real tension=orderedMetalTerms(s,s.f,0,TensionTerm,lane,lanes,tile,present);
 Real bending=orderedMetalTerms(s,s.h,0,HingeTerm,lane,lanes,tile,present);
 Real kinetic=orderedMetalTerms(s,s.n,0,KineticTerm,lane,lanes,tile,present);
 Real gravity=orderedMetalTerms(s,s.n,0,GravityTerm,lane,lanes,tile,present);
 if(!lane){Real e=membrane+bending+kinetic+gravity*s.gravity/Soft64::raw(0x40239eb851eb851ful);s.control->newEnergy=e;s.control->tension=tension;if(!isFinite(e))s.control->failure=1;}
}
kernel void contactPoints(constant ContactScene& c [[buffer(0)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;if(i<c.n)pointBounds(c,i);}
kernel void contactRefit(constant ContactScene& c [[buffer(0)]],constant U& depth [[buffer(1)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;
 if(i<c.triNodes)treeBounds(c,c.triTree,c.triangles,i,depth);
 if(i<c.edgeNodes)treeBounds(c,c.edgeTree,c.edgeBounds,i,depth);
}
kernel void contactPlanInit(constant ContactWorkspace& w [[buffer(1)]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;*w.plan={};}
kernel void contactCountPairs(constant ContactScene& c [[buffer(0)]],constant ContactWorkspace& w [[buffer(1)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){
 if(!allows(gate)||i>=w.queries)return;bool potential=false;w.counts[i]=queryPairs(c,i,nullptr,&potential);if(potential)atomic_store_explicit((device atomic_uint*)&w.plan->potential,1u,memory_order_relaxed);
}
kernel void contactPrefix(constant ContactWorkspace& w [[buffer(1)]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;if(w.plan->potential)prefix(w);}
kernel void contactEmitPairs(constant ContactScene& c [[buffer(0)]],constant ContactWorkspace& w [[buffer(1)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){
 if(!allows(gate))return;if(w.plan->count&&i<w.queries)queryPairs(c,i,w.pairs+w.offsets[i]);
}
kernel void contactLayers(constant ContactScene& c [[buffer(0)]],constant ContactWorkspace& w [[buffer(1)]],constant GateArgs& gate [[buffer(7)]]){
 if(!allows(gate))return;if(w.plan->count)dependencyLayers(c,w);
}
kernel void contactApplyLayers(constant ContactScene& c [[buffer(0)]],constant ContactWorkspace& w [[buffer(1)]],uint lane [[thread_index_in_threadgroup]],uint3 group [[threads_per_threadgroup]],constant GateArgs& gate [[buffer(7)]]){
 if(!allows(gate))return;if(w.plan->overflow){if(!lane)orderedSelf(c);return;}
 for(U level=1;level<=w.plan->levels;level++){
   for(U i=w.levelOffsets[level]+lane;i<w.levelOffsets[level+1];i+=group.x)applyOneContact(c,w,w.levelOrder[i]);
   threadgroup_barrier(mem_flags::mem_device);
 }
 if(!lane)reduceOrdered(c,w);
}
kernel void contactSelf(constant ContactScene& c [[buffer(0)]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;orderedSelf(c);}
kernel void capsulePoints(constant CapsuleScene& c [[buffer(0)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;if(i<c.n)capsulePointBounds(c,i);}
kernel void capsuleContact(constant CapsuleScene& c [[buffer(0)]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;projectKinematicCapsules(c);}
kernel void skinContact(constant SkinContactScene& c [[buffer(0)]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;orderedSkin(c);}
kernel void skinCountKernel(constant SkinContactScene& s [[buffer(0)]],constant SkinWorkspace& w [[buffer(1)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(allows(gate)&&i<w.queries)w.counts[i]=skinQuery(s,i,nullptr);}
kernel void skinPrefixKernel(constant SkinWorkspace& w [[buffer(1)]],constant GateArgs& gate [[buffer(7)]]){if(allows(gate))skinPrefix(w);}
kernel void skinEmitKernel(constant SkinContactScene& s [[buffer(0)]],constant SkinWorkspace& w [[buffer(1)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(allows(gate)&&w.plan->count&&i<w.queries)skinQuery(s,i,w.pairs+w.offsets[i]);}
kernel void skinLayersKernel(constant SkinContactScene& s [[buffer(0)]],constant SkinWorkspace& w [[buffer(1)]],constant GateArgs& gate [[buffer(7)]]){if(allows(gate)&&w.plan->count)skinLayers(s,w);}
kernel void skinApplyKernel(constant SkinContactScene& s [[buffer(0)]],constant SkinWorkspace& w [[buffer(1)]],uint lane [[thread_index_in_threadgroup]],uint3 group [[threads_per_threadgroup]],constant GateArgs& gate [[buffer(7)]]){
 if(!allows(gate))return;if(w.plan->overflow){if(!lane)orderedSkin(s);return;}
 for(U l=1;l<=w.plan->levels;l++){for(U i=w.levelOffsets[l]+lane;i<w.levelOffsets[l+1];i+=group.x)applySkin(s,w,w.levelOrder[i]);threadgroup_barrier(mem_flags::mem_device);}
 if(!lane)orderedSkinRanks(s,w);
}
struct CrossLayerArgs {CrossWorkspace w;U edges;};
kernel void crossCountKernel(constant CrossContact& c [[buffer(0)]],constant CrossLayerArgs& a [[buffer(1)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(allows(gate)&&i<a.w.queries)a.w.counts[i]=crossQuery(c,i,nullptr);}
kernel void crossPrefixKernel(constant CrossLayerArgs& a [[buffer(1)]],constant GateArgs& gate [[buffer(7)]]){if(allows(gate))crossPrefix(a.w);}
kernel void crossEmitKernel(constant CrossContact& c [[buffer(0)]],constant CrossLayerArgs& a [[buffer(1)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(allows(gate)&&a.w.plan->count&&i<a.w.queries)crossQuery(c,i,a.w.pairs+a.w.offsets[i]);}
kernel void crossLayersKernel(constant CrossContact& c [[buffer(0)]],constant CrossLayerArgs& a [[buffer(1)]],constant GateArgs& gate [[buffer(7)]]){if(allows(gate)&&a.w.plan->count)crossLayers(c,a.w);}
kernel void crossApplyKernel(constant CrossContact& c [[buffer(0)]],constant CrossLayerArgs& a [[buffer(1)]],uint lane [[thread_index_in_threadgroup]],uint3 group [[threads_per_threadgroup]],constant GateArgs& gate [[buffer(7)]]){
 if(!allows(gate))return;auto w=a.w;if(w.plan->overflow){if(!lane)orderedCross(c,bool(a.edges));return;}
 for(U l=1;l<=w.plan->levels;l++){for(U i=w.levelOffsets[l]+lane;i<w.levelOffsets[l+1];i+=group.x)applyCross(c,w,w.levelOrder[i]);threadgroup_barrier(mem_flags::mem_device);}
 if(!lane)orderedCrossRanks(c,w);
}
kernel void crossClockAdvanceKernel(constant CrossContact& c [[buffer(0)]]){crossClockAdvance(c);}
kernel void crossContactKernel(constant CrossContact& c [[buffer(0)]],constant U& edges [[buffer(1)]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;orderedCross(c,bool(edges));}
struct DrivenArguments {device Attachment* links;device const DrivenInput* rows;SampleTable samples;device DrivenWork* result;U n;Real from,to;};
struct LinkPotentialArguments {device const Attachment* links;SampleTable samples;device Real* result;U n;};
kernel void drivenWorkKernel(constant Scene& s [[buffer(0)]],constant DrivenArguments& a [[buffer(1)]]){*a.result=updateDriven(s,a.links,a.rows,a.n,a.samples,a.from,a.to);}
kernel void linkPotentialKernel(constant Scene& s [[buffer(0)]],constant LinkPotentialArguments& a [[buffer(1)]]){*a.result=linkPotential(s,a.links,a.n,a.samples);}
struct LinkArguments {device Attachment* links;SampleTable samples;U count;};
struct SupportArguments {device Support* support;Real radius,muS,muK;U continuous;};
struct BoxArguments {device const RigidBox* boxes;device Real* reactions;device const U* admitted;U count,first;Real muS,muK;};
kernel void projectLinksKernel(constant Scene& s [[buffer(0)]],constant LinkArguments& a [[buffer(1)]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;projectLinks(s,a.links,a.count,a.samples);}
kernel void floorContactKernel(constant Scene& s [[buffer(0)]],constant SupportArguments& a [[buffer(1)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;if(i<s.n)floorContact(s,i,a.support,a.radius,a.muS,a.muK,bool(a.continuous));}
kernel void finishSupportKernel(constant Scene& s [[buffer(0)]],constant SupportArguments& a [[buffer(1)]],uint i [[thread_position_in_grid]]){if(i<s.n)finishSupport(s,i,a.support);}
kernel void projectBoxesKernel(constant Scene& s [[buffer(0)]],constant BoxArguments& a [[buffer(1)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;if(i<s.n)projectBoxes(s,i,a.boxes,a.count,a.reactions,a.muS,a.muK,bool(a.first),a.admitted);}
kernel void deferredOrderKernel(constant DeferredOrderScene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){gatherDeferredBounds(s,i);}
kernel void outerContactKernel(constant OuterContactScene& s [[buffer(0)]]){gatherOuterContacts(s);}
kernel void outerWorkOwnerKernel(constant OuterWorkOwner& a [[buffer(0)]]){addOuterWork(a);}
kernel void outerWorkFinishKernel(constant OuterWorkFinish& a [[buffer(0)]]){finishOuterWork(a);}

struct CapsuleEndpoints {device const CapsuleInput* originals;device CapsuleInput* current;U n;Real from,to;};
kernel void capsuleEndpoints(constant CapsuleEndpoints& a [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<a.n)a.current[i]=capsuleInterval(a.originals[i],a.from,a.to);}
struct EnvelopeArgs {device Bounds* bounds;device const Bounds* step;device const Attachment* links;device const U* ids;U n,initial;};
static void storeEnvelope(threadgroup ulong* raw,U i,Bounds b){U k=6*i;raw[k]=b.lo.x.bits;raw[k+1]=b.lo.y.bits;raw[k+2]=b.lo.z.bits;raw[k+3]=b.hi.x.bits;raw[k+4]=b.hi.y.bits;raw[k+5]=b.hi.z.bits;}
static Bounds loadEnvelope(threadgroup const ulong* raw,U i){U k=6*i;return {{Soft64::raw(raw[k]),Soft64::raw(raw[k+1]),Soft64::raw(raw[k+2])},{Soft64::raw(raw[k+3]),Soft64::raw(raw[k+4]),Soft64::raw(raw[k+5])}};}
kernel void observeEnvelope(constant Scene& s [[buffer(0)]],constant EnvelopeArgs& a [[buffer(1)]],uint lane [[thread_index_in_threadgroup]],uint3 group [[threads_per_threadgroup]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;
 threadgroup ulong parts[128*6];Bounds b=emptyBounds();
 for(U i=lane;i<s.n;i+=group.x){b=joinBounds(b,pointEnvelope(s.p[i]));if(a.initial)b=joinBounds(b,pointEnvelope(s.prev[i]));}
 storeEnvelope(parts,lane,b);threadgroup_barrier(mem_flags::mem_threadgroup);
 for(U width=group.x/2;width;width/=2){if(lane<width)storeEnvelope(parts,lane,joinBounds(loadEnvelope(parts,lane),loadEnvelope(parts,lane+width)));threadgroup_barrier(mem_flags::mem_threadgroup);}
 if(!lane)*a.bounds=a.initial?loadEnvelope(parts,0):joinBounds(*a.bounds,loadEnvelope(parts,0));
}
kernel void expandEnvelope(constant EnvelopeArgs& a [[buffer(0)]]){expandAdmission(a.bounds,a.links,a.n,a.ids);}
kernel void accumulateEnvelope(constant EnvelopeArgs& a [[buffer(0)]]){accumulateOuterEnvelope(a.bounds,a.step,a.links,a.n,a.ids);}
struct AdmissionArgs {device const Bounds* bounds;device const RigidBox* boxes;device const CapsuleInput* caps;device const RigidNode* nodes;device const U* roots;device U* boxMask;device U* capsuleMask;device U* rigidMask;U boxesN,capsulesN,rigidN;};
kernel void admissionMask(constant AdmissionArgs& a [[buffer(0)]],uint i [[thread_position_in_grid]]){
 Bounds b=*a.bounds;if(i<a.boxesN)a.boxMask[i]=overlap(b,{a.boxes[i].lo,a.boxes[i].hi});
 if(i<a.capsulesN)a.capsuleMask[i]=overlap(b,a.caps[i].bounds);
 if(i<a.rigidN)a.rigidMask[i]=a.nodes[a.roots[i]].type==4||overlap(b,a.nodes[a.roots[i]].bounds);
}
struct FloorProofArgs {device const Vec* p;device const Vec* prev;device U* result;U n;Real radius;};
kernel void floorProofKernel(constant FloorProofArgs& a [[buffer(0)]]){*a.result=continuousFloor(a.p,a.prev,a.n,a.radius);}
struct SkinEndpoints {device const Vec* start;device const Vec* end;device Vec* p;device Vec* prev;U n;Real from,to;};
kernel void skinEndpoints(constant SkinEndpoints& a [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<a.n){a.p[i]=a.to==1?a.end[i]:a.start[i]+(a.end[i]-a.start[i])*a.to;a.prev[i]=a.from==0?a.start[i]:a.start[i]+(a.end[i]-a.start[i])*a.from;}}
struct SkinTreeArgs {device const Vec* p;device const Vec* prev;device const U* faces;device const EdgeIds* edges;device Bounds* bounds;device U* order;device U* scratch;device SkinBranch* groups;device ContactNode* nodes;device U* fault;U n,face,nodeCount;};
struct SkinLevel {U offset,count,width;};
kernel void skinPrimitiveKernel(constant SkinTreeArgs& a [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<a.n){a.bounds[i]=skinPrimitive(a.p,a.prev,a.faces,a.edges,bool(a.face),i);a.order[i]=i;}}
kernel void skinAxisKernel(constant SkinTreeArgs& a [[buffer(0)]],constant SkinLevel& l [[buffer(1)]],uint i [[thread_position_in_grid]]){if(i<l.count)skinBranchAxis(a.groups[l.offset+i],a.order,a.bounds);}
kernel void skinMergeKernel(constant SkinTreeArgs& a [[buffer(0)]],constant SkinLevel& l [[buffer(1)]],uint i [[thread_position_in_grid]]){skinMergeRank(a.groups+l.offset,l.count,a.bounds,a.order,a.scratch,a.n,l.width,i);}
kernel void skinProveKernel(constant SkinTreeArgs& a [[buffer(0)]],constant SkinLevel& l [[buffer(1)]],uint i [[thread_position_in_grid]]){skinProveOrder(a.groups+l.offset,l.count,a.bounds,a.order,a.n,i,a.fault);}
kernel void skinLeafKernel(constant SkinTreeArgs& a [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<a.nodeCount)skinLeaf(a.nodes[i],a.order,a.faces,a.edges,bool(a.face));}
struct LegacyArguments {device Vec* faces;device Real* hinges;U reverse;};
struct LegacyLayerArguments {device Vec* faces;device Real* hinges;LegacySchedule plan;};
kernel void legacyLayerKernel(constant Scene& s [[buffer(0)]],constant LegacyLayerArguments& a [[buffer(1)]],uint lane [[thread_index_in_threadgroup]],uint3 group [[threads_per_threadgroup]],constant GateArgs& gate [[buffer(7)]]){
 if(!allows(gate))return;
 for(U level=0;level<a.plan.faceLevels;level++){
   for(U j=a.plan.faceOffsets[level]+lane;j<a.plan.faceOffsets[level+1];j+=group.x)legacyMembrane(s,a.plan.faceOrder[j],a.faces);
   threadgroup_barrier(mem_flags::mem_device);
 }
 for(U level=0;level<a.plan.hingeLevels;level++){
   for(U j=a.plan.hingeOffsets[level]+lane;j<a.plan.hingeOffsets[level+1];j+=group.x)legacyHinge(s,a.plan.hingeOrder[j],a.hinges);
   threadgroup_barrier(mem_flags::mem_device);
 }
}
kernel void legacyShellKernel(constant Scene& s [[buffer(0)]],constant LegacyArguments& a [[buffer(1)]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;legacySweep(s,a.faces,a.hinges,bool(a.reverse));}
kernel void fineInit(constant FineScene& s [[buffer(0)]]){*s.invalid=0;}
kernel void fineDraw(constant FineScene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.bindingsN)drawFine(s,i);}
kernel void fineGather(constant FineScene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.n)gatherFine(s,i);}
kernel void fineCheck(constant FineScene& s [[buffer(0)]]){checkFine(s);}
kernel void fineRelax(constant FineScene& s [[buffer(0)]],uint i [[thread_position_in_grid]]){if(i<s.f)relaxFine(s,i);}
struct RigidArguments {RigidScene shapes;device Real* reactions;device const U* admitted;Real muS,muK;U first;};
kernel void projectRigidKernel(constant Scene& s [[buffer(0)]],constant RigidArguments& a [[buffer(1)]],uint i [[thread_position_in_grid]],constant GateArgs& gate [[buffer(7)]]){if(!allows(gate))return;if(i<s.n)projectRigidNode(s,i,a.shapes,a.reactions,a.muS,a.muK,bool(a.first),a.admitted);}
kernel void shellLayout(device ulong* out [[buffer(0)]]){out[0]=sizeof(Scene);out[1]=sizeof(Vec);out[2]=sizeof(Material);out[3]=sizeof(Face);out[4]=sizeof(Hinge);out[5]=sizeof(FaceWork);out[6]=sizeof(HingeWork);out[7]=sizeof(Control);out[8]=sizeof(ContactScene);out[9]=sizeof(ContactNode);out[10]=sizeof(Bounds);out[11]=sizeof(ContactStats);out[12]=sizeof(CapsuleScene);out[13]=sizeof(SkinContactScene);out[14]=sizeof(CrossContact);out[15]=sizeof(KinematicStats);out[16]=sizeof(Attachment);out[17]=sizeof(SampleTable);out[18]=sizeof(Support);out[19]=sizeof(RigidBox);out[20]=sizeof(LinkArguments);out[21]=sizeof(SupportArguments);out[22]=sizeof(BoxArguments);out[23]=sizeof(OccupancyGrid);out[24]=sizeof(OccupancyArm);out[25]=sizeof(OccupancyTrial);out[26]=sizeof(RigidFrame);out[27]=sizeof(RigidScene);out[28]=sizeof(RigidArguments);out[29]=sizeof(RigidNode);out[30]=sizeof(LegacyArguments);out[31]=sizeof(LegacyLayerArguments);out[32]=sizeof(ContactWorkspace);out[33]=sizeof(ContactPair);out[34]=sizeof(ContactPlan);out[35]=sizeof(CrossWorkspace);out[36]=sizeof(CrossLayerArgs);out[37]=sizeof(CrossPair);out[38]=sizeof(SkinWorkspace);out[39]=sizeof(SkinPair);out[40]=sizeof(SkinPlan);out[41]=sizeof(OuterTrialWork);out[42]=sizeof(OuterWorkOwner);out[43]=sizeof(OuterWorkFinish);}
'''

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output',type=pathlib.Path);p.add_argument('--header',action='store_true');args=p.parse_args();text=source();args.output.write_text('static constexpr const char* biomeMetalSource=R"METAL('+text+')METAL";\n' if args.header else text)
