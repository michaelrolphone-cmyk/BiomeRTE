// Device-resident variational shell equations from textile_shell.js.
// Binary64 portable and CUDA share the exact kernel source. This first
// protocol is a numerical shell qualification adapter, not a replacement
// for the complete contact/accepted-work solver until all families port.
#include <algorithm>
#include <memory>
#include <cerrno>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <vector>
#include <unordered_map>
#include <type_traits>
#ifdef __CUDACC__
#include <cuda_runtime.h>
#include <cooperative_groups.h>
#define HD __host__ __device__
#define KERNEL __global__
#else
#define HD
#define KERNEL static
#endif
#if !defined(__CUDACC__) && !defined(BIOME_METAL)
#define ROOM_PORTABLE_SKIN_LOD 1
#endif
using U=uint32_t;
constexpr U MAGIC=0x32534654u;
constexpr double EPS=2.2204460492503130808472633361816e-16, PI=3.1415926535897932384626433832795;
struct Vec {
 double x,y,z;
 HD Vec operator+(Vec b)const{return {x+b.x,y+b.y,z+b.z};}
 HD Vec operator-(Vec b)const{return {x-b.x,y-b.y,z-b.z};}
 HD Vec operator*(double a)const{return {x*a,y*a,z*a};}
 HD Vec& operator+=(Vec b){x+=b.x;y+=b.y;z+=b.z;return *this;}
 HD double dot(Vec b)const{return x*b.x+y*b.y+z*b.z;}
 HD Vec cross(Vec b)const{return {y*b.z-z*b.y,z*b.x-x*b.z,x*b.y-y*b.x};}
 HD double sq()const{return dot(*this);}
};
HD static double maxd(double a,double b){return a>b?a:b;}
HD static double mind(double a,double b){return a<b?a:b;}
HD static double wrap(double x){return x-2*PI*floor(x/(2*PI)+.5);}
HD static bool isFinite(double x){return std::isfinite(x);}
#include "ordered_contact.hpp"
struct Material {
 double C[9],compression[3],hardening[3],loss[3],relax,relaxTime,viscosity;
};
struct Face { U idx[3],mat; double u[3],v[3],area; };
struct Hinge { U idx[4]; double k,rest; };
#include "kinematic_contact.hpp"
#include "capsule_parallel.hpp"
#include "skin_contact.hpp"
#include "coupled_contact.hpp"
#include "ordered_parallel.hpp"
#include "occupancy_contact.hpp"
struct Incident { U kind,index,slot,reserved; };
struct Control { double oldEnergy,slope,step,newEnergy,tension; U failure,active,accepted,tries; };
struct Header { U magic,op,n,f,h,materials,incidents,passes; double dt,previousDt,gravity,drag,hingeViscosity; };
struct Reply { U magic,status,device,n,f,accepted,tries,reserved; double energy,tension,wallMs,deviceMs; };
static_assert(sizeof(Header)==72&&sizeof(Reply)==64&&sizeof(Vec)==24&&sizeof(Face)==72&&sizeof(Hinge)==32&&sizeof(Material)==168&&sizeof(Incident)==16);
struct FaceWork {
 Vec Uv,W,first[3],second[3];
 double e[3],start[3],diag[3],energy,iu,iv;
};
struct HingeWork { Vec grad[4];double theta,start,energy,diag[4]; };
struct Scene {
 U n,f,h; const Face* faces; const Hinge* hinges; const Material* materials;
 const U* offsets; const Incident* incident;const double* inv;
 Vec *p,*prev,*predicted,*old,*direction;
 double *q,*nodeDiag,*nodeEnergy;FaceWork* fw;HingeWork* hw;Control* control;
 double dt,gravity,drag,previousDt,hingeViscosity;
 const OccupancyGrid* occupancy=nullptr;const U* occupancyRoots=nullptr;U occupancyCount=0;
 OccupancyTrial* occupancyTrial=nullptr,*occupancyAccepted=nullptr;
 double* occupancyReactions=nullptr;U* occupancyRanks=nullptr,*occupancySequence=nullptr,*occupancyTouched=nullptr;
 bool occupancyProjected=false;
};
HD static bool frame(const Face& t,const Vec* p,FaceWork& r){
 const Vec A=p[t.idx[0]],B=p[t.idx[1]],D=p[t.idx[2]],d=D-A,b=B-A;
 const Vec u={b.x*t.u[1]+d.x*t.u[2],b.y*t.u[1]+d.y*t.u[2],b.z*t.u[1]+d.z*t.u[2]};
 const Vec w={d.x*t.v[2]+B.x*t.v[1]+A.x*(-t.v[1]),d.y*t.v[2]+B.y*t.v[1]+A.y*(-t.v[1]),d.z*t.v[2]+B.z*t.v[1]+A.z*(-t.v[1])};
 const double du=sqrt(u.sq()),dv=sqrt(w.sq());
 r.Uv=u;r.W=w;r.e[0]=du-1;r.e[1]=dv-1;r.e[2]=u.dot(w);r.iu=1/du;r.iv=1/dv;
 return du>=1e-12&&dv>=1e-12;
}
HD static double response(const Material&r,const double* e,const double* q,double* stress,double* diag){
 double energy=0;
 for(U i=0;i<3;i++){
   double x=e[i],y=x-q[i],k=r.C[3*i+i],h=r.hardening[i];
   double a=x<0?k*r.compression[i]:k,b=y<0?k*r.compression[i]:k;
   U j=(i+1)%3,l=(i+2)%3;
   double t=r.C[3*i+j]*e[j]+r.C[3*i+l]*e[l],u=r.C[3*i+j]*q[j]+r.C[3*i+l]*q[l];
   stress[i]=(1-r.relax)*x*(a+h*x*x)+r.relax*y*(b+h*y*y)+t-r.relax*u;
   diag[i]=(1-r.relax)*(a+3*h*x*x)+r.relax*(b+3*h*y*y);
   energy+=.5*((1-r.relax)*x*(a*x+.5*h*x*x*x+t)+r.relax*y*(b*y+.5*h*y*y*y+t-u));
   double loss=r.loss[i];if(loss&&x>0&&q[i]>0){
     double z=mind(x,q[i]),z2=z*z,ra=z/q[i],ratio=ra*ra*ra;
     energy-=loss*z2*(k*.5+h*z2*.25-ratio*(k/5+h*z2/7));
     if(x<q[i]){
       stress[i]-=loss*x*(k+h*z2)*(1-ratio);
       diag[i]-=loss*((k+3*h*z2)*(1-ratio)-3*ratio*(k+h*z2));
     }
   }
 }
 return energy;
}
HD static bool hingeFrame(const Hinge&h,const Vec*p,HingeWork&r){
 const Vec A=p[h.idx[0]],B=p[h.idx[1]],C=p[h.idx[2]],D=p[h.idx[3]],ab=B-A;
 double len=sqrt(ab.sq());if(len<1e-12)return false;
 Vec axis=ab*(1/len),c=C-A,d=D-A,n=axis.cross(c),m=d.cross(axis);
 double u=sqrt(n.sq()),v=sqrt(m.sq());if(mind(u,v)<1e-12)return false;
 r.theta=atan2(axis.dot(n.cross(m)),n.dot(m));
 Vec na=n*(-1/(u*u)),nb=m*(-1/(v*v));double a=c.dot(axis)/len,b=d.dot(axis)/len;
 r.grad[0]=na*(a-1)+nb*(b-1);r.grad[1]=na*(-a)+nb*(-b);r.grad[2]=na;r.grad[3]=nb;return true;
}
// One thread per immutable material element; adjacency gather below retains
// the same face then hinge summation order at each welded node.
HD static void evaluateFace(Scene s,U i,bool gradient){
 const Face&t=s.faces[i];FaceWork&r=s.fw[i];const Material&mat=s.materials[t.mat];
 if(!frame(t,s.p,r)){r.energy=INFINITY;if(gradient)for(U j=0;j<3;j++){r.first[j]={};r.second[j]={};r.diag[j]=0;}return;}
 double stress[3],d[3],energy=response(mat,r.e,s.q+3*i,stress,d);
 double rate=mat.viscosity/s.dt,viscous=0,scale=s.dt*s.dt;
 if(!gradient){
   // localImplicitObjective accumulates nine individual products.
   // Factoring the sum as in the derivative path shifts the Armijo test.
   for(U a=0;a<3;a++)for(U b=0;b<3;b++)
     viscous+=(r.e[a]-r.start[a])*mat.C[3*a+b]*(r.e[b]-r.start[b]);
   r.energy=t.area*(energy+.5*mat.viscosity/s.dt*viscous);return;
 }
 for(U a=0;a<3;a++){double f=0;for(U b=0;b<3;b++)f+=mat.C[3*a+b]*(r.e[b]-r.start[b]);viscous+=(r.e[a]-r.start[a])*f;stress[a]+=rate*f;d[a]+=rate*mat.C[3*a+a];}
 r.energy=(t.area*scale)*(energy+.5*rate*viscous);
 double area=t.area*scale,a=stress[0]*r.iu,b=stress[1]*r.iv,c=stress[2],uu=r.Uv.sq(),vv=r.W.sq(),uv=r.Uv.dot(r.W);
 for(U j=0;j<3;j++){
   double x=t.u[j],y=t.v[j];
   r.first[j]=r.Uv*(area*(a*x+c*y));r.second[j]=r.W*(area*(b*y+c*x));
   r.diag[j]=area*(d[0]*x*x+d[1]*y*y+d[2]*(x*x*vv+y*y*uu+2*x*y*uv));
 }
}
HD static void evaluateHinge(Scene s,U i,bool gradient){
 const Hinge&h=s.hinges[i];HingeWork&r=s.hw[i];
 if(!hingeFrame(h,s.p,r)){r.energy=INFINITY;if(gradient)for(U j=0;j<4;j++){r.grad[j]={};r.diag[j]=0;}return;}
 double rate=s.hingeViscosity/s.dt,x=wrap(r.theta-h.rest),y=wrap(r.theta-r.start),k=s.dt*s.dt*h.k;
 r.energy=.5*(gradient?k:h.k)*(x*x+rate*y*y);
 if(gradient)for(U j=0;j<4;j++){Vec g=r.grad[j];r.diag[j]=k*(1+rate)*g.sq();r.grad[j]=g*(k*(x+rate*y));}
}
HD static void predictFrom(Scene s,U i,Vec p,Vec previous){
 Vec delta=(p-previous)*(exp(-s.drag*s.dt)*s.dt/s.previousDt);
 s.prev[i]=p;s.p[i]=p+delta;s.p[i].y-=s.gravity*s.dt*s.dt;s.predicted[i]=s.p[i];
}
HD static void predict(Scene s,U i){
 if(i<s.n)predictFrom(s,i,s.p[i],s.prev[i]);
}
HD static Bounds emptyBounds(){return {{INFINITY,INFINITY,INFINITY},{-INFINITY,-INFINITY,-INFINITY}};}
HD static Bounds pointEnvelope(Vec p){return {p,p};}
#ifdef __CUDACC__
__global__ void kObserveBounds(Scene s,Bounds* output,bool initial){
 __shared__ Bounds parts[128];U lane=threadIdx.x;
 Bounds b=emptyBounds();
 for(U i=lane;i<s.n;i+=blockDim.x){
   b=joinBounds(b,pointEnvelope(s.p[i]));
   if(initial)b=joinBounds(b,pointEnvelope(s.prev[i]));
 }
 parts[lane]=b;__syncthreads();
 for(U width=64;width;width/=2){if(lane<width)parts[lane]=joinBounds(parts[lane],parts[lane+width]);__syncthreads();}
 if(!lane)*output=initial?parts[0]:joinBounds(*output,parts[0]);
}
#endif
HD static void initialFace(Scene s,U i){
 FaceWork&r=s.fw[i];if(!frame(s.faces[i],s.prev,r)){r.start[0]=r.start[1]=r.start[2]=NAN;return;}
 for(U j=0;j<3;j++)r.start[j]=r.e[j];
}
HD static void initialHinge(Scene s,U i){HingeWork&r=s.hw[i];r.start=hingeFrame(s.hinges[i],s.prev,r)?r.theta:0;}
struct NodeGradient {Vec g;double diagonal;};
HD static NodeGradient gatherGradient(Scene s,U i){
 Vec p=s.p[i];s.old[i]=p;double mass=s.inv[i]?1/s.inv[i]:0,d=mass;
 Vec g=(p-s.predicted[i])*mass;s.nodeEnergy[i]=.5*mass*(p-s.predicted[i]).sq();
 for(U k=s.offsets[i];k<s.offsets[i+1];k++){
   Incident a=s.incident[k];
   if(!a.kind){FaceWork&w=s.fw[a.index];g+=w.first[a.slot];g+=w.second[a.slot];d+=w.diag[a.slot];}
   else{HingeWork&w=s.hw[a.index];g+=w.grad[a.slot];d+=w.diag[a.slot];}
 }
 return {g,d};
}
HD static void scalarDirection(Scene s,U i,NodeGradient row){
 Vec g=row.g;double d=row.diagonal;
 s.nodeDiag[i]=s.inv[i]?g.sq()/d:0;s.direction[i]=s.inv[i]?g*(-1/d):Vec{0,0,0};
}
HD static void gather(Scene s,U i){scalarDirection(s,i,gatherGradient(s,i));}
HD static void startSearch(Control& c,double energy,double slope){
 if(!isFinite(energy)||!isFinite(slope)){c.failure=1;c.active=0;return;}
 c.oldEnergy=energy;c.slope=slope;c.step=.4;c.active=slope>0&&!c.failure;
}
#ifndef __CUDACC__
static void beginLine(Scene s){
 Control&c=*s.control;double energy=0,slope=0;
 // Same deterministic binary64 reduction order as the JS objective.
 // Parallel terms, serial reduction on the device, no host sync/readback.
 for(U i=0;i<s.n;i++){energy+=s.nodeEnergy[i];slope+=s.nodeDiag[i];}
 for(U i=0;i<s.f;i++)energy+=s.fw[i].energy;
 for(U i=0;i<s.h;i++)energy+=s.hw[i].energy;
 startSearch(c,energy,slope);
}
#endif
HD static void occupancyTrialPoint(Scene s,U i){
 if(!s.occupancyProjected)return;
 Vec& p=s.p[i];for(U j=0;j<s.occupancyCount;j++){
   auto& row=s.occupancyTrial[size_t(j)*s.n+i];row={};Vec before=p;
   if(occupancyProject(s.occupancy[j],p,s.old[i],false,&s.control->failure)){
     Vec normal=p-before;double depth=sqrt(normal.sq());if(depth>1e-12)row={normal,depth};
   }
 }
}
HD static void touchOccupancy(Scene s,U j,U i){
 U& rank=s.occupancyRanks[size_t(j)*s.n+i];if(rank==UINT32_MAX)rank=(*s.occupancySequence)++;
}
HD static bool acceptOccupancyRow(Scene s,U j,U i){
 auto at=size_t(j)*s.n+i;const auto& row=s.occupancyTrial[at];if(!row.depth)return false;
 auto& accepted=s.occupancyAccepted[at];accepted.normal+=row.normal;accepted.depth+=row.depth;
 double& force=s.occupancyReactions[size_t(s.occupancyRoots[j])*s.n+i];if(force<0)force=0;
 force+=row.depth/(s.inv[i]*s.dt*s.dt);return true;
}
HD static void acceptOccupancyTrials(Scene s){
 if(!s.occupancyProjected)return;
 for(U i=0;i<s.n;i++)for(U j=0;j<s.occupancyCount;j++)if(acceptOccupancyRow(s,j,i))touchOccupancy(s,j,i);
}
HD static void occupancyInit(Scene s,U i){
 if(i>=s.n)return;
 for(U j=0;j<s.occupancyCount;j++){
   size_t at=size_t(j)*s.n+i;s.occupancyRanks[at]=UINT32_MAX;s.occupancyReactions[size_t(s.occupancyRoots[j])*s.n+i]=-1;
   s.occupancyAccepted[at]={};s.occupancyTrial[at]={};s.occupancyTouched[at]=0;
 }
 if(!i)*s.occupancySequence=0;
}
HD static void occupancySweep(Scene s,U i){
 if(i>=s.n)return;for(U j=0;j<s.occupancyCount;j++){auto at=size_t(j)*s.n+i;s.occupancyAccepted[at]={};s.occupancyTouched[at]=0;}
}
HD static void occupancyFinishSweep(Scene s){
 for(U i=0;i<s.n;i++)for(U j=0;j<s.occupancyCount;j++)if(s.occupancyTouched[size_t(j)*s.n+i])touchOccupancy(s,j,i);
}
#ifdef __CUDACC__
__global__ void kOccupancyInit(Scene s){occupancyInit(s,blockIdx.x*blockDim.x+threadIdx.x);}
__global__ void kOccupancySweep(Scene s){occupancySweep(s,blockIdx.x*blockDim.x+threadIdx.x);}
// One independent update per node/grid pair. Stable tiled ballot prefixes
// assign first-touch ranks in the original node-major order, including
// when an earlier sweep has already ranked a subset of these rows.
template<bool trial> __device__ static void occupancyBlock(Scene s){
 __shared__ U counts[4];
 U lane=threadIdx.x%32,warp=threadIdx.x/32,next=*s.occupancySequence;
 size_t rows=size_t(s.n)*s.occupancyCount;
 for(size_t base=0;base<rows;base+=blockDim.x){
   size_t k=base+threadIdx.x,at=0;bool fresh=false;
   if(k<rows){
     U i=U(k)/s.occupancyCount,j=U(k)%s.occupancyCount;at=size_t(j)*s.n+i;
     bool touched=trial?acceptOccupancyRow(s,j,i):s.occupancyTouched[at]!=0;
     fresh=touched&&s.occupancyRanks[at]==UINT32_MAX;
   }
   U mask=__ballot_sync(0xffffffffu,fresh);
   if(!lane)counts[warp]=__popc(mask);
   __syncthreads();
   if(fresh){
     U rank=next+__popc(mask&((1u<<lane)-1));
     for(U j=0;j<warp;j++)rank+=counts[j];
     s.occupancyRanks[at]=rank;
   }
   next+=counts[0]+counts[1]+counts[2]+counts[3];
   __syncthreads();
 }
 if(!threadIdx.x)*s.occupancySequence=next;
}
__global__ void kOccupancyFinish(Scene s){occupancyBlock<false>(s);}
#endif
HD static void propose(Scene s,U i){
 if(!s.control->active)return;
 if(s.inv[i]){s.p[i]=s.old[i]+s.direction[i]*s.control->step;occupancyTrialPoint(s,i);}
}
HD static void decideSearch(Scene s,double cost){
 Control&c=*s.control;
 if(c.failure){c.active=0;return;}
 c.tries++;c.newEnergy=cost;
 if(isFinite(cost)&&cost<=c.oldEnergy-c.step*c.slope*1e-4){c.active=0;c.accepted++;acceptOccupancyTrials(s);return;}
 c.step*=.5;
 if(c.step<=EPS){for(U i=0;i<s.n;i++)s.p[i]=s.old[i];c.active=0;}
}
#ifndef __CUDACC__
static void acceptLine(Scene s){
 Control&c=*s.control;if(!c.active)return;double cost=0;
 for(U i=0;i<s.f;i++)cost+=s.fw[i].energy;
 for(U i=0;i<s.h;i++)cost+=s.hw[i].energy;
 cost*=s.dt*s.dt;
 for(U i=0;i<s.n;i++)if(s.inv[i])cost+=.5*(s.p[i]-s.predicted[i]).sq()/s.inv[i];
 decideSearch(s,cost);
}
#endif
HD static void history(Scene s,U i){
 FaceWork&r=s.fw[i];const Face&t=s.faces[i];const Material&mat=s.materials[t.mat];
 if(!frame(t,s.p,r)){r.energy=INFINITY;return;}
 double* q=s.q+3*i,alpha=mat.relax?-expm1(-s.dt/mat.relaxTime):0;
 for(U j=0;j<3;j++)if(alpha)q[j]+=alpha*(r.e[j]-q[j]);
 for(U j=0;j<2;j++)if(mat.loss[j])q[j]=r.e[j]<=1e-12?0:maxd(q[j],r.e[j]);
 double stress[3],diag[3];r.energy=t.area*response(mat,r.e,q,stress,diag);
}
#ifndef __CUDACC__
static void finalEnergy(Scene s){
 Control&c=*s.control;double membrane=0,bending=0,kinetic=0,gravity=0,tension=0;
 for(U i=0;i<s.f;i++){membrane+=s.fw[i].energy;tension=maxd(tension,maxd(s.fw[i].e[0],s.fw[i].e[1]));}
 for(U i=0;i<s.h;i++){
   HingeWork&r=s.hw[i];
   if(!hingeFrame(s.hinges[i],s.p,r)){c.failure=1;return;}
   double x=wrap(r.theta-s.hinges[i].rest);
   bending+=.5*s.hinges[i].k*(x*x);
 }
 for(U i=0;i<s.n;i++)if(s.inv[i]){
   kinetic+=.5*(s.p[i]-s.prev[i]).sq()/(s.inv[i]*s.dt*s.dt);
   gravity+=9.81*s.p[i].y/s.inv[i];
 }
 double e=membrane+bending+kinetic+gravity*s.gravity/9.81;
 c.newEnergy=e;c.tension=tension;if(!isFinite(e))c.failure=1;
}
#endif
#ifdef __CUDACC__
#define PER(NAME,COUNT,FN) __global__ void NAME(Scene s){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<s.COUNT&&!s.control->failure){FN;}}
__global__ void kPredict(Scene s,const Vec* accepted,const Vec* previous){
 U i=blockIdx.x*blockDim.x+threadIdx.x;
 if(i<s.n&&!s.control->failure)predictFrom(s,i,accepted[i],previous[i]);
}
PER(kStartFace,f,initialFace(s,i))
PER(kStartHinge,h,initialHinge(s,i))
PER(kFace,f,evaluateFace(s,i,true))
PER(kHinge,h,evaluateHinge(s,i,true))
PER(kGather,n,gather(s,i))
PER(kPropose,n,propose(s,i))
PER(kLineFace,f,if(s.control->active)evaluateFace(s,i,false))
PER(kLineHinge,h,if(s.control->active)evaluateHinge(s,i,false))
PER(kHistory,f,history(s,i))
// Exact fallback for ambiguous Armijo decisions and the final work receipt.
// The four independent final sums run concurrently in separate warps.
enum class Term { Inertia, Slope, FaceCost, HingeCost, Trial, Kinetic, Gravity, SavedFace, SavedHinge };
__device__ double* energyTile(){
 __shared__ double tile[1024];
 return tile;
}
template<Term term,bool family=false> __device__ double orderedTerms(Scene s,U count,double start){
 constexpr U tileSize=family?256:1024;
 U lane=family?threadIdx.x%32:threadIdx.x;
 double* tile=energyTile()+(family?threadIdx.x/32*tileSize:0);
 for(U offset=0;offset<count;){
   const U n=min(count-offset,tileSize);
   for(U j=lane;j<n;j+=family?32:blockDim.x){
     U i=offset+j;double value;
     if constexpr(term==Term::Inertia)value=s.nodeEnergy[i];
     if constexpr(term==Term::Slope)value=s.nodeDiag[i];
     if constexpr(term==Term::FaceCost)value=s.fw[i].energy;
     if constexpr(term==Term::HingeCost)value=s.hw[i].energy;
     if constexpr(term==Term::Trial)value=s.inv[i]?.5*(s.p[i]-s.predicted[i]).sq()/s.inv[i]:0;
     if constexpr(term==Term::Kinetic)value=s.inv[i]?
       .5*(s.p[i]-s.prev[i]).sq()/(s.inv[i]*s.dt*s.dt):0;
     if constexpr(term==Term::Gravity)value=s.inv[i]?9.81*s.p[i].y/s.inv[i]:0;
     if constexpr(term==Term::SavedFace)value=s.fw[i].diag[0];
     if constexpr(term==Term::SavedHinge)value=s.hw[i].diag[0];
     tile[j]=value;
   }
   if constexpr(family)__syncwarp();else __syncthreads();
   if(!lane){
     #pragma unroll 8
     for(U j=0;j<n;j++)start+=tile[j];
   }
   if constexpr(family)__syncwarp();else __syncthreads();
   offset+=n;
 }
 return start;
}
__device__ void startBlock(Scene s){
 double e=orderedTerms<Term::Inertia>(s,s.n,0);
 double slope=orderedTerms<Term::Slope>(s,s.n,0);
 e=orderedTerms<Term::FaceCost>(s,s.f,e);
 e=orderedTerms<Term::HingeCost>(s,s.h,e);
 if(!threadIdx.x)startSearch(*s.control,e,slope);
}
__device__ void decideBlock(Scene s,double cost){
 // Take the identical scalar decision. No rows belong to its lane:
 // the whole block performs the resulting commit or restore below.
 if(!threadIdx.x){
   Scene scalar=s;scalar.n=0;scalar.occupancyProjected=false;
   decideSearch(scalar,cost);
 }
 __syncthreads();
 if(s.control->active||s.control->failure)return;
 if(s.control->step<=EPS){
   for(U i=threadIdx.x;i<s.n;i+=blockDim.x)s.p[i]=s.old[i];
 }else if(s.occupancyProjected)occupancyBlock<true>(s);
}
__device__ void acceptBlock(Scene s){
 double e=orderedTerms<Term::FaceCost>(s,s.f,0);
 e=orderedTerms<Term::HingeCost>(s,s.h,e);
 e=orderedTerms<Term::Trial>(s,s.n,e*(s.dt*s.dt));
 decideBlock(s,e);
}
__global__ void kBegin(Scene s){if(!s.control->failure)startBlock(s);}
__global__ void kAccept(Scene s){if(!s.control->failure&&s.control->active)acceptBlock(s);}
__global__ void kFinalHinges(Scene s){
 U i=blockIdx.x*blockDim.x+threadIdx.x;
 if(i>=s.h||s.control->failure)return;
 HingeWork&r=s.hw[i];r.energy=INFINITY;
 if(hingeFrame(s.hinges[i],s.p,r)){
   const double x=wrap(r.theta-s.hinges[i].rest);
   r.energy=.5*s.hinges[i].k*(x*x);
 }
}
__global__ void kFinal(Scene s){
 if(s.control->failure)return;
 __shared__ double parts[4],peak[128];
 U lane=threadIdx.x,warp=lane/32;
 double partial;
 if(warp==0)partial=orderedTerms<Term::FaceCost,true>(s,s.f,0);
 if(warp==1)partial=orderedTerms<Term::HingeCost,true>(s,s.h,0);
 if(warp==2)partial=orderedTerms<Term::Kinetic,true>(s,s.n,0);
 if(warp==3)partial=orderedTerms<Term::Gravity,true>(s,s.n,0);
 if(!(lane%32))parts[warp]=partial;
 double tension=0;bool invalid=false;
 for(U i=lane;i<s.f;i+=blockDim.x){
   double x=maxd(s.fw[i].e[0],s.fw[i].e[1]);
   if(!isFinite(x)||(x==0&&signbit(x)))invalid=true;
   tension=maxd(tension,x);
 }
 peak[lane]=tension;
 if(__syncthreads_or(invalid)){
   if(!lane){peak[0]=0;for(U i=0;i<s.f;i++)peak[0]=maxd(peak[0],maxd(s.fw[i].e[0],s.fw[i].e[1]));}
 }else{
   for(U d=64;d;d/=2){if(lane<d)peak[lane]=maxd(peak[lane],peak[lane+d]);__syncthreads();}
 }
 if(!lane){
   double e=parts[0]+parts[1]+parts[2]+parts[3]*s.gravity/9.81;
   s.control->newEnergy=e;s.control->tension=peak[0];
   if(!isFinite(e))s.control->failure=1;
 }
}
__global__ void kContactPoints(ContactScene c){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<c.n)pointBounds(c,i);}
__global__ void kContactBounds(ContactScene c,U depth,bool edges){U i=blockIdx.x*blockDim.x+threadIdx.x;
 if(edges){if(i<c.edgeNodes)treeBounds(c,c.edgeTree,c.edgeBounds,i,depth);}
 else if(i<c.triNodes)treeBounds(c,c.triTree,c.triangles,i,depth);
}
__global__ void kOrderedSelf(ContactScene c){countSchedule(0,0,0,true);orderedSelf(c);}
__global__ void kCapsulePoints(CapsuleScene s){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<s.n)capsulePointBounds(s,i);}
__global__ void kCapsules(CapsuleScene s){if(measureCapsuleSchedule)capsuleScheduleCounters[4]++;projectKinematicCapsules(s);}
__global__ void kSkin(SkinContactScene s){countSchedule(2,0,0,true);orderedSkin(s);}
__global__ void kCross(CrossContact c,bool edges){countSchedule(1,0,0,true);orderedCross(c,edges);}
__global__ void kCrossClockAdvance(CrossContact c){crossClockAdvance(c);}
static void check(cudaError_t e){if(e!=cudaSuccess)throw std::runtime_error(cudaGetErrorString(e));}
#endif

#ifdef ROOM_PORTABLE_SKIN_LOD
// The scalar diagonal bounds in-plane stiffness also in the normal
// direction, where the membrane strain Jacobian vanishes. In a measured
// spatial retry use its positive trace on the *local tangent plane* of
// each incident face. Retain the isotropic mass and hinge diagonal.
// Cholesky gives a descent direction. The full objective and Armijo
// slope still decide every actual nonlinear step.
struct TangentBlock {
 double xx,yy,zz,xy=0,xz=0,yz=0;
 explicit TangentBlock(double mass):xx(mass),yy(mass),zz(mass){}
 void scalar(double d){xx+=d;yy+=d;zz+=d;}
 void face(const FaceWork& f,double d){
   Vec n=f.Uv.cross(f.W);double area2=n.sq();
   if(!(d>0&&area2>0)){scalar(d);return;}
   double k=d/area2;
   xx+=k*(n.y*n.y+n.z*n.z);yy+=k*(n.x*n.x+n.z*n.z);zz+=k*(n.x*n.x+n.y*n.y);
   xy-=k*n.x*n.y;xz-=k*n.x*n.z;yz-=k*n.y*n.z;
 }
 bool descend(Vec g,Vec& direction,double& slope)const{
   if(!(xx>0))return false;
   double a=sqrt(xx),b=xy/a,c=xz/a,d2=yy-b*b;
   if(!(d2>0))return false;
   double d=sqrt(d2),e=(yz-b*c)/d,f2=zz-c*c-e*e;
   if(!(f2>0))return false;
   double u=g.x/a,v=(g.y-b*u)/d,z=(g.z-c*u-e*v)/f2;
   double y=(v-e*z)/d,x=(u-b*y-c*z)/a;
   Vec p{-x,-y,-z};double decrease=-g.dot(p);
   if(!(decrease>0&&isFinite(decrease)))return false;
   direction=p;slope=decrease;return true;
 }
};
static void gatherDirectional(Scene s,U i){
 auto row=gatherGradient(s,i);
 if(s.inv[i]){
   TangentBlock block(1/s.inv[i]);
   for(U k=s.offsets[i];k<s.offsets[i+1];k++){
     Incident a=s.incident[k];
     if(a.kind)block.scalar(s.hw[a.index].diag[a.slot]);
     else block.face(s.fw[a.index],s.fw[a.index].diag[a.slot]);
   }
   if(block.descend(row.g,s.direction[i],s.nodeDiag[i]))return;
 }
 scalarDirection(s,i,row);
}
#endif

// One worker per inherited pipe pair. Account for *all* live arrays,
// including backups and contact scratch. Driver mappings are separate.
static size_t usedBytes=0,budget=SIZE_MAX;
#ifdef __CUDACC__
static cudaStream_t stream;
// Explicit diagnostic mode; never synchronize ordinary/profiled sweeps.
static void traceLaunch(const char* kernel){
 if(!std::getenv("TEXTILE_GPU_TRACE"))return;
 auto e=cudaGetLastError();if(e==cudaSuccess)e=cudaStreamSynchronize(stream);
 if(e!=cudaSuccess)throw std::runtime_error(std::string(kernel)+": "+cudaGetErrorString(e));
}

// Optional owner-requested profiling. Event markers never synchronize a
// sweep or change the physical decision; durations are read only at the
// final accepted/rejected report boundary and must not be summed across
// nested categories.
enum class ProfilePhase:U {Setup,Prepare,Upload,Download,Copy,Predict,Descent,BVH,SelfPairs,CrossPairs,SkinBVH,SkinPairs,Capsules,Links,RigidFloor,Fine,History,Energy,OuterWork,AcceptedReadback,CapsuleBroadPhase,CapsuleSchedule,CapsuleApply,CapsuleReduction,SkinBroadPhase,SkinSchedule,SkinApply,SkinReduction,SelfBroadPhase,SelfProjection,CrossBroadPhase,CrossProjection,Count};
struct PhaseSample {cudaEvent_t begin{},end{};U phase=0;size_t bytes=0;double hostMs=0;};
static bool phaseProfile=false,phaseProfileFault=false;
static std::vector<PhaseSample> phaseSamples;
struct ProfileScope {
 PhaseSample sample{};bool active=false;std::chrono::steady_clock::time_point host;
 explicit ProfileScope(ProfilePhase p,size_t bytes=0){
   if(!phaseProfile)return;sample.phase=U(p);sample.bytes=bytes;host=std::chrono::steady_clock::now();
   if(cudaEventCreate(&sample.begin)!=cudaSuccess){phaseProfileFault=true;return;}
   if(cudaEventCreate(&sample.end)!=cudaSuccess){cudaEventDestroy(sample.begin);phaseProfileFault=true;return;}
   if(cudaEventRecord(sample.begin,stream)!=cudaSuccess){cudaEventDestroy(sample.begin);cudaEventDestroy(sample.end);phaseProfileFault=true;return;}
   active=true;
 }
 ~ProfileScope(){
   if(!active)return;sample.hostMs=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-host).count();
   if(cudaEventRecord(sample.end,stream)==cudaSuccess){try{phaseSamples.push_back(sample);return;}catch(...){}}
   cudaEventDestroy(sample.begin);cudaEventDestroy(sample.end);phaseProfileFault=true;
 }
};
#define GPU_PROFILE(p) ProfileScope profileScope_##p(ProfilePhase::p)
#define GPU_PROFILE_BYTES(p,n) ProfileScope profileScope_##p(ProfilePhase::p,n)

// One serial worker and one stream. Timing handles may be reused after
// each interval consumes the preceding elapsed-time receipt.
static cudaEvent_t intervalBegin{},intervalEnd{};
static void runOrderedBatch(OrderedBatch batch,int blocks,bool edges){
 U tiles=1+(batch.queries-1)/128;
 {
   ProfileScope profile(batch.shared()?ProfilePhase::CrossBroadPhase:ProfilePhase::SelfBroadPhase);
   kOrderedCount<<<tiles,128,0,stream>>>(batch);traceLaunch("kOrderedCount");
   kOrderedPrefix<<<1,128,0,stream>>>(batch);traceLaunch("kOrderedPrefix");
   kOrderedEmit<<<tiles,128,0,stream>>>(batch);traceLaunch("kOrderedEmit");
 }
 {
   ProfileScope profile(batch.shared()?ProfilePhase::CrossProjection:ProfilePhase::SelfProjection);
   if(!blocks){
     kApplyContactBlock<<<1,128,0,stream>>>(batch,edges);traceLaunch("kApplyContactBlock");
     return;
   }
   void* args[]={&batch,&edges};
   auto kernel=batch.shared()?reinterpret_cast<void*>(kApplyCrossGraph):reinterpret_cast<void*>(kApplyLayers);
   check(cudaLaunchCooperativeKernel(kernel,std::min(blocks,int((batch.capacity+127)/128)),128,args,0,stream));
   traceLaunch(batch.shared()?"kApplyCrossGraph":"kApplyLayers");
 }
}
struct BackgroundStream {
 BackgroundStream(){
   int low,high;check(cudaDeviceGetStreamPriorityRange(&low,&high));
   check(cudaStreamCreateWithPriority(&stream,cudaStreamNonBlocking,low));
   check(cudaEventCreate(&intervalBegin));check(cudaEventCreate(&intervalEnd));
 }
 ~BackgroundStream(){cudaEventDestroy(intervalBegin);cudaEventDestroy(intervalEnd);cudaStreamDestroy(stream);}
};
#else
#define GPU_PROFILE(p) (void)0
#define GPU_PROFILE_BYTES(p,n) (void)0
#endif
struct Attachment {
 U index[8],first,second; double weight[8]; Vec goal;
 double stiffness,slack,capacity,lambda;
};
static_assert(sizeof(Attachment)==160);
// A material sample follows the face frame, including the derivative
// of its unit normal. Repeated nodes across faces share a single
// gradient slot, in the CPU Map's insertion order.
struct MaterialSample {
 U vertex[3],slot[3];
 double weight[3],detail[3],mix;
};
static_assert(sizeof(MaterialSample)==80);
struct SampleTable { const MaterialSample* rows; const U* nodes; Vec* grad; };
HD static Vec endpoint(Scene s,const Attachment& link,U side,SampleTable t){
 const U count=side?link.second:link.first,off=side*4;
 if(!count)return link.goal;
 Vec p{};
 if(count!=5){
   for(U j=off;j<off+count;j++)p+=s.p[link.index[j]]*link.weight[j];
   return p;
 }
 for(U k=link.index[off];k<link.index[off+1];k++){
   const auto& r=t.rows[k];
   Vec a=s.p[r.vertex[0]],b=s.p[r.vertex[1]],c=s.p[r.vertex[2]];
   Vec e=b-a,v=c-a,n=e.cross(v);
   double length=sqrt(n.sq());
   Vec q=a*r.weight[0]+b*r.weight[1]+c*r.weight[2];
   q+=e*r.detail[0];q+=v*r.detail[1];
   q+=(n*(length>0?1/length:1))*r.detail[2];
   p+=q*r.mix;
 }
 return p;
}
HD static void sampleGradient(Scene s,const U* span,SampleTable t,Vec d){
 for(U i=span[2];i<span[3];i++)t.grad[i]=Vec{};
 for(U k=span[0];k<span[1];k++){
   const auto& r=t.rows[k];
   Vec g0=d*(r.weight[0]-r.detail[0]-r.detail[1]);
   Vec g1=d*(r.weight[1]+r.detail[0]),g2=d*(r.weight[2]+r.detail[1]);
   if(r.detail[2]){
     Vec a=s.p[r.vertex[0]],e=s.p[r.vertex[1]]-a,q=s.p[r.vertex[2]]-a,n=e.cross(q);
     double length=sqrt(n.sq());
     if(length>0){
       n=n*(1/length);
       Vec v=(d+n*(-n.dot(d)))*(r.detail[2]/length);
       Vec db=q.cross(v),dc=v.cross(e);
       g1+=db;g2+=dc;g0=g0-db-dc;
     }
   }
   t.grad[r.slot[0]]+=g0*r.mix;
   t.grad[r.slot[1]]+=g1*r.mix;
   t.grad[r.slot[2]]+=g2*r.mix;
 }
}
HD static void projectLinks(Scene s,Attachment* links,U count,SampleTable t){
 for(U l=0;l<count;l++){
   auto& link=links[l];
   Vec d=endpoint(s,link,1,t)-endpoint(s,link,0,t);
   double len=sqrt(d.sq());
   if(len<1e-12)continue;
   d=d*(1/len);
   double compliance[2]={};
   for(U side=0;side<2;side++){
     const U n=side?link.second:link.first,off=4*side;
     const U* span=link.index+off;
     if(n==5){
       sampleGradient(s,span,t,d);
       for(U i=span[2];i<span[3];i++)compliance[side]+=t.grad[i].sq()*s.inv[t.nodes[i]];
     }else for(U j=0;j<n;j++)compliance[side]+=(d*link.weight[off+j]).sq()*s.inv[span[j]];
   }
   double alpha=1/(s.dt*s.dt*link.stiffness);
   double dl=(len-link.slack-alpha*link.lambda)/(compliance[0]+compliance[1]+alpha);
   double next=mind(link.capacity*s.dt*s.dt,maxd(0,link.lambda+dl));
   for(U side=0;side<2;side++){
     const U n=side?link.second:link.first,off=4*side;
     const U* span=link.index+off;
     double scale=(side?-1:1)*(next-link.lambda);
     if(n==5){
       // The first endpoint may have changed a shared face.
       if(side)sampleGradient(s,span,t,d);
       for(U i=span[2];i<span[3];i++){
         U node=t.nodes[i];s.p[node]+=t.grad[i]*(scale*s.inv[node]);
       }
     }else for(U j=0;j<n;j++){
       U node=span[j];s.p[node]+=(d*link.weight[off+j])*(scale*s.inv[node]);
     }
   }
   link.lambda=next;
 }
}
HD static double attachmentPotential(Scene s,const Attachment& link,SampleTable t){
 double distance=sqrt((endpoint(s,link,0,t)-endpoint(s,link,1,t)).sq());
 double x=maxd(0,distance-link.slack),elastic=mind(x,link.capacity/link.stiffness);
 return link.stiffness*elastic*(x-.5*elastic);
}
HD static double linkPotential(Scene s,const Attachment* links,U count,SampleTable t){
 double total=0;
 for(U i=0;i<count;i++)total+=attachmentPotential(s,links[i],t);
 return total;
}
struct DrivenInput {U index,reserved;Vec origin,goal;};
struct DrivenWork {double positive,signedWork;};
static_assert(sizeof(DrivenInput)==56);
HD static DrivenWork updateDriven(Scene s,Attachment* links,const DrivenInput* rows,U n,SampleTable t,double from,double to){
 DrivenWork d{};
 for(U i=0;i<n;i++){
   auto r=rows[i];auto& link=links[r.index];
   link.goal=r.origin+(r.goal-r.origin)*from;
   double before=attachmentPotential(s,link,t);
   link.goal=r.origin+(r.goal-r.origin)*to;
   double work=attachmentPotential(s,link,t)-before;
   d.positive+=maxd(0,work);d.signedWork+=work;
 }
 return d;
}
#ifdef __CUDACC__
// Goal changes are independent: prepareDriven verifies that each index
// appears at most once. Compute the expensive endpoint frames in parallel,
// then fold just the scalar work in original row order.
template<bool driven> __device__ static DrivenWork attachmentWork(Scene s,Attachment* links,const DrivenInput* rows,U n,SampleTable t,double from,double to){
 __shared__ double tile[128];
 DrivenWork out{};
 for(size_t base=0;base<n;base+=blockDim.x){
   U count=min(n-U(base),blockDim.x);size_t i=base+threadIdx.x;
   if(i<n){
     if constexpr(driven)tile[threadIdx.x]=updateDriven(s,links,rows+i,1,t,from,to).signedWork;
     else tile[threadIdx.x]=attachmentPotential(s,links[i],t);
   }
   __syncthreads();
   if(!threadIdx.x)for(U j=0;j<count;j++){
     if constexpr(driven)out.positive+=maxd(0,tile[j]);
     out.signedWork+=tile[j];
   }
   __syncthreads();
 }
 return out;
}
__global__ void kLinkPotential(Scene s,Attachment* links,U n,SampleTable t,double* out){
 auto work=attachmentWork<false>(s,links,nullptr,n,t,0,0);
 if(!threadIdx.x)*out=work.signedWork;
}
__global__ void kDriven(Scene s,Attachment* links,const DrivenInput* rows,U n,SampleTable t,double from,double to,DrivenWork* result){
 auto work=attachmentWork<true>(s,links,rows,n,t,from,to);
 if(!threadIdx.x)*result=work;
}
#endif
// Exact box() local coordinates, first entry face and projection order
// from room_fabric.js. Projection occurs after self-contact, before floor.
// Rotations are encoded using the same Math.sin/cos as the authored box.
struct RigidBox { Vec center,half,lo,hi;double cosine,sine; };
static_assert(sizeof(RigidBox)==112);
HD static bool projectBox(Vec& p,Vec prev,const RigidBox& b){
 if(maxd(p.x,prev.x)<b.lo.x||mind(p.x,prev.x)>b.hi.x||
    maxd(p.y,prev.y)<b.lo.y||mind(p.y,prev.y)>b.hi.y||
    maxd(p.z,prev.z)<b.lo.z||mind(p.z,prev.z)>b.hi.z)return false;
 Vec a=p-b.center,c=prev-b.center;
 double cs=b.cosine,sn=b.sine;
 double q[]={a.x*cs-a.z*sn,a.y,a.x*sn+a.z*cs};
 double old[]={c.x*cs-c.z*sn,c.y,c.x*sn+c.z*cs};
 double half[]={b.half.x,b.half.y,b.half.z};
 int face=0;bool outside=false;double depth=INFINITY;
 for(int j=0;j<3;j++){
   double d=half[j]-fabs(q[j]);
   if(d<depth){depth=d;face=j;}
   if(fabs(old[j])>=half[j])outside=true;
 }
 if(outside){
   double enter=-INFINITY,exit=INFINITY;int hit=-1;
   for(int j=0;j<3;j++){
     double v=q[j]-old[j];
     if(fabs(v)<1e-9){if(fabs(old[j])>half[j])return false;continue;}
     double t0=(-half[j]-old[j])/v,t1=(half[j]-old[j])/v,first=mind(t0,t1);
     if(first>=enter){enter=first;hit=j;}
     exit=mind(exit,maxd(t0,t1));if(enter>exit)return false;
   }
   if(hit<0||enter<-.000001||enter>=1||exit<=0)return false;
   face=hit;
 }else if(depth<=0)return false;
 q[face]=half[face]*((old[face]?old[face]:q[face])<0?-1:1);
 p={b.center.x+q[0]*cs+q[2]*sn,b.center.y+q[1],b.center.z+q[2]*cs-q[0]*sn};
 return true;
}
HD static void projectBoxes(Scene s,U i,const RigidBox* boxes,U count,double* reactions,double ms,double mk,bool first,const U* admitted=nullptr){
 Vec& p=s.p[i];const Vec old=s.prev[i];
 for(U j=0;j<count;j++){
   double& normalForce=reactions[size_t(j)*s.n+i];
   if(first)normalForce=-1; // Distinguish no contact from a zero reaction.
   if(admitted&&!admitted[j])continue;
   Vec before=p;
   if(!projectBox(p,old,boxes[j]))continue;
   Vec n=p-before;double depth=sqrt(n.sq());
   if(normalForce<0)normalForce=0;
   if(depth>=1e-12){
     normalForce+=depth/(s.inv[i]*s.dt*s.dt);
     if(n.sq()>1e-24){
       n=n*(1/depth);Vec slide=p-old;slide+=n*(-slide.dot(n));
       double length=sqrt(slide.sq());
       if(length>0)p+=slide*(length<=ms*depth?-1:-mk*depth/length);
     }
   }
 }
}
#ifdef __CUDACC__
__global__ void kBoxes(Scene s,const RigidBox* boxes,U count,double* reactions,double ms,double mk,bool first,const U* admitted=nullptr){
 U i=blockIdx.x*blockDim.x+threadIdx.x;
 if(i<s.n)projectBoxes(s,i,boxes,count,reactions,ms,mk,first,admitted);
}
#endif
#include "rigid_scene.hpp"
HD static void expandAdmission(Bounds* box,const Attachment* links,U n,const U* ids=nullptr){
 for(U i=0;i<n;i++){const auto& link=links[ids?ids[i]:i];if(!link.second)*box=joinBounds(*box,pointEnvelope(link.goal));}
 box->lo+=Vec{-.10,-.10,-.10};box->hi+=Vec{.10,.10,.10};
}
HD static void accumulateOuterEnvelope(Bounds* out,const Bounds* step,const Attachment* links,U n,const U* ids){
 *out=joinBounds(*out,*step);
 for(U i=0;i<n;i++){const auto& link=links[ids?ids[i]:i];if(!link.second)*out=joinBounds(*out,pointEnvelope(link.goal));}
}
HD static bool continuousFloor(const Vec* p,const Vec* prev,U n,double r){
 for(U i=0;i<n;i++)if(fabs(p[i].y-r)>EPS||fabs(prev[i].y-r)>EPS)return false;return true;
}
#ifdef __CUDACC__
// Ordered adjacent subranges retain the rightmost equal extremum,
// including the sign of zero. Nonfinite driven goals take the original
// fold, since a NaN would invalidate associativity of min/max.
__device__ static void linkEnvelope(Bounds* out,const Bounds* step,const Attachment* links,U n,const U* ids){
 __shared__ Bounds ranges[32];
 U lane=threadIdx.x;
 Bounds b=emptyBounds();bool invalid=false;
 for(size_t i=size_t(n)*lane/32;i<size_t(n)*(lane+1)/32;i++){
   const auto& link=links[ids?ids[i]:i];if(link.second)continue;
   Vec v=link.goal;invalid|=!isFinite(v.x)||!isFinite(v.y)||!isFinite(v.z);
   b=joinBounds(b,pointEnvelope(v));
 }
 if(__any_sync(0xffffffffu,invalid)){
   if(!lane){
     if(step)accumulateOuterEnvelope(out,step,links,n,ids);
     else expandAdmission(out,links,n,ids);
   }
   return;
 }
 ranges[lane]=b;__syncwarp();
 for(U span=1;span<32;span*=2){
   if(!(lane%(2*span)))ranges[lane]=joinBounds(ranges[lane],ranges[lane+span]);
   __syncwarp();
 }
 if(!lane){
   if(step)*out=joinBounds(*out,*step);
   if(ranges[0].lo.x!=INFINITY)*out=joinBounds(*out,ranges[0]);
   if(!step)expandAdmission(out,nullptr,0);
 }
}
__global__ void kExpandAdmission(Bounds* box,const Attachment* links,U n,const U* ids){linkEnvelope(box,nullptr,links,n,ids);}
__global__ void kOuterEnvelope(Bounds* out,const Bounds* step,const Attachment* links,U n,const U* ids){linkEnvelope(out,step,links,n,ids);}
__global__ void kMaskBoxes(const RigidBox* boxes,U n,const Bounds* b,U* mask){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<n)mask[i]=overlap(*b,{boxes[i].lo,boxes[i].hi});}
__global__ void kMaskCapsules(const CapsuleInput* caps,U n,const Bounds* b,U* mask){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<n)mask[i]=overlap(*b,caps[i].bounds);}
__global__ void kMaskRigids(RigidScene s,const Bounds* b,U* mask){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<s.count)mask[i]=s.nodes[s.roots[i]].type==4||overlap(*b,s.nodes[s.roots[i]].bounds);}
__global__ void kContinuousFloor(const Vec* p,const Vec* prev,U n,double r,U* out){
 bool off=false;
 for(U i=threadIdx.x;i<n;i+=blockDim.x)if(fabs(p[i].y-r)>EPS||fabs(prev[i].y-r)>EPS){off=true;break;}
 bool any=__syncthreads_or(off);if(!threadIdx.x)*out=!any;
}
#endif
struct Support {double force,offsetX,offsetZ;};
HD static void floorContact(Scene s,U i,Support* out,double radius,double ms,double mk,bool continuous){
 Vec& p=s.p[i];Vec old=s.prev[i];double depth=radius-p.y;
 if(depth<=0)return;
 p.y+=depth;out[i].force+=depth/(s.inv[i]*s.dt*s.dt);
 Vec d=p-old;d.y=0;double distance=sqrt(d.sq());
 if(!distance)return;
 if(!continuous){p+=d*(distance<=ms*depth?-1:-mk*depth/distance);return;}
 double dt=s.dt,b=s.drag,acceleration=mk*depth/(dt*dt),v=distance*exp(b*dt)/dt;
 double stop=acceleration==0?INFINITY:b?log1p(v*b/acceleration)/b:v/acceleration;
 double t=mind(stop,dt),k=b*t,decay=k?-expm1(-k)/k:1;
 double integral=k<1e-4?.5-k/6+k*k/24:(1-decay)/k;
 double travel=t*(v*decay-acceleration*t*integral),speed=t==stop?0:v*exp(-k)-acceleration*t*decay;
 double offset=(travel-speed*dt)/distance;
 out[i].offsetX=d.x*offset;out[i].offsetZ=d.z*offset;
 p+=d*(travel/distance-1);
}
HD static void finishSupport(Scene s,U i,Support* out){
 s.prev[i].x+=out[i].offsetX;s.prev[i].z+=out[i].offsetZ;
}
#ifdef __CUDACC__
#include "energy_parallel.hpp"
#endif
// Within each consecutive warp of links keep every earlier dependency.
// All slots in a sampled endpoint are private to that endpoint, and its
// node span includes every vertex its normal and gradient will read.
// Include pinned nodes too: projectLinks writes them even at zero weight.
// Hash collisions only add dependencies. Consecutive tiles never overlap.
#if defined(__CUDACC__) || defined(BIOME_LINK_LAYER_REFERENCE)
template<bool mark> HD static U linkDependencies(const Attachment& link,SampleTable t,U bit,U* owners){
 U deps=0;
 for(U side=0;side<2;side++){
   U n=side?link.second:link.first;const U* span=link.index+4*side;
   const U* nodes=n==5?t.nodes+span[2]:span;
   U count=n==5?span[3]-span[2]:n;
   for(U i=0;i<count;i++){
     U& mask=owners[nodes[i]%256];
     if constexpr(mark){
#ifdef __CUDA_ARCH__
       atomicOr(&mask,bit);
#else
       mask|=bit;
#endif
     }else deps|=mask;
   }
 }
 return deps&(bit-1);
}
// In a prepared native table the second endpoint is *either* an authored
// node span (seam) or a world goal (grip). Cache the 32-bit schedule only
// in the inactive variant. Driven rows update goals, never seam entries.
// This adds no device allocation, no change to the pipe layout or the
// immutable caller data, and resets copy the plan along with the links.
HD static void setLinkDeps(Attachment& link,U mask){
 if(link.second)link.goal.x=double(mask);else link.index[4]=mask;
}
HD static U getLinkDeps(const Attachment& link){return link.second?U(link.goal.x):link.index[4];}
#endif
#ifdef __CUDACC__
__global__ void kLinkPlan(Attachment* links,U count,SampleTable t){
 __shared__ U owners[256];
 U lane=threadIdx.x,bit=1u<<lane,i=blockIdx.x*32+lane;
 for(U k=lane;k<256;k+=32)owners[k]=0;
 __syncwarp();
 if(i<count)linkDependencies<true>(links[i],t,bit,owners);
 __syncwarp();
 if(i<count)setLinkDeps(links[i],linkDependencies<false>(links[i],t,bit,owners));
}
__global__ void kLinks(Scene s,Attachment* links,U count,SampleTable t){
 U lane=threadIdx.x,bit=1u<<lane;
 for(size_t base=0;base<count;base+=32){
   size_t i=base+lane;
   U deps=i<count&&count>1?getLinkDeps(links[i]):0;
   U pending=__ballot_sync(0xffffffffu,i<count);
   while(pending){
     bool ready=(pending&bit)&&!(pending&deps);
     U done=__ballot_sync(0xffffffffu,ready);
     if(ready)projectLinks(s,links+i,1,t);
     __syncwarp();
     pending&=~done;
   }
 }
}
__global__ void kSupport(Scene s,Support* out,double r,double ms,double mk,bool slide){
 U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<s.n)floorContact(s,i,out,r,ms,mk,slide);
}
__global__ void kVelocity(Scene s,Support* out){
 U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<s.n)finishSupport(s,i,out);
}
// Avoid issuing the remaining 50 line trials once Armijo succeeds.
// Every thread enters and leaves a grid barrier on the same decision.
__device__ U measureDescent=0;
__device__ unsigned long long descentCycles[5]{};
__global__ void kDescent(Scene s){
 auto grid=cooperative_groups::this_grid();
 U rank=grid.thread_rank(),stride=grid.size();
 if(s.control->failure)return;
 const bool profile=rank==0&&measureDescent;unsigned long long mark=profile?clock64():0;
 EnergyPair terms{};
 for(U i=rank;i<s.f;i+=stride){evaluateFace(s,i,true);terms.a.add(s.fw[i].energy);}
 for(U i=rank;i<s.h;i+=stride){evaluateHinge(s,i,true);terms.a.add(s.hw[i].energy);}
 grid.sync();
 for(U i=rank;i<s.n;i+=stride){gather(s,i);terms.a.add(s.nodeEnergy[i]);terms.b.add(s.nodeDiag[i]);}
 grid.sync();
 if(profile){auto now=clock64();descentCycles[0]+=now-mark;mark=now;}
 publishEnergies(s,terms);
 grid.sync();
 SearchRange prior{};
 if(!blockIdx.x)prior=beginParallel(s);
 grid.sync();
 if(profile){auto now=clock64();descentCycles[1]+=now-mark;mark=now;}
 while(s.control->active){
   for(U i=rank;i<s.n;i+=stride)propose(s,i);
   grid.sync();
   if(profile){auto now=clock64();descentCycles[2]+=now-mark;mark=now;}
   terms={};
   const bool first=s.control->step==.4;
   for(U i=rank;i<s.f;i+=stride){
     if(first)s.fw[i].diag[0]=s.fw[i].energy;
     evaluateFace(s,i,false);terms.a.add(s.fw[i].energy);
   }
   for(U i=rank;i<s.h;i+=stride){
     if(first)s.hw[i].diag[0]=s.hw[i].energy;
     evaluateHinge(s,i,false);terms.a.add(s.hw[i].energy);
   }
   for(U i=rank;i<s.n;i+=stride)if(s.inv[i])terms.b.add(.5*(s.p[i]-s.predicted[i]).sq()/s.inv[i]);
   if(profile){auto now=clock64();descentCycles[3]+=now-mark;mark=now;}
   publishEnergies(s,terms);
   grid.sync();
   if(!blockIdx.x)acceptParallel(s,prior);
   grid.sync();
   if(profile){auto now=clock64();descentCycles[4]+=now-mark;mark=now;}
 }
}
#endif
struct DeferredOrderScene {const Bounds* tri;const Bounds* edge;const U* triLeaves;const U* edgeLeaves;Bounds* out;U nf,ne;};
HD static void gatherDeferredBounds(DeferredOrderScene s,U i){
 if(i<s.nf)s.out[i]=s.tri[s.triLeaves[i]];
 else if(i-s.nf<s.ne)s.out[i]=s.edge[s.edgeLeaves[i-s.nf]];
}
#ifdef __CUDACC__
__global__ void kDeferredBounds(DeferredOrderScene s){U i=blockIdx.x*blockDim.x+threadIdx.x;gatherDeferredBounds(s,i);}
#endif
#include "outer_contact.hpp"
#ifdef BIOME_METAL
#include "metal_runtime.hpp"
#endif
// Host timings are a nested tree, separate from CUDA event durations.
// Exclusive times partition active command wall time, including device
// waits. Time spent idle waiting for the next command is never charged.
enum class HostPhase:U {Startup,Orchestration,Input,Setup,Prepare,Allocation,Upload,Download,Copy,Solve,Output,
#ifdef ROOM_PORTABLE_SKIN_LOD
 OuterInterval,Trial,BeginInterval,Descend,LineSearch,Attachments,RefitContact,SolveContact,
 CrossContact,External,SolveSkin,FinishInterval,
#endif
 Count};
// CPU wall-time intervals nest in the existing host profiler. A parent
// excludes timed children but retains untimed loop and dispatch costs.
#ifdef ROOM_PORTABLE_SKIN_LOD
#define CPU_PHASE(name) HostScope cpuPhase##name(HostPhase::name)
#else
#define CPU_PHASE(name) ((void)0)
#endif
struct HostSample {uint64_t calls=0,bytes=0;double inclusive=0,exclusive=0;};
static_assert(sizeof(HostSample)==32);
static std::array<HostSample,U(HostPhase::Count)> hostSamples{};
static bool hostProfile=false;
static uint64_t allocatedBytes=0,allocationCount=0,peakLiveBytes=0,swapBytes=0,streamWaits=0;
struct HostScope {
 using Clock=std::chrono::steady_clock;
 static inline HostScope* current=nullptr;
 HostScope* parent=nullptr;
 HostSample* row=nullptr;
 Clock::time_point started;
 double children=0;
 explicit HostScope(HostPhase phase,size_t bytes=0){
   if(!hostProfile)return;
   row=&hostSamples[U(phase)];row->calls++;row->bytes+=bytes;
   parent=current;current=this;started=Clock::now();
 }
 void finish(){
   if(!row)return;
   const double elapsed=std::chrono::duration<double,std::milli>(Clock::now()-started).count();
   row->inclusive+=elapsed;row->exclusive+=elapsed-children;
   if(parent)parent->children+=elapsed;
   current=parent;row=nullptr;
 }
 ~HostScope(){finish();}
};
#ifdef __CUDACC__
static void waitStream(){if(hostProfile)streamWaits++;check(cudaStreamSynchronize(stream));}
static float intervalElapsed(){
 check(cudaGetLastError());check(cudaEventRecord(intervalEnd,stream));
 if(hostProfile)streamWaits++;
 check(cudaEventSynchronize(intervalEnd));
 float elapsed=0;check(cudaEventElapsedTime(&elapsed,intervalBegin,intervalEnd));
 return elapsed;
}
#endif

template<class T> struct Buffer {
 T* data=nullptr;size_t n=0;
 ~Buffer(){release();}
 void release(){
 if(!n)return;
 HostScope cost(HostPhase::Allocation);
#ifdef __CUDACC__
 if(data)cudaFree(data);
#elif defined(BIOME_METAL)
 if(data)metalRuntime().release(data);
#else
 delete[] data;
#endif
 usedBytes-=n*sizeof(T);data=nullptr;n=0;
 }
 void allocate(size_t count){
 if(count==n&&data)return;
 release();if(!count)return;
 HostScope cost(HostPhase::Allocation,count*sizeof(T));
 if(count>(budget-usedBytes)/sizeof(T))throw std::runtime_error("Device buffer admission exceeded");
 // A failed optional allocation must not leave a nonzero size at a
 // null address or debit a subsequent retry's remaining admission.
#ifdef __CUDACC__
 check(cudaMalloc(reinterpret_cast<void**>(&data),count*sizeof(T)));
#elif defined(BIOME_METAL)
 data=static_cast<T*>(metalRuntime().allocate(count*sizeof(T)));
#else
 data=new T[count];
#endif
 n=count;usedBytes+=n*sizeof(T);
 if(hostProfile){allocatedBytes+=n*sizeof(T);allocationCount++;peakLiveBytes=std::max<uint64_t>(peakLiveBytes,usedBytes);}
 }
 // Both allocations remain live and owned. No caller may retain a
 // candidate pointer after commit. Checkpoint buffers are independent.
 void exchange(Buffer& other){
   if(n!=other.n)throw std::runtime_error("Buffer exchange topology mismatch");
   std::swap(data,other.data);if(hostProfile)swapBytes+=n*sizeof(T);
 }
 void zeroScalar(){
   if(n!=1)throw std::runtime_error("Invalid scalar zero");
#ifdef __CUDACC__
   check(cudaMemsetAsync(data,0,sizeof(T),stream));
#else
   T value{};upload(&value);
#endif
 }
 void upload(const T* p){if(!n)return;HostScope cost(HostPhase::Upload,n*sizeof(T));GPU_PROFILE_BYTES(Upload,n*sizeof(T));
#ifdef BIOME_METAL
 metalRuntime().flush();
#endif
#ifdef __CUDACC__
 check(cudaMemcpyAsync(data,p,n*sizeof(T),cudaMemcpyHostToDevice,stream));waitStream();
#else
 if constexpr(std::is_same_v<T,Control>||std::is_same_v<T,ContactStats>){
   if(n!=1)throw std::runtime_error("Invalid scalar buffer size");
   *data=*p;
 }else if(n)std::copy(p,p+n,data);
#endif
 }
 void download(T* p)const{if(!n)return;HostScope cost(HostPhase::Download,n*sizeof(T));GPU_PROFILE_BYTES(Download,n*sizeof(T));
#ifdef BIOME_METAL
 metalRuntime().flush();
#endif
#ifdef __CUDACC__
 check(cudaMemcpyAsync(p,data,n*sizeof(T),cudaMemcpyDeviceToHost,stream));waitStream();
#else
 if constexpr(std::is_same_v<T,Control>||std::is_same_v<T,ContactStats>){
   if(n!=1)throw std::runtime_error("Invalid scalar buffer size");
   *p=*data;
 }else if(n)std::copy(data,data+n,p);
#endif
 }
 void copy(const Buffer&src){
 if(src.n!=n)throw std::runtime_error("Buffer topology mismatch");
 if(!n)return;
 HostScope cost(HostPhase::Copy,n*sizeof(T));GPU_PROFILE_BYTES(Copy,n*sizeof(T));
#ifdef __CUDACC__
 if(n)check(cudaMemcpyAsync(data,src.data,n*sizeof(T),cudaMemcpyDeviceToDevice,stream));
#elif defined(BIOME_METAL)
 if(n)metalRuntime().copy(data,src.data,n*sizeof(T));
#else
 if(n)std::copy(src.data,src.data+n,data);
#endif
 }
};
static void require(bool ok,const char* m){if(!ok)throw std::runtime_error(m);}
template<class T> static std::vector<T> readArray(size_t n){
 if(!n)return {};
 HostScope cost(HostPhase::Input,n*sizeof(T));
 std::vector<T> v(n);require(fread(v.data(),sizeof(T),n,stdin)==n,"Short request");return v;
}
template<class T> static void emit(const T*p,size_t n){
 if(!n)return;
 HostScope cost(HostPhase::Output,n*sizeof(T));
 require(fwrite(p,sizeof(T),n,stdout)==n,"Short response");
}
static void flushOutput(){
 HostScope cost(HostPhase::Output);
 require(fflush(stdout)==0,"Failed to flush response");
}
// The process is single-threaded and emits each article in full before
// touching the next. One reusable typed staging area serves all contexts.
struct Readback {
 std::vector<Vec> p,prev;
 std::vector<double> q,forces;
 std::vector<Support> support;
 std::vector<Attachment> links;
 std::vector<U> ranks;
 uint64_t bytes()const{
   return (p.capacity()+prev.capacity())*sizeof(Vec)+(q.capacity()+forces.capacity())*sizeof(double)
     +support.capacity()*sizeof(Support)+links.capacity()*sizeof(Attachment)+ranks.capacity()*sizeof(U);
 }
};
static Readback staging;

#include "fine_history.hpp"
#include "legacy_shell.hpp"
#include "skin_interval.hpp"
#include "skin_parallel.hpp"
struct SkinTopology {
 Buffer<EdgeIds> edges;Buffer<ContactNode> triTree,edgeTree;
 Buffer<U> faces,offsets,incident;U depth=0;
};
// An interpolated body and its proved BVHs depend only on the immutable
// sweep and exact interval endpoints. All coupled pieces use the same
// subdivision and a single serial stream. Never share garment state.
struct SkinSweep {
 uint64_t generation=0;
 Buffer<Vec> p,prev;Buffer<Bounds> points,triBounds,edgeBounds;
 SkinTreeBuild tri,edge;
 bool valid=false,boundsReady=false;
 double from=0,to=0;
};
#ifdef ROOM_PORTABLE_SKIN_LOD
// Only the optional host diagnostic carries these counters. The ordinary
// production proposal, retry and checkpoint protocols are unchanged.
static struct {
 uint64_t sweeps=0,inputs=0,leaves=0,partitions=0,prepareNs=0,solveNs=0;
} skinLod;
static bool demandSkinEnabled(){
 static const bool enabled=[](){
   const char* value=std::getenv("ROOM_PHYSICAL_SKIN_LOD");
   return !value||std::strcmp(value,"1")==0;
 }();
 return enabled;
}
static void refineSkinBranch(SkinSweep& sweep,bool edge,U node,const U* faces,const EdgeIds* edges){
 if(edge)sweep.edge.refine(node,sweep.edgeBounds.data,faces,edges,false);
 else sweep.tri.refine(node,sweep.triBounds.data,faces,edges,true);
}
#endif
struct SkinGeometry {
 SkinSweep sweep;
 std::shared_ptr<SkinTopology> topology;Buffer<Vec> p,prev;
 Buffer<Bounds> points,triBounds,edgeBounds;U identity=0;bool boundsReady=false;
 bool matches(U n,U nf,U ne,U nt,U nb)const{
   return p.n==n&&topology&&topology->faces.n==size_t(nf)*3&&topology->edges.n==ne&&topology->triTree.n==nt&&topology->edgeTree.n==nb;
 }
};
static std::unordered_map<U,std::weak_ptr<SkinGeometry>> sharedSkinGeometry;
#ifdef ROOM_PORTABLE_SKIN_LOD
#include "skin_coherence.hpp"
// Owned by exactly one immutable contact topology. The caller refits
// actual boxes before any self/cross writes. A padded traversal preserves
// the original leaf order and covers both ends of every potential pair
// until a single point escapes. Every hit still tests the two current
// frozen boxes and projects against live coordinates in serial order.
struct SelfNeighborhood {
 Buffer<Bounds> windows;
 Buffer<Vec> previous;
 Buffer<U> offsets,leaves;
 Buffer<SkinWitness> witnesses;
 bool valid=false;
 void configure(U n,U queries,U capacity){
   // Replace the portable worker's unused GPU graph scratch. Use the
   // original serial scan for tiny custom workspaces or memory pressure.
   size_t need=size_t(n)*(sizeof(Vec)+sizeof(Bounds))+(size_t(queries)+1)*sizeof(U)
              +size_t(capacity)*(sizeof(SkinWitness)+sizeof(U));
   size_t graph=size_t(capacity)*(sizeof(ContactPair)+sizeof(ContactStats)+3*sizeof(U));
   if(need>graph||need>budget-usedBytes)return;
   try{
     windows.allocate(n);previous.allocate(n);offsets.allocate(size_t(queries)+1);
     leaves.allocate(capacity);witnesses.allocate(capacity);
   }catch(const std::bad_alloc&){
     windows.release();previous.release();offsets.release();leaves.release();witnesses.release();
   }
 }
 bool covered(ContactScene c)const{
   if(!valid)return false;
   for(U i=0;i<c.n;i++)if(!SkinNeighborhood::contains(windows.data[i],c.points[i]))return false;
   return true;
 }
 void project(ContactScene c){
   if(!leaves.n){orderedSelf(c);return;}
   const bool reuse=covered(c);
   // A new step, rewind or changed initial coordinates invalidates the
   // time-zero separating planes independently of broad-phase coverage.
   const bool sameStart=reuse&&!std::memcmp(previous.data,c.prev,c.n*sizeof(Vec));
   if(!sameStart)std::memcpy(previous.data,c.prev,c.n*sizeof(Vec));
   const double pad=c.radius;
   if(!reuse)for(U i=0;i<c.n;i++)windows.data[i]=SkinNeighborhood::expand(c.points[i],pad);
   bool complete=true;U used=0;
   for(U q=0;q<c.n+c.edges;q++){
     const bool edge=q>=c.n;
     const auto* tree=edge?c.edgeTree:c.triTree;
     const auto* boxes=edge?c.edgeBounds:c.triangles;
     EdgeIds e=edge?c.edge[q-c.n]:EdgeIds{q,0};
     Bounds box=edge?joinBounds(c.points[e.a],c.points[e.b]):c.points[e.a];
     auto projectLeaf=[&](U i,SkinWitness* witness){
       const auto& n=tree[i];
       U ids[]{e.a,edge?e.b:n.ids[0],edge?n.ids[0]:n.ids[1],edge?n.ids[1]:n.ids[2]};
       narrowContact(c,ids,edge?2:1,witness);
     };
     if(reuse){
       for(U j=offsets.data[q];j<offsets.data[q+1];j++){
         auto& witness=witnesses.data[j];
         if(!sameStart)witness.kind=SkinWitness::Unknown;
         U i=leaves.data[j];if(overlap(box,boxes[i]))projectLeaf(i,&witness);
       }
       continue;
     }
     U order=edge?c.edgeOrder[q-c.n]:0,limit=edge?c.edgeNodes:c.triNodes;
     Bounds range=edge?joinBounds(windows.data[e.a],windows.data[e.b]):windows.data[e.a];
     offsets.data[q]=used;
     for(U i=0;i<limit;){
       const auto& n=tree[i];
       if((!edge||n.order>order)&&overlap(range,SkinNeighborhood::expand(boxes[i],pad))){
         if(!n.leaf){++i;continue;}
         U x=n.ids[0],y=n.ids[1];
         if(e.a!=x&&e.a!=y&&(edge?e.b!=x&&e.b!=y:e.a!=n.ids[2])){
           SkinWitness* witness=nullptr;
           if(used<leaves.n){
             leaves.data[used]=i;witness=&witnesses.data[used++];witness->kind=SkinWitness::Unknown;
           }else complete=false; // Stream all remaining rows, never truncate.
           if(overlap(box,boxes[i]))projectLeaf(i,witness);
         }
       }
       i=n.next;
     }
   }
   if(!reuse){offsets.data[c.n+c.edges]=used;valid=complete;}
 }
};
#endif
struct Worker {
#ifdef ROOM_PORTABLE_SKIN_LOD
 SkinNeighborhood neighborhood;
 SelfNeighborhood self;
#endif
 Buffer<Face> faces;Buffer<Hinge> hinges;Buffer<Material> mat;Buffer<U> offsets;Buffer<Incident> incident;
 Buffer<double> inv,q,acceptedQ,diag,nodeEnergy;
 Buffer<Vec> p,prev,acceptedP,acceptedPrev,predicted,old,direction;
 Buffer<FaceWork> fw;Buffer<HingeWork> hw;Buffer<Control> ctl;
 Header init{};bool ready=false,pending=false,legacy=false;double prior=0;U metalDescents=0;
 Buffer<Vec> legacyFaceLambda;Buffer<double> legacyHingeLambda;LegacyPlan legacyPlan;
#ifdef BIOME_METAL
 Buffer<MetalGateState> metalGate;
 bool canBatchInterval()const{return !rigidProtocol||metalRigidReady;}
#endif
 Buffer<EdgeIds> contactEdges;Buffer<U> edgeOrder,neighborOffsets,neighbors;
 Buffer<Vec> materialReference;Buffer<double> materialUV;bool materialCharts=true,initialForm=false;
 Buffer<ContactNode> triTree,edgeTree;Buffer<Bounds> pointBox,triBox,edgeBox;Buffer<ContactStats> contactStats;
 U deferredFlags=0,deferredIndex=0;bool deferredSuppressed=false;
 std::vector<ContactNode> deferredTri,deferredEdge;
 Buffer<U> deferredTriLeaves,deferredEdgeLeaves;
 Buffer<Bounds> deferredMetadata;

 U depth=0;double radius=0,muS=0,muK=0;bool contactReady=false,checkEvery=false;
 Buffer<U> queryCounts,queryOffsets,lastLevel,levelOffsets,levelOrder,levelCursor;
 Buffer<ContactPair> contactPairs;Buffer<ContactStats> contactRows;Buffer<ContactPlan> contactPlan;
 Buffer<RigidBox> boxes;Buffer<double> reactions;
 Buffer<RigidNode> rigidNodes;Buffer<U> rigidRoots;Buffer<RigidPlane> rigidPlanes;Buffer<SurfaceCell> rigidCells;bool rigidProtocol=false;
#ifdef BIOME_METAL
 Buffer<MetalRigidFrame> metalRigidFrames;U metalRigidDepth=0;bool metalRigidReady=false;
#endif
 Buffer<OccupancyGrid> occupancyGrids;Buffer<U> occupancyRoots,occupancyRanks,occupancyTouched,occupancySequence;
 Buffer<OccupancyTrial> occupancyTrial,occupancyAccepted;
 struct OccupancyStorage{U identity=0;Buffer<unsigned char> field;Buffer<OccupancyArm> arms;OccupancyGrid grid{};};
 std::vector<std::unique_ptr<OccupancyStorage>> occupancyStorage;
 U occupancyCount=0;
 Buffer<Bounds> sweptEnvelope,admissionEnvelope,outerEnvelope;bool trackEnvelope=false,outerAdmission=false;
 Buffer<U> admittedBoxes,admittedCapsules,admittedRigids,floorProof,outerAdmissionIndices;
 const Attachment* sharedAdmissionLinks=nullptr;
 FineHistory fine;
 Buffer<MaterialSample> sampleRows;Buffer<U> sampleNodes;Buffer<Vec> sampleGrad;
 SampleTable sampleTable(){return {sampleRows.data,sampleNodes.data,sampleGrad.data};}
 Buffer<Attachment> links,initialLinks;Buffer<Support> support;
 std::vector<unsigned char> drivenEligible;
 Buffer<double> linkPotentialValue;Buffer<DrivenInput> drivenInputs;Buffer<DrivenWork> drivenResult;
 Buffer<CapsuleInput> capsules,outerCapsules;Buffer<U> capsuleRanks;Buffer<KinematicStats> capsuleStats;
 U capsuleGroups=0;bool capsuleProtocol=false;
#ifdef __CUDACC__
 Buffer<CapsuleCandidate> capsuleRows;Buffer<ContactPlan> capsulePlan;Buffer<Bounds> capsulePrimitives,capsuleTilesBounds;
 Buffer<U> capsuleCounts,capsuleOffsets,capsuleLast,capsuleLevelOffsets,capsuleLevelOrder,capsuleLevelCursor;
 U capsuleCapacity=0,capsuleQueries=0,capsuleTiles=0,capsuleBlocks=0;int capsuleCooperativeBlocks=0;
 void prepareCapsuleWorkspace(){
   if(!capsules.n||!capacity)return;
   auto release=[&](){capsuleRows.release();capsulePlan.release();capsulePrimitives.release();capsuleTilesBounds.release();capsuleCounts.release();capsuleOffsets.release();capsuleLast.release();capsuleLevelOffsets.release();capsuleLevelOrder.release();capsuleLevelCursor.release();capsuleCapacity=capsuleQueries=capsuleTiles=capsuleBlocks=0;};
   const size_t primitives=size_t(init.f)+contactEdges.n;
   if(!primitives||primitives>UINT32_MAX||capsules.n>UINT32_MAX/primitives){release();return;}
   const U queries=U(primitives*capsules.n),tiles=U((primitives+127)/128),blocks=U(size_t(tiles)*capsules.n);
   if(capsuleCapacity==capacity&&capsuleQueries==queries)return;
   release();
   // Same admitted contact workspace as self/skin/cross. Overflow or
   // allocation failure retains the exact original device traversal.
   size_t bytes=size_t(capacity)*(sizeof(CapsuleCandidate)+3*sizeof(U))+(size_t(blocks)*2+init.n+4)*sizeof(U)+(primitives+tiles)*sizeof(Bounds)+sizeof(ContactPlan);
   if(bytes>budget-usedBytes)return;
   try{
     capsuleRows.allocate(capacity);capsulePlan.allocate(1);capsulePrimitives.allocate(primitives);capsuleTilesBounds.allocate(tiles);capsuleCounts.allocate(blocks);capsuleOffsets.allocate(size_t(blocks)+1);
     capsuleLast.allocate(init.n);capsuleLevelOffsets.allocate(size_t(capacity)+2);capsuleLevelOrder.allocate(capacity);capsuleLevelCursor.allocate(size_t(capacity)+1);
     int device=0,support=0,sm=0,active=0;check(cudaGetDevice(&device));check(cudaDeviceGetAttribute(&support,cudaDevAttrCooperativeLaunch,device));
     if(support){check(cudaDeviceGetAttribute(&sm,cudaDevAttrMultiProcessorCount,device));check(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&active,kCapsuleApply,128,0));}
     if(!support||!active){release();return;}
     capsuleCooperativeBlocks=sm*active;capsuleCapacity=capacity;capsuleQueries=queries;capsuleTiles=tiles;capsuleBlocks=blocks;
   }catch(const std::exception&){release();}
 }
 CapsuleWorkspace capsuleWorkspace(){return {capsuleQueries,capsuleTiles,capsuleBlocks,capsuleCapacity,capsulePrimitives.data,capsuleTilesBounds.data,capsuleCounts.data,capsuleOffsets.data,capsuleRows.data,capsuleLast.data,capsuleLevelOffsets.data,capsuleLevelOrder.data,capsuleLevelCursor.data,capsulePlan.data};}
#endif

 void prepareCapsules(){
   auto sizes=readArray<U>(2);
   require(sizes[0]<=budget/sizeof(CapsuleInput)&&((sizes[0]==0&&sizes[1]==0)||(sizes[1]>0&&sizes[1]<=sizes[0]))&&size_t(sizes[1])*init.n<=budget/sizeof(U),"Invalid capsule table");
   auto input=readArray<CapsuleInput>(sizes[0]);capsuleGroups=sizes[1];
   for(auto& c:input){
     require(c.group<capsuleGroups&&c.positive<=1&&c.radius>=0&&isFinite(c.radius),"Invalid capsule");
     for(Vec v:{c.a,c.b,c.oldA,c.oldB,c.bounds.lo,c.bounds.hi})require(isFinite(v.x)&&isFinite(v.y)&&isFinite(v.z),"Nonfinite capsule");
     require(c.bounds.lo.x<=c.bounds.hi.x&&c.bounds.lo.y<=c.bounds.hi.y&&c.bounds.lo.z<=c.bounds.hi.z,"Invalid capsule bounds");
   }
   if(capsules.n!=input.size())capsules.allocate(input.size());capsules.upload(input.data());
   if(capsuleRanks.n!=size_t(capsuleGroups)*init.n)capsuleRanks.allocate(size_t(capsuleGroups)*init.n);
   if(!capsuleStats.n)capsuleStats.allocate(1);
#ifdef __CUDACC__
   if(capsuleRanks.n)check(cudaMemsetAsync(capsuleRanks.data,255,capsuleRanks.n*sizeof(U),stream));check(cudaMemsetAsync(capsuleStats.data,0,sizeof(KinematicStats),stream));prepareCapsuleWorkspace();
#else
   std::fill_n(capsuleRanks.data,capsuleRanks.n,UINT32_MAX);*capsuleStats.data=KinematicStats{};
#endif
 }
 void beginOuterCapsules(){if(capsuleProtocol){if(outerCapsules.n!=capsules.n)outerCapsules.allocate(capsules.n);outerCapsules.copy(capsules);}}
 void updateOuterCapsules(double from,double to){
   if(!capsuleProtocol||!capsules.n)return;
#ifdef __CUDACC__
   {kCapsuleInterval<<<(capsules.n+127)/128,128,0,stream>>>(outerCapsules.data,capsules.data,U(capsules.n),from,to);traceLaunch("kCapsuleInterval");}
#elif defined(BIOME_METAL)
   metalRuntime().capsuleEndpoints(outerCapsules.data,capsules.data,U(capsules.n),from,to);
#else
   for(U i=0;i<capsules.n;i++)capsules.data[i]=capsuleInterval(outerCapsules.data[i],from,to);
#endif
 }
 void solveCapsules(double dt){GPU_PROFILE(Capsules);
   if(!capsuleProtocol||!capsules.n)return;
   CapsuleScene s{p.data,prev.data,inv.data,init.n,init.f,U(contactEdges.n),capsuleGroups,U(capsules.n),faces.data,contactEdges.data,capsules.data,pointBox.data,capsuleRanks.data,capsuleStats.data,radius,muS,muK,dt,outerAdmission?admittedCapsules.data:nullptr};
#ifdef __CUDACC__

   {GPU_PROFILE(CapsuleBroadPhase);kCapsulePoints<<<(s.n+127)/128,128,0,stream>>>(s);traceLaunch("kCapsulePoints");
     if(capsuleCapacity){auto w=capsuleWorkspace();kCapsuleFreezeBounds<<<w.tiles,128,0,stream>>>(s,w);traceLaunch("kCapsuleFreezeBounds");kCapsuleBroadCount<<<w.blocks,128,0,stream>>>(s,w);traceLaunch("kCapsuleBroadCount");
       kCapsulePrefix<<<1,1,0,stream>>>(w);traceLaunch("kCapsulePrefix");kCapsuleEmit<<<w.blocks,128,0,stream>>>(s,w);traceLaunch("kCapsuleEmit");}}
   if(capsuleCapacity){auto w=capsuleWorkspace();
     {GPU_PROFILE(CapsuleSchedule);kCapsuleLayers<<<1,1,0,stream>>>(s,w);traceLaunch("kCapsuleLayers");}
     {GPU_PROFILE(CapsuleApply);void* args[]={&s,&w};check(cudaLaunchCooperativeKernel(reinterpret_cast<void*>(kCapsuleApply),capsuleCooperativeBlocks,128,args,0,stream));traceLaunch("kCapsuleApply");}
     {GPU_PROFILE(CapsuleReduction);kCapsuleReduce<<<1,1,0,stream>>>(s,w);traceLaunch("kCapsuleReduce");}
   }else{GPU_PROFILE(CapsuleApply);kCapsules<<<1,1,0,stream>>>(s);traceLaunch("kCapsules");}

#elif defined(BIOME_METAL)
   metalRuntime().capsules(s);
#else
   for(U i=0;i<s.n;i++)capsulePointBounds(s,i);
#ifdef BIOME_CAPSULE_LAYER_REFERENCE
   capsuleLayerReference(s,capacity);
#else
   U admitted=0,segments=0;
   for(U i=0;i<s.count;i++)if(!s.admitted||s.admitted[i]){
     ++admitted;segments+=!capsuleSphere(s.bodies[i]);
   }
   CapsuleTiles faces,edges;
   if(admitted>1)faces.freeze(triBox.data,triBox.n,s.faces,[&](U i){return capsulePrimitiveBounds(s,i);});
   if(segments>1)edges.freeze(edgeBox.data,edgeBox.n,s.edges,[&](U i){return capsulePrimitiveBounds(s,s.faces+i);});
   projectKinematicCapsules(s,faces,edges);
#endif
#endif
 }
 std::shared_ptr<SkinGeometry> skinGeometry;Buffer<U> skinRanks;
 bool outerSkinActive=false,outerSkinMoving=false;
 void beginOuterSkin(bool moving){outerSkinMoving=moving&&skinProtocol;outerSkinActive=false;}
 bool updateOuterSkin(double from,double to){
   outerSkinActive=outerSkinMoving&&!(from==0&&to==1);
   if(!outerSkinActive)return true;
   auto& g=*skinGeometry;auto& t=*g.topology;auto& sweep=g.sweep;U n=U(g.p.n);
   if(sweep.valid&&sweep.from==from&&sweep.to==to)return true;
   HostScope cost(HostPhase::Prepare);
   sweep.valid=false;sweep.boundsReady=false;
   if(sweep.p.n!=n){sweep.p.allocate(n);sweep.prev.allocate(n);sweep.points.allocate(n);}
#ifdef __CUDACC__
   {kSkinEndpoints<<<(n+127)/128,128,0,stream>>>(g.prev.data,g.p.data,sweep.p.data,sweep.prev.data,n,from,to);traceLaunch("kSkinEndpoints");}
#elif defined(BIOME_METAL)
   metalRuntime().skinEndpoints(g.prev.data,g.p.data,sweep.p.data,sweep.prev.data,n,from,to);
#else
   for(U i=0;i<n;i++){
     Vec a=g.prev.data[i],b=g.p.data[i];
     sweep.p.data[i]=to==1?b:a+(b-a)*to;
     sweep.prev.data[i]=from==0?a:a+(b-a)*from;
   }
#endif
   if(sweep.triBounds.n!=t.triTree.n)sweep.triBounds.allocate(t.triTree.n);
   if(sweep.edgeBounds.n!=t.edgeTree.n)sweep.edgeBounds.allocate(t.edgeTree.n);
#ifdef ROOM_PORTABLE_SKIN_LOD
   auto timer=hostProfile?HostScope::Clock::now():HostScope::Clock::time_point{};
   if(demandSkinEnabled()){
     if(!sweep.tri.beginDemand(sweep.p.data,sweep.prev.data,t.faces.data,t.edges.data,true,U(t.faces.n/3),sweep.triBounds.data)||
        !sweep.edge.beginDemand(sweep.p.data,sweep.prev.data,t.faces.data,t.edges.data,false,U(t.edges.n),sweep.edgeBounds.data))return false;
   }else
#endif
   if(!sweep.tri.build(sweep.p.data,sweep.prev.data,t.faces.data,t.edges.data,true,U(t.faces.n/3))||
      !sweep.edge.build(sweep.p.data,sweep.prev.data,t.faces.data,t.edges.data,false,U(t.edges.n)))return false;
#ifdef ROOM_PORTABLE_SKIN_LOD
   if(hostProfile){
     skinLod.prepareNs+=std::chrono::duration_cast<std::chrono::nanoseconds>(HostScope::Clock::now()-timer).count();
     const size_t inputs=t.faces.n/3+t.edges.n;
     skinLod.inputs+=inputs;
     skinLod.leaves+=demandSkinEnabled()?sweep.tri.publishedLeaves+sweep.edge.publishedLeaves:inputs;
     if(!demandSkinEnabled())skinLod.partitions+=inputs-2;
   }
#endif
   ++sweep.generation;sweep.from=from;sweep.to=to;sweep.valid=true;
   return true;
 }
Buffer<KinematicStats> skinStats;
 Buffer<SkinPair> skinPairs;Buffer<SkinPlan> skinPlan;Buffer<ContactStats> skinRows;
 Buffer<U> skinCounts,skinOffsets,skinLast,skinLevelOffsets,skinLevelOrder,skinLevelCursor;
 U skinCapacity=0,skinQueries=0;
#ifdef __CUDACC__
 int skinCooperativeBlocks=0;
#endif
 void prepareSkinWorkspace(U bodyN){
   size_t q=size_t(init.n)+contactEdges.n+bodyN;
   if(skinCapacity==capacity&&skinQueries==q)return;
   auto release=[&](){skinPairs.release();skinPlan.release();skinRows.release();skinCounts.release();skinOffsets.release();skinLast.release();skinLevelOffsets.release();skinLevelOrder.release();skinLevelCursor.release();skinCapacity=skinQueries=0;};
   release();if(q>UINT32_MAX||!capacity)return;
   size_t bytes=size_t(capacity)*(sizeof(SkinPair)+sizeof(ContactStats))+(q*2+1+init.n+size_t(capacity)*3+3)*sizeof(U)+sizeof(SkinPlan);
   if(bytes>budget-usedBytes)return;
   try{skinPairs.allocate(capacity);skinRows.allocate(capacity);skinPlan.allocate(1);skinCounts.allocate(q);skinOffsets.allocate(q+1);skinLast.allocate(init.n);skinLevelOffsets.allocate(size_t(capacity)+2);skinLevelOrder.allocate(capacity);skinLevelCursor.allocate(size_t(capacity)+1);skinCapacity=capacity;skinQueries=U(q);
#ifdef __CUDACC__
     skinCooperativeBlocks=skinProjectionBlocks(capacity);
#endif
   }
   catch(const std::exception&){release();}
 }
 SkinWorkspace skinWorkspace(){return {skinQueries,skinCapacity,skinCounts.data,skinOffsets.data,skinPairs.data,skinRows.data,skinLast.data,skinLevelOffsets.data,skinLevelOrder.data,skinLevelCursor.data,skinPlan.data};}
 bool skinProtocol=false,skinSigned=false,skinPositive=false,skinEvery=false;
 void prepareSkin(){
#ifdef ROOM_PORTABLE_SKIN_LOD
   neighborhood.valid=false;neighborhood.exhausted=false;
#endif
   auto z=readArray<U>(10);
   U n=z[0],nf=z[1],ne=z[2],nt=z[3],nb=z[4],mode=z[8],identity=z[9];
   require(n&&nf&&ne&&nt&&nb&&z[5]<=1&&z[6]<=1&&z[7]<=1&&mode<=3&&identity&&
     size_t(n)<=budget/sizeof(Vec)&&nf<=UINT32_MAX/3&&size_t(nf)<=budget/(3*sizeof(U))&&
     size_t(ne)<=budget/sizeof(EdgeIds)&&size_t(nt)<=budget/sizeof(ContactNode)&&size_t(nb)<=budget/sizeof(ContactNode),"Invalid skin topology");
   skinSigned=z[5];skinPositive=z[6];skinEvery=z[7];
   auto put=[](auto& b,const auto& v){if(b.n!=v.size())b.allocate(v.size());b.upload(v.data());};
   if(mode==2)require(skinGeometry&&skinGeometry->identity==identity&&skinGeometry->matches(n,nf,ne,nt,nb),"Skin resident geometry changed");
   else if(mode==3){
     auto it=sharedSkinGeometry.find(identity);
     require(it!=sharedSkinGeometry.end(),"Unknown shared skin sweep");
     auto shared=it->second.lock();require(shared&&shared->matches(n,nf,ne,nt,nb),"Shared skin sweep expired");
     skinGeometry=std::move(shared);
   }else{
     // Every posed sweep is immutable, even while more than one physical
     // component uses it. A numerical update shares only exact topology,
     // never overwrites another context's body endpoints or bounds.
     std::shared_ptr<SkinGeometry> next;
     if(mode==1){
       require(skinGeometry&&skinGeometry->matches(n,nf,ne,nt,nb),"Skin numeric topology changed");
       if(skinGeometry.use_count()==1){
         // The registry holds only weak references. Retire the old
         // identity before recycling an exclusively owned allocation.
         require(identity!=skinGeometry->identity,"Duplicate immutable skin identity");
         sharedSkinGeometry.erase(skinGeometry->identity);
         next=std::move(skinGeometry);next->boundsReady=false;next->sweep.valid=false;
       }else{
         next=std::make_shared<SkinGeometry>();next->topology=skinGeometry->topology;
       }
     }else{
       next=std::make_shared<SkinGeometry>();next->topology=std::make_shared<SkinTopology>();
     }
     next->identity=identity;
     auto& topology=*next->topology;
     auto xs=readArray<Vec>(n),old=readArray<Vec>(n);
     for(const auto& rows:{&xs,&old})for(Vec v:*rows)require(isFinite(v.x)&&isFinite(v.y)&&isFinite(v.z),"Nonfinite skin");
     put(next->p,xs);put(next->prev,old);
     if(mode==0){
   auto authored=readArray<U>(size_t(nf)*3);auto edges=readArray<EdgeIds>(ne);
   auto triangles=readArray<ContactNode>(nt),edgeNodes=readArray<ContactNode>(nb);
   for(U id:authored)require(id<n,"Invalid skin face");
   for(auto e:edges)require(e.a<n&&e.b<n,"Invalid skin edge");
   auto validate=[&](const auto& nodes,U size,U count){
     require(nodes.front().next==nodes.size()&&nodes.front().depth==0,"Invalid skin tree root");
     std::vector<bool> leaves(count,false);
     for(U i=0;i<nodes.size();i++){
       auto a=nodes[i];require(a.next>i&&a.next<=nodes.size()&&a.order<count,"Invalid skin tree node");topology.depth=std::max(topology.depth,a.depth);
       if(a.leaf){require(a.next==i+1&&a.size==size&&!leaves[a.order],"Invalid skin tree leaf");leaves[a.order]=true;
         for(U j=0;j<size;j++)require(a.ids[j]<n,"Invalid skin tree address");
       }else require(i+1<nodes.size()&&nodes[i+1].next<a.next&&nodes[nodes[i+1].next].next==a.next&&nodes[i+1].depth==a.depth+1&&nodes[nodes[i+1].next].depth==a.depth+1&&nodes[nodes[i+1].next].order==a.order,"Invalid skin tree children");
     }
     require(std::all_of(leaves.begin(),leaves.end(),[](bool x){return x;}),"Incomplete skin tree");
   };
   validate(triangles,3,nf);validate(edgeNodes,2,ne);
   std::vector<U> off(size_t(n)+1),inc(authored.size());
   for(U id:authored)off[id+1]++;
   for(U i=0;i<n;i++)off[i+1]+=off[i];
   auto cursor=off;
   for(U f=0;f<nf;f++)for(U j=0;j<3;j++){U id=authored[3*f+j];inc[cursor[id]++]=f;}
       put(topology.faces,authored);put(topology.edges,edges);put(topology.triTree,triangles);put(topology.edgeTree,edgeNodes);
       put(topology.offsets,off);put(topology.incident,inc);
     }
     next->points.allocate(n);next->triBounds.allocate(nt);next->edgeBounds.allocate(nb);
     for(auto it=sharedSkinGeometry.begin();it!=sharedSkinGeometry.end();){if(it->second.expired())it=sharedSkinGeometry.erase(it);else ++it;}
     require(!sharedSkinGeometry.count(identity),"Duplicate immutable skin identity");
     sharedSkinGeometry[identity]=next;skinGeometry=std::move(next);
   }
   if(skinRanks.n!=init.n)skinRanks.allocate(init.n);if(!skinStats.n)skinStats.allocate(1);
#if defined(__CUDACC__) || defined(BIOME_METAL)
   prepareSkinWorkspace(n);
#endif
#ifdef __CUDACC__
   check(cudaMemsetAsync(skinRanks.data,255,skinRanks.n*sizeof(U),stream));check(cudaMemsetAsync(skinStats.data,0,sizeof(KinematicStats),stream));
#else
   std::fill_n(skinRanks.data,skinRanks.n,UINT32_MAX);*skinStats.data=KinematicStats{};
#endif
 }
 void solveSkin(double dt){CPU_PHASE(SolveSkin);
   if(deferredFlags){refitContact(dt);if(deferredFlags)return;}
   ContactScene a{p.data,prev.data,inv.data,init.n,U(contactEdges.n),U(triTree.n),U(edgeTree.n),contactEdges.data,edgeOrder.data,triTree.data,edgeTree.data,pointBox.data,triBox.data,edgeBox.data,radius,muS,muK,dt,contactStats.data,materialReference.data,materialUV.data,neighborOffsets.data,neighbors.data,materialCharts,initialForm};
   auto& g=*skinGeometry;auto& t=*g.topology;auto& sweep=g.sweep;
   ContactScene b{outerSkinActive?sweep.p.data:g.p.data,outerSkinActive?sweep.prev.data:g.prev.data,nullptr,U(g.p.n),U(t.edges.n),U(t.triTree.n),U(t.edgeTree.n),t.edges.data,nullptr,
     outerSkinActive?sweep.tri.nodes.data:t.triTree.data,outerSkinActive?sweep.edge.nodes.data:t.edgeTree.data,
     outerSkinActive?sweep.points.data:g.points.data,outerSkinActive?sweep.triBounds.data:g.triBounds.data,outerSkinActive?sweep.edgeBounds.data:g.edgeBounds.data,0,muS,muK,dt,nullptr};
   bool& boundsReady=outerSkinActive?sweep.boundsReady:g.boundsReady;
   SkinContactScene s{a,b,t.offsets.data,t.incident.data,t.faces.data,U(t.faces.n/3),skinSigned,skinPositive,skinRanks.data,skinStats.data};
#ifdef __CUDACC__
   auto refit=[&](ContactScene c,U maxDepth,bool needEdges){
     {kContactPoints<<<(c.n+127)/128,128,0,stream>>>(c);traceLaunch("kContactPoints");}
     for(int d=int(maxDepth);d>=0;d--){{kContactBounds<<<(c.triNodes+127)/128,128,0,stream>>>(c,U(d),false);traceLaunch("kContactBounds");}if(needEdges){kContactBounds<<<(c.edgeNodes+127)/128,128,0,stream>>>(c,U(d),true);traceLaunch("kContactBounds");}}
   };
   // Cloth edges are query boxes made directly from their point bounds.
   {GPU_PROFILE(SkinBVH);refit(a,depth,false);if(!boundsReady)refit(b,outerSkinActive?std::max(sweep.tri.depth,sweep.edge.depth):t.depth,true);boundsReady=true;}
   GPU_PROFILE(SkinPairs);
   if(skinCapacity)runSkinParallel(s,skinWorkspace(),skinCooperativeBlocks);
   else {kSkin<<<1,1,0,stream>>>(s);traceLaunch("kSkin");}
#elif defined(BIOME_METAL)
   metalRuntime().refit(a,depth);if(!boundsReady)metalRuntime().refit(b,t.depth);boundsReady=true;if(skinCapacity)metalRuntime().skinLayers(s,skinWorkspace());else metalRuntime().skin(s);
#else
   auto refit=[](ContactScene c,bool edges){
     for(U i=0;i<c.n;i++)pointBounds(c,i);
     for(int i=int(c.triNodes)-1;i>=0;i--)treeBounds(c,c.triTree,c.triangles,U(i),c.triTree[i].depth);
     if(edges)for(int i=int(c.edgeNodes)-1;i>=0;i--)treeBounds(c,c.edgeTree,c.edgeBounds,U(i),c.edgeTree[i].depth);
   };
   auto timer=hostProfile?HostScope::Clock::now():HostScope::Clock::time_point{};
   const auto leaves=sweep.tri.publishedLeaves+sweep.edge.publishedLeaves;
   const auto partitions=sweep.tri.partitions+sweep.edge.partitions;
   refit(a,false);
   if(outerSkinActive&&demandSkinEnabled()){
     s.demand=&sweep;
     if(!boundsReady)for(U i=0;i<b.n;i++)pointBounds(b,i);
   }else if(!boundsReady)refit(b,true);
   boundsReady=true;
   if(hostProfile)skinCounters.refitNs+=skinNs(timer);
   if(!coherentSkinEnabled()||!neighborhood.run(s,outerSkinActive,sweep.generation)){
     if(hostProfile){++skinCounters.fallbacks;s.counts=&skinCounters;}
     orderedSkin(s);
   }
   if(hostProfile){
     skinLod.sweeps++;
     skinLod.solveNs+=std::chrono::duration_cast<std::chrono::nanoseconds>(HostScope::Clock::now()-timer).count();
     skinLod.leaves+=sweep.tri.publishedLeaves+sweep.edge.publishedLeaves-leaves;
     skinLod.partitions+=sweep.tri.partitions+sweep.edge.partitions-partitions;
   }
#endif
 }
 U capacity=0;
 void prepareLinks(Header h){
   require((h.op==284||h.op==264||h.op==261||(h.op==260)==(h.incidents>0))&&h.incidents<=budget/sizeof(MaterialSample)&&
           h.incidents<=UINT32_MAX/3&&h.n<=budget/sizeof(Attachment),"Invalid sample table");
   auto rows=readArray<Attachment>(h.n);
   auto samples=readArray<MaterialSample>(h.incidents);
   std::vector<U> nodes;
   U cursor=0;
   for(auto& a:rows){
     require(a.first&&a.first<=5&&a.second<=5&&a.stiffness>0&&isFinite(a.stiffness)&&a.slack>=0&&isFinite(a.slack)&&a.capacity>=0&&a.lambda==0,"Invalid attachment");
     require(isFinite(a.goal.x)&&isFinite(a.goal.y)&&isFinite(a.goal.z),"Invalid target");
     for(U side=0;side<2;side++){
       U n=side?a.second:a.first,off=4*side;
       U* span=a.index+off;
       if(n!=5){
         for(U j=0;j<4;j++)require(span[j]<init.n&&isFinite(a.weight[off+j])&&a.weight[off+j]>=0&&(j<n||a.weight[off+j]==0),"Invalid attachment node");
         continue;
       }
       require(span[0]==cursor&&span[1]>cursor&&span[1]<=h.incidents,"Invalid sample range");
       span[2]=U(nodes.size());
       std::unordered_map<U,U> seen;
       double mix=0;
       for(;cursor<span[1];cursor++){
         auto& r=samples[cursor];
         require(isFinite(r.mix)&&r.mix>=0,"Invalid sample mix");
         mix+=r.mix;
         for(U j=0;j<3;j++){
           U v=r.vertex[j];
           require(v<init.n&&v!=r.vertex[(j+1)%3]&&isFinite(r.weight[j])&&isFinite(r.detail[j]),"Invalid sample face");
           auto slot=seen.emplace(v,U(nodes.size()));
           if(slot.second)nodes.push_back(v);
           r.slot[j]=slot.first->second;
         }
       }
       require(fabs(mix-1)<=1e-7,"Invalid material interpolation");
       span[3]=U(nodes.size());
     }
   }
   require(cursor==h.incidents,"Unused attachment data");
   if(sampleRows.n!=samples.size())sampleRows.allocate(samples.size());
   if(sampleNodes.n!=nodes.size()){sampleNodes.allocate(nodes.size());sampleGrad.allocate(nodes.size());}
   sampleRows.upload(samples.data());sampleNodes.upload(nodes.data());
   if(links.n!=h.n)links.allocate(h.n);
   // Preserve just the immutable eligibility flag for the immediately
   // following driven-index validation. Do not download the same table.
   drivenEligible.resize(rows.size());
   for(size_t i=0;i<rows.size();i++)drivenEligible[i]=!rows[i].second;
   links.upload(rows.data());
#ifdef __CUDACC__
   if(links.n>1){kLinkPlan<<<(links.n+31)/32,32,0,stream>>>(links.data,U(links.n),sampleTable());traceLaunch("kLinkPlan");}
#endif
   if(initialLinks.n!=links.n)initialLinks.allocate(links.n);initialLinks.copy(links);
 }
 void prepareRigid(Header h){
   auto z=readArray<U>(5);
   require(z[0]>=z[1]&&z[1]==h.materials&&size_t(z[0])<=budget/sizeof(RigidNode)&&
     size_t(z[2])<=budget/sizeof(RigidPlane)&&size_t(z[3])<=budget/sizeof(SurfaceCell),"Invalid rigid scene");
   auto roots=readArray<U>(z[1]);auto nodes=readArray<RigidNode>(z[0]);auto planes=readArray<RigidPlane>(z[2]);auto cells=readArray<SurfaceCell>(z[3]);
   auto finite=[](Vec p){return isFinite(p.x)&&isFinite(p.y)&&isFinite(p.z);};
   for(U i=0;i<z[0];i++){
     const auto& r=nodes[i];require(r.type<=4&&r.next>i&&r.next<=z[0]&&finite(r.bounds.lo)&&finite(r.bounds.hi)&&
       r.bounds.lo.x<=r.bounds.hi.x&&r.bounds.lo.y<=r.bounds.hi.y&&r.bounds.lo.z<=r.bounds.hi.z,"Invalid rigid node");
     if(r.type==0){
       const auto& b=r.box;require(r.next==i+1&&finite(b.center)&&finite(b.half)&&finite(b.lo)&&finite(b.hi)&&b.half.x>0&&b.half.y>0&&b.half.z>0&&
         fabs(b.cosine*b.cosine+b.sine*b.sine-1)<1e-12,"Invalid rigid box");
     }else if(r.type==1)require(r.next==i+1&&r.count>=5&&r.start<=z[2]&&r.count<=z[2]-r.start,"Invalid disk plane span");
     else if(r.type==2){
       require(r.next==i+1&&r.start<=z[3]&&r.count<=z[3]-r.start,"Invalid surface cell span");
       for(U j=1;j<r.count;j++)require(cells[r.start+j-1].key<cells[r.start+j].key,"Unordered surface cells");
     }else if(r.type==4){require(r.next==i+1&&r.start<z[4],"Invalid occupancy root");
     }else{
       require(r.count&&r.start==i+1,"Invalid compound child span");
       U end=r.start;for(U j=0;j<r.count;j++){require(end<r.next,"Truncated compound");end=nodes[end].next;}
       require(end==r.next,"Incomplete compound");
       for(U j=0;j<16;j++)require(isFinite(r.matrix[j])&&isFinite(r.inverse[j]),"Invalid compound transform");
     }
   }
   U end=0;for(U i:roots){require(i==end&&i<z[0],"Unordered physical rigid roots");end=nodes[i].next;}require(end==z[0],"Unused rigid node");
   for(auto p:planes)require(finite(p.n)&&isFinite(p.k),"Nonfinite disk plane");
   for(auto c:cells)require(isFinite(c.key)&&finite(c.p),"Nonfinite surface cell");
   auto put=[](auto& b,const auto& v){if(b.n!=v.size())b.allocate(v.size());b.upload(v.data());};
   put(rigidNodes,nodes);put(rigidRoots,roots);put(rigidPlanes,planes);put(rigidCells,cells);
#ifdef BIOME_METAL
   std::vector<U> ends;metalRigidDepth=0;
   for(U i=0;i<nodes.size();i++){
     while(!ends.empty()&&ends.back()<=i)ends.pop_back();
     if(nodes[i].type==3){ends.push_back(nodes[i].next);metalRigidDepth=std::max(metalRigidDepth,U(ends.size()));}
   }
   metalRigidReady=size_t(metalRigidDepth)<=budget/sizeof(MetalRigidFrame)/init.n;
   if(metalRigidReady){
     size_t frames=size_t(init.n)*metalRigidDepth;
     if(metalRigidFrames.n!=frames)metalRigidFrames.allocate(frames);
   }
#endif
   occupancyCount=z[4];require(occupancyCount<=roots.size(),"Invalid occupancy count");
   std::vector<U> gridRoots(occupancyCount,UINT32_MAX);
   for(U j=0;j<roots.size();j++){const auto& r=nodes[roots[j]];if(r.type==4){require(gridRoots[r.start]==UINT32_MAX,"Duplicate occupancy root");gridRoots[r.start]=j;}}
   for(U j:gridRoots)require(j!=UINT32_MAX,"Missing occupancy root");
   // Type 4 must be a top-level sampled skin. An arbitrary compound
   // cannot implicitly transform this rig-coordinate lattice.
   for(U i=0;i<nodes.size();i++)if(nodes[i].type==4)require(roots[gridRoots[nodes[i].start]]==i,"Nested occupancy root");
   occupancyStorage.resize(occupancyCount);std::vector<OccupancyGrid> grids;
   for(U i=0;i<occupancyCount;i++){
     auto a=readArray<U>(6);auto v=readArray<double>(5);
     U identity=a[0],mode=a[1],nx=a[2],ny=a[3],nz=a[4],arms=a[5];
     require(identity&&mode<=1&&nx>1&&ny>1&&nz>1&&size_t(nx)<=budget/ny/nz&&arms<=budget/sizeof(OccupancyArm),"Invalid occupancy dimensions");
     for(double q:v)require(isFinite(q),"Nonfinite occupancy transform");
     require(v[0]>0&&v[1]>0,"Invalid occupancy transform");
     if(!mode){
       auto row=std::make_unique<OccupancyStorage>();row->identity=identity;
       auto field=readArray<unsigned char>(size_t(nx)*ny*nz);auto motion=readArray<OccupancyArm>(arms);
       for(const auto& m:motion)require(finite(m.displacement)&&finite(m.centre)&&isFinite(m.r2)&&m.r2>=0&&finite(m.bounds.lo)&&finite(m.bounds.hi),"Invalid occupancy motion");
       put(row->field,field);put(row->arms,motion);
       row->grid={row->field.data,row->arms.data,nx,ny,nz,arms,v[0],v[1],v[2],v[3],v[4]};occupancyStorage[i]=std::move(row);
     }else{
       const auto& row=occupancyStorage[i];require(row&&row->identity==identity,"Unknown occupancy generation");
       const auto& g=row->grid;require(g.nx==nx&&g.ny==ny&&g.nz==nz&&g.armCount==arms&&g.unit==v[0]&&g.scale==v[1]&&g.ox==v[2]&&g.oy==v[3]&&g.oz==v[4],"Changed immutable occupancy geometry");
     }
     grids.push_back(occupancyStorage[i]->grid);
   }
   put(occupancyGrids,grids);put(occupancyRoots,gridRoots);
   if(occupancyCount){
     require(size_t(occupancyCount)<=budget/sizeof(OccupancyTrial)/init.n&&size_t(occupancyCount)<=UINT32_MAX/init.n,"Occupancy contact admission exceeded");
     size_t rows=size_t(occupancyCount)*init.n;
     if(occupancyTrial.n!=rows){occupancyTrial.allocate(rows);occupancyAccepted.allocate(rows);occupancyRanks.allocate(rows);occupancyTouched.allocate(rows);}
     if(!occupancySequence.n)occupancySequence.allocate(1);
   }

   require(h.materials<=budget/sizeof(double)/init.n,"Rigid reaction admission exceeded");
   if(reactions.n!=size_t(h.materials)*init.n)reactions.allocate(size_t(h.materials)*init.n);
 }
 void prepareConstraints(Header h){HostScope cost(HostPhase::Prepare);GPU_PROFILE(Prepare);
   require(contactReady&&ready&&!pending&&h.f<=3&&h.h<=1,"Invalid support protocol");
   prepareLinks(h);
   trackEnvelope=bool(h.f&2);if(trackEnvelope&&!sweptEnvelope.n)sweptEnvelope.allocate(1);
   rigidProtocol=h.op==284;occupancyCount=0;
   bool extraCapsules=false,extraSkin=false;
   if(rigidProtocol){auto flags=readArray<U>(2);require(flags[0]<=1&&flags[1]<=1,"Invalid rigid protocol flags");extraCapsules=flags[0];extraSkin=flags[1];prepareRigid(h);}
   else {
   require(h.op==260||h.op==261||h.op==264||(h.op==259)==(h.materials>0),"Inconsistent box protocol");
   if(boxes.n!=h.materials)boxes.allocate(h.materials);
   require(h.materials<=budget/sizeof(double)/init.n,"Rigid reaction admission exceeded");
   if(reactions.n!=size_t(h.materials)*init.n)reactions.allocate(size_t(h.materials)*init.n);
   if(h.materials){
     auto bodies=readArray<RigidBox>(h.materials);
     for(auto& b:bodies){
       for(Vec a:{b.center,b.half,b.lo,b.hi})require(isFinite(a.x)&&isFinite(a.y)&&isFinite(a.z),"Invalid box coordinates");
       require(b.half.x>0&&b.half.y>0&&b.half.z>0&&b.lo.x<=b.hi.x&&b.lo.y<=b.hi.y&&b.lo.z<=b.hi.z&&
         fabs(b.cosine*b.cosine+b.sine*b.sine-1)<1e-12,"Invalid box basis");
     }
     boxes.upload(bodies.data());
   }
   }
   capsuleProtocol=h.op==261||h.op==264||extraCapsules;if(capsuleProtocol)prepareCapsules();
   skinProtocol=h.op==264||extraSkin;if(skinProtocol)prepareSkin();
   if(!support.n)support.allocate(init.n);
#ifdef __CUDACC__
   check(cudaMemsetAsync(support.data,0,sizeof(Support)*init.n,stream));
#else
   std::fill_n(support.data,init.n,Support{});
#endif
 }
 void resetIntervalConstraints(){
   links.copy(initialLinks);
#ifdef __CUDACC__
   check(cudaMemsetAsync(support.data,0,sizeof(Support)*init.n,stream));
   if(capsuleProtocol){if(capsuleRanks.n)check(cudaMemsetAsync(capsuleRanks.data,255,capsuleRanks.n*sizeof(U),stream));check(cudaMemsetAsync(capsuleStats.data,0,sizeof(KinematicStats),stream));}
   if(skinProtocol){check(cudaMemsetAsync(skinRanks.data,255,skinRanks.n*sizeof(U),stream));check(cudaMemsetAsync(skinStats.data,0,sizeof(KinematicStats),stream));}
#else
   std::fill_n(support.data,init.n,Support{});
   if(capsuleProtocol){std::fill_n(capsuleRanks.data,capsuleRanks.n,UINT32_MAX);*capsuleStats.data=KinematicStats{};}
   if(skinProtocol){std::fill_n(skinRanks.data,skinRanks.n,UINT32_MAX);*skinStats.data=KinematicStats{};}
#endif
 }
 void prepareDriven(){
   U count=readArray<U>(1)[0];require(count<=links.n,"Invalid driven attachments");
   auto rows=readArray<DrivenInput>(count);
   require(drivenEligible.size()==links.n,"Missing driven eligibility");
   std::vector<bool> seen(links.n);
   for(auto r:rows){require(r.index<links.n&&!seen[r.index]&&drivenEligible[r.index],"Invalid driven index");seen[r.index]=true;
     for(Vec v:{r.origin,r.goal})require(isFinite(v.x)&&isFinite(v.y)&&isFinite(v.z),"Invalid driven target");
   }
   if(drivenInputs.n!=count)drivenInputs.allocate(count);drivenInputs.upload(rows.data());
 }
 const DrivenWork* queueDriven(double from,double to,Vec* points=nullptr){
   if(!drivenInputs.n)return nullptr;
   Scene s{};s.p=points?points:acceptedP.data;s.inv=inv.data;
   if(!drivenResult.n)drivenResult.allocate(1);
#ifdef __CUDACC__
   {kDriven<<<1,128,0,stream>>>(s,links.data,drivenInputs.data,U(drivenInputs.n),sampleTable(),from,to,drivenResult.data);traceLaunch("kDriven");}
#elif defined(BIOME_METAL)
   metalRuntime().driven(s,links.data,drivenInputs.data,U(drivenInputs.n),sampleTable(),from,to,drivenResult.data);
#else
   *drivenResult.data=updateDriven(s,links.data,drivenInputs.data,U(drivenInputs.n),sampleTable(),from,to);
#endif
   return drivenResult.data;
 }
 const double* queueLinkPotential(double dt,Vec* points=nullptr){
   if(!links.n)return nullptr;
   Scene s{};s.p=points?points:p.data;s.inv=inv.data;s.dt=dt;
   if(!linkPotentialValue.n)linkPotentialValue.allocate(1);
#ifdef __CUDACC__
   {kLinkPotential<<<1,128,0,stream>>>(s,links.data,U(links.n),sampleTable(),linkPotentialValue.data);traceLaunch("kLinkPotential");}
#elif defined(BIOME_METAL)
   metalRuntime().potential(s,links.data,U(links.n),sampleTable(),linkPotentialValue.data);
#else
   *linkPotentialValue.data=linkPotential(s,links.data,U(links.n),sampleTable());
#endif
   return linkPotentialValue.data;
 }
 void emitConstraints(){GPU_PROFILE(AcceptedReadback);
   auto& a=staging.links;a.resize(links.n);links.download(a.data());
   auto& b=staging.support;b.resize(init.n);support.download(b.data());
   auto& out=staging.forces;out.clear();
   out.reserve(links.n+init.n+reactions.n+2);
   out.push_back(double(usedBytes));
   for(auto& link:a)out.push_back(link.lambda);
   for(auto& node:b)out.push_back(node.force);
   auto k=out.size();out.resize(k+reactions.n);reactions.download(out.data()+k);
   if(occupancyCount){
     auto& ranks=staging.ranks;ranks.resize(occupancyRanks.n);occupancyRanks.download(ranks.data());for(U r:ranks)out.push_back(r==UINT32_MAX?-1:double(r));
   }
   if(capsuleProtocol){
     KinematicStats k{};capsuleStats.download(&k);out.push_back(k.force);out.push_back(k.work);out.push_back(k.signedWork);
     auto& ranks=staging.ranks;ranks.resize(capsuleRanks.n);capsuleRanks.download(ranks.data());
     for(U r:ranks)out.push_back(r==UINT32_MAX?-1:double(r));
   }
   if(skinProtocol){
     KinematicStats k{};skinStats.download(&k);out.push_back(k.force);out.push_back(k.work);out.push_back(k.signedWork);
     auto& ranks=staging.ranks;ranks.resize(skinRanks.n);skinRanks.download(ranks.data());
     for(U r:ranks)out.push_back(r==UINT32_MAX?-1:double(r));
   }
   if(fine.active)out.push_back(double(fine.receipt()));
   if(trackEnvelope){
     Bounds b{};sweptEnvelope.download(&b);out.insert(out.end(),{b.lo.x,b.lo.y,b.lo.z,b.hi.x,b.hi.y,b.hi.z});
   }
   emit(out.data(),out.size());flushOutput();
 }
#ifdef __CUDACC__
 int cooperativeBlocks=0,descentBlocks=0,legacyBlocks=0;
#endif
 void setupContact(Header h){HostScope cost(HostPhase::Setup);
   require(ready&&!pending&&!contactReady&&h.n&&h.f&&h.h&&h.dt>0&&isFinite(h.dt)&&h.gravity>=0&&h.drag>=0&&isFinite(h.gravity)&&isFinite(h.drag),"Invalid contact topology");
   auto edges=readArray<EdgeIds>(h.n);auto order=readArray<U>(h.n);auto tri=readArray<ContactNode>(h.f);auto tree=readArray<ContactNode>(h.h);
   std::vector<bool> seen(h.n,false);for(U i=0;i<h.n;i++){require(edges[i].a<init.n&&edges[i].b<init.n&&order[i]<h.n&&!seen[order[i]],"Invalid edge order");seen[order[i]]=true;}
   auto validate=[&](const auto& nodes,U size,U count){
     require(nodes.front().next==nodes.size()&&nodes.front().depth==0,"Invalid tree root");
     std::vector<bool> leaves(count,false);
     for(U i=0;i<nodes.size();i++){
       auto a=nodes[i];require(a.next>i&&a.next<=nodes.size()&&a.order<count,"Invalid BVH node");depth=std::max(depth,a.depth);
       if(a.leaf){require(a.next==i+1&&a.size==size&&!leaves[a.order],"Invalid tree leaf");leaves[a.order]=true;for(U j=0;j<size;j++)require(a.ids[j]<init.n,"Invalid contact node address");}
       else{require(i+1<nodes.size()&&nodes[i+1].next<a.next&&nodes[nodes[i+1].next].next==a.next&&nodes[i+1].depth==a.depth+1&&nodes[nodes[i+1].next].depth==a.depth+1&&nodes[nodes[i+1].next].order==a.order,"Invalid tree Children");}
     }
     require(std::all_of(leaves.begin(),leaves.end(),[](bool x){return x;}),"Incomplete contact tree");
   };
   validate(tri,3,init.f);validate(tree,2,h.n);
   auto put=[](auto&b,const auto&v){b.allocate(v.size());b.upload(v.data());};
   put(contactEdges,edges);put(edgeOrder,order);put(triTree,tri);put(edgeTree,tree);
   deferredFlags=h.incidents&48u;require((h.incidents&~(h.op==281?63u:48u))==0,"Invalid rest/deferred contact flags");
   if(deferredFlags){
     auto leaves=[&](const std::vector<ContactNode>& nodes,U n,Buffer<U>& dst){
       std::vector<U> ids(n,UINT32_MAX);for(U i=0;i<nodes.size();i++)if(nodes[i].leaf)ids[nodes[i].order]=i;
       for(U i:ids)require(i!=UINT32_MAX,"Missing deferred original primitive");
       put(dst,ids);
     };
     if(deferredFlags&16u){deferredTri=tri;leaves(tri,init.f,deferredTriLeaves);}
     if(deferredFlags&32u){for(U i=0;i<order.size();i++)require(order[i]==i,"Deferred edge input is not original order");deferredEdge=tree;leaves(tree,h.n,deferredEdgeLeaves);}
     size_t count=deferredTriLeaves.n+deferredEdgeLeaves.n;require(count<=UINT32_MAX,"Deferred contact metadata representation overflow");
     deferredMetadata.allocate(count);
   }
   if(h.op==281){
     U flags=h.incidents&15u;
     materialCharts=bool(flags&1);initialForm=bool(flags&8);
     if(flags&2){auto ref=readArray<Vec>(init.n);for(Vec p:ref)require(isFinite(p.x)&&isFinite(p.y)&&isFinite(p.z),"Nonfinite authored contact reference");put(materialReference,ref);}
     if(flags&4){auto uv=readArray<double>(size_t(init.n)*2);for(double v:uv)require(isFinite(v),"Nonfinite material contact chart");put(materialUV,uv);}
     std::vector<U> off(size_t(init.n)+1),adj(size_t(edges.size())*2);
     for(auto e:edges){off[e.a+1]++;off[e.b+1]++;}for(U i=0;i<init.n;i++)off[i+1]+=off[i];
     auto cur=off;for(auto e:edges){adj[cur[e.a]++]=e.b;adj[cur[e.b]++]=e.a;}
     put(neighborOffsets,off);put(neighbors,adj);
   }
   pointBox.allocate(init.n);triBox.allocate(h.f);edgeBox.allocate(h.h);contactStats.allocate(1);
   radius=h.dt;muS=h.gravity;muK=h.drag;checkEvery=h.passes!=0;contactReady=true;
   capacity=h.materials;
   if(capacity){
     const size_t queries=size_t(init.n)+h.n;
     require(queries<=UINT32_MAX&&capacity<UINT32_MAX-2,"Contact workspace representation overflow");
#ifdef ROOM_PORTABLE_SKIN_LOD
     self.configure(init.n,U(queries),capacity);
#else
     queryCounts.allocate(queries);queryOffsets.allocate(queries+1);lastLevel.allocate(init.n);
     levelOffsets.allocate(size_t(capacity)+2);levelOrder.allocate(capacity);levelCursor.allocate(size_t(capacity)+1);
     contactPairs.allocate(capacity);contactRows.allocate(capacity);contactPlan.allocate(1);
#endif
#ifdef __CUDACC__
     int device=0,support=0,sm=0,blocks=0;check(cudaGetDevice(&device));check(cudaDeviceGetAttribute(&support,cudaDevAttrCooperativeLaunch,device));
     if(support){check(cudaDeviceGetAttribute(&sm,cudaDevAttrMultiProcessorCount,device));check(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&blocks,kApplyLayers,128,0));cooperativeBlocks=sm*blocks;}
#endif
   }
 }
 void resetContact(){if(contactReady)contactStats.zeroScalar();}
 ContactScene contactScene(double dt){
   return {p.data,prev.data,inv.data,init.n,U(contactEdges.n),U(triTree.n),U(edgeTree.n),contactEdges.data,edgeOrder.data,triTree.data,edgeTree.data,pointBox.data,triBox.data,edgeBox.data,radius,muS,muK,dt,contactStats.data,materialReference.data,materialUV.data,neighborOffsets.data,neighbors.data,materialCharts,initialForm};
 }
 bool initializeDeferredOrder(){
   if(!deferredFlags)return true;if(deferredSuppressed)return false;
   // An invalid numerical candidate cannot create persistent contact
   // metadata. This scalar boundary occurs only before a missing order.
   Control state{};ctl.download(&state);if(state.failure)return false;
   DeferredOrderScene s{triBox.data,edgeBox.data,deferredTriLeaves.data,deferredEdgeLeaves.data,deferredMetadata.data,U(deferredTriLeaves.n),U(deferredEdgeLeaves.n)};
#ifdef __CUDACC__
   {kDeferredBounds<<<(s.nf+s.ne+127)/128,128,0,stream>>>(s);traceLaunch("kDeferredBounds");}
#elif defined(BIOME_METAL)
   metalRuntime().deferredOrder(s);
#else
   for(U i=0;i<s.nf+s.ne;i++)gatherDeferredBounds(s,i);
#endif
   std::vector<Bounds> bounds(deferredMetadata.n);deferredMetadata.download(bounds.data());
   constexpr U metadataMagic=0x314f5244u;U header[]{metadataMagic,deferredIndex,s.nf,s.ne};emit(header,4);emit(bounds.data(),bounds.size());flushOutput();
   require(readArray<U>(1)[0]==metadataMagic,"Deferred contact metadata cancelled");
   auto newOrder=[&](U n){
     auto row=readArray<U>(n);std::vector<bool> seen(n,false);
     for(U i:row){require(i<n&&!seen[i],"Invalid deferred contact permutation");seen[i]=true;}return row;
   };
   auto install=[&](std::vector<ContactNode>& nodes,const Buffer<U>& map,const std::vector<U>& perm,Buffer<ContactNode>& target){
     std::vector<U> leaves(map.n);for(U i=0;i<nodes.size();i++)if(nodes[i].leaf)leaves[nodes[i].order]=i;auto original=nodes;
     for(auto& node:nodes)if(node.leaf){const auto& row=original[leaves[perm[node.order]]];for(U j=0;j<node.size;j++)node.ids[j]=row.ids[j];}
     target.upload(nodes.data());
   };
   if(s.nf){auto perm=newOrder(s.nf);install(deferredTri,deferredTriLeaves,perm,triTree);}
   if(s.ne){auto perm=newOrder(s.ne);install(deferredEdge,deferredEdgeLeaves,perm,edgeTree);std::vector<U> ranks(s.ne);for(U i=0;i<s.ne;i++)ranks[perm[i]]=i;edgeOrder.upload(ranks.data());}
   deferredFlags=0;deferredTri.clear();deferredEdge.clear();deferredTriLeaves.release();deferredEdgeLeaves.release();deferredMetadata.release();
   return true;
 }
 void refitContact(double dt){CPU_PHASE(RefitContact);GPU_PROFILE(BVH);
   ContactScene c=contactScene(dt);
#ifdef __CUDACC__
   {kContactPoints<<<(c.n+127)/128,128,0,stream>>>(c);traceLaunch("kContactPoints");}
   for(int d=int(depth);d>=0;d--){{kContactBounds<<<(c.triNodes+127)/128,128,0,stream>>>(c,U(d),false);traceLaunch("kContactBounds");}{kContactBounds<<<(c.edgeNodes+127)/128,128,0,stream>>>(c,U(d),true);traceLaunch("kContactBounds");}}
#elif defined(BIOME_METAL)
   metalRuntime().refit(c,depth);
#else
   for(U i=0;i<c.n;i++)pointBounds(c,i);
   for(int i=int(c.triNodes)-1;i>=0;i--)treeBounds(c,c.triTree,c.triangles,U(i),c.triTree[i].depth);
   for(int i=int(c.edgeNodes)-1;i>=0;i--)treeBounds(c,c.edgeTree,c.edgeBounds,U(i),c.edgeTree[i].depth);
#endif
   if(deferredFlags&&initializeDeferredOrder())refitContact(dt);
 }
 void solveContact(double dt,bool refit=true){CPU_PHASE(SolveContact);
   if(!contactReady)return;
   if(refit)refitContact(dt);if(deferredFlags)return;
   GPU_PROFILE(SelfPairs);ContactScene c=contactScene(dt);
   ContactWorkspace w{U(queryCounts.n),capacity,queryCounts.data,queryOffsets.data,contactPairs.data,contactRows.data,lastLevel.data,levelOffsets.data,levelOrder.data,levelCursor.data,contactPlan.data};
#ifdef __CUDACC__
   if(capacity&&capacity<=UINT32_MAX/4){
     check(cudaMemsetAsync(w.plan,0,sizeof(ContactPlan),stream));
     runOrderedBatch(selfBatch(c,w),cooperativeBlocks,false);
   }else {kOrderedSelf<<<1,1,0,stream>>>(c);traceLaunch("kOrderedSelf");}
#elif defined(BIOME_METAL)
   metalRuntime().self(c,w);
#else
   self.project(c);
#endif
 }
 Reply directContact(Header h){HostScope cost(HostPhase::Solve);
   require(ready&&contactReady&&!pending&&h.dt>0&&isFinite(h.dt),"Invalid contact request");
   p.copy(acceptedP);prev.copy(acceptedPrev);q.copy(acceptedQ);resetContact();
   auto begin=std::chrono::steady_clock::now();solveContact(h.dt);
#ifdef __CUDACC__
   check(cudaGetLastError());waitStream();
#endif
   ContactStats row{};contactStats.download(&row);pending=true;priorCandidate=prior;
   double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-begin).count();
   return {MAGIC,0,
#ifdef __CUDACC__
 2,
#elif defined(BIOME_METAL)
 1,
#else
 0,
#endif
 init.n,init.f,row.vertexFace,row.edgeEdge,row.uncertain,row.normalImpulseNs,row.maxCorrectionM,ms,ms};
 }
 void setup(Header h){HostScope cost(HostPhase::Setup);GPU_PROFILE(Setup);
   require(!ready&&h.n&&h.f&&h.materials&&h.incidents,"Invalid initial topology");
   require(h.passes<=1,"Unsupported native shell family");legacy=h.passes==1;
   init=h;prior=h.previousDt;require(prior>0&&isFinite(prior),"Invalid previous interval");
   auto xs=readArray<Vec>(h.n),vs=readArray<Vec>(h.n);auto mass=readArray<double>(h.n),history=readArray<double>(size_t(h.f)*3);
   auto fs=readArray<Face>(h.f);auto hs=readArray<Hinge>(h.h);auto ms=readArray<Material>(h.materials);
   auto off=readArray<U>(size_t(h.n)+1);auto adj=readArray<Incident>(h.incidents);
   require(off.front()==0&&off.back()==h.incidents,"Invalid material adjacency");
   for(U i=0;i<h.n;i++){require(off[i]<=off[i+1]&&off[i+1]<=h.incidents&&isFinite(mass[i])&&mass[i]>=0,"Invalid vertex data");require(isFinite(xs[i].x)&&isFinite(xs[i].y)&&isFinite(xs[i].z)&&isFinite(vs[i].x)&&isFinite(vs[i].y)&&isFinite(vs[i].z),"Nonfinite positions");}
   for(auto &f:fs){require(f.mat<h.materials&&f.area>0&&isFinite(f.area),"Invalid face");for(auto i:f.idx)require(i<h.n,"Invalid face node");for(double v:f.u)require(isFinite(v),"Invalid rest metric");for(double v:f.v)require(isFinite(v),"Invalid rest metric");}
   for(auto &b:hs){require(b.k>=0&&isFinite(b.k)&&isFinite(b.rest),"Invalid hinge");for(auto i:b.idx)require(i<h.n,"Invalid hinge node");}
   for(U i=0;i<h.n;i++)for(U j=off[i];j<off[i+1];j++){auto a=adj[j];require(a.kind==0?(a.index<h.f&&a.slot<3&&fs[a.index].idx[a.slot]==i):(a.kind==1&&a.index<h.h&&a.slot<4&&hs[a.index].idx[a.slot]==i),"Invalid incidence");}
   for(double z:history)require(isFinite(z),"Nonfinite history");
   for(auto&r:ms){require(isFinite(r.relax)&&r.relax>=0&&r.relax<=1&&isFinite(r.relaxTime)&&r.relaxTime>0&&isFinite(r.viscosity)&&r.viscosity>=0,"Invalid material law");for(double v:r.C)require(isFinite(v),"Invalid stiffness");for(double v:r.hardening)require(isFinite(v),"Invalid hardening");for(double v:r.compression)require(isFinite(v),"Invalid compression");for(double v:r.loss)require(isFinite(v),"Invalid softening");}
   auto put=[](auto&b,const auto&v){b.allocate(v.size());b.upload(v.data());};
   put(faces,fs);put(hinges,hs);put(mat,ms);put(offsets,off);put(incident,adj);put(inv,mass);put(acceptedP,xs);put(acceptedPrev,vs);put(acceptedQ,history);
   p.allocate(h.n);prev.allocate(h.n);predicted.allocate(h.n);old.allocate(h.n);direction.allocate(h.n);diag.allocate(h.n);nodeEnergy.allocate(h.n);q.allocate(size_t(h.f)*3);fw.allocate(h.f);hw.allocate(h.h);ctl.allocate(1);if(legacy){legacyFaceLambda.allocate(h.f);legacyHingeLambda.allocate(h.h);
#if defined(__CUDACC__) || defined(BIOME_METAL)
   legacyPlan.prepare(fs,hs,h.n);
#endif
   }
#ifdef __CUDACC__
   // Descent does not require a self-contact workspace. Its partials
   // reuse one already-consumed FaceWork gradient row per block.
   if(!legacy||legacyPlan.ready){
     int device=0,support=0,sm=0,blocks=0;
     check(cudaGetDevice(&device));check(cudaDeviceGetAttribute(&support,cudaDevAttrCooperativeLaunch,device));
     if(support){
       check(cudaDeviceGetAttribute(&sm,cudaDevAttrMultiProcessorCount,device));
       if(legacy){
         check(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&blocks,kLegacyGrid,128,0));
         legacyBlocks=sm*blocks;
       }else{
         check(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&blocks,kDescent,128,0));
         size_t rows=std::max({h.f,h.h,h.n});
         descentBlocks=int(std::min({size_t(sm*blocks),size_t(h.f),(rows+127)/128}));
       }
     }
   }
#endif
   ready=true;
 }
 bool isIntegrated(Header h){return h.op==257||h.op==259||h.op==260||h.op==261||h.op==264||h.op==284;}
 Scene beginInterval(Header h,U prefix=0){CPU_PHASE(BeginInterval);GPU_PROFILE(Predict);
   require(ready&&!pending&&h.dt>0&&isFinite(h.dt)&&h.passes>0&&isFinite(h.gravity)&&isFinite(h.drag)&&h.drag>=0&&isFinite(h.hingeViscosity)&&h.hingeViscosity>=0,"Invalid interval");
   // A same-horizon continuation already owns the prediction, first
   // strains, multipliers, contacts and accumulated work. Undo only the
   // final support velocity and irreversible history evaluations. The
   // previous coordinate of every predicted node is the accepted p.
   if(prefix){
     require(prefix<h.passes&&priorCandidate==h.dt,"Invalid sweep continuation");
     prev.copy(acceptedP);q.copy(acceptedQ);
   }else{
     // Prediction writes every candidate p/prev. Read its two inputs
     // directly from the accepted buffers, which stay intact for retry.
#ifdef BIOME_METAL
     p.copy(acceptedP);prev.copy(acceptedPrev);
#endif
     q.copy(acceptedQ);ctl.zeroScalar();resetContact();metalDescents=0;
   }
   Scene s{init.n,init.f,init.h,faces.data,hinges.data,mat.data,offsets.data,incident.data,inv.data,p.data,prev.data,predicted.data,old.data,direction.data,q.data,diag.data,nodeEnergy.data,fw.data,hw.data,ctl.data,h.dt,h.gravity,h.drag,prior,h.hingeViscosity};
   if(occupancyCount){
     s.occupancy=occupancyGrids.data;s.occupancyRoots=occupancyRoots.data;s.occupancyCount=occupancyCount;
     s.occupancyTrial=occupancyTrial.data;s.occupancyAccepted=occupancyAccepted.data;
     s.occupancyReactions=reactions.data;s.occupancyRanks=occupancyRanks.data;s.occupancySequence=occupancySequence.data;s.occupancyTouched=occupancyTouched.data;s.occupancyProjected=!legacy;
     if(prefix)return s;
#ifdef __CUDACC__
     {kOccupancyInit<<<(s.n+127)/128,128,0,stream>>>(s);traceLaunch("kOccupancyInit");}
#else
     for(U i=0;i<s.n;i++)occupancyInit(s,i);
#endif
   }

   if(prefix)return s;
#ifdef __CUDACC__
#define LAUNCH(K,N) if(N){K<<<((N)+127)/128,128,0,stream>>>(s);traceLaunch(#K);}
   kPredict<<<(s.n+127)/128,128,0,stream>>>(s,acceptedP.data,acceptedPrev.data);traceLaunch("kPredict");
   LAUNCH(kStartFace,s.f);LAUNCH(kStartHinge,s.h);
#elif defined(BIOME_METAL)
   metalRuntime().predict(s);
#else
   for(U i=0;i<s.n;i++)predictFrom(s,i,acceptedP.data[i],acceptedPrev.data[i]);
   for(U i=0;i<s.f;i++)initialFace(s,i);for(U i=0;i<s.h;i++)initialHinge(s,i);
#endif
   if(legacy){
#ifdef __CUDACC__
     check(cudaMemsetAsync(legacyFaceLambda.data,0,legacyFaceLambda.n*sizeof(Vec),stream));
     if(legacyHingeLambda.n)check(cudaMemsetAsync(legacyHingeLambda.data,0,legacyHingeLambda.n*sizeof(double),stream));
#else
     std::fill_n(legacyFaceLambda.data,legacyFaceLambda.n,Vec{});std::fill_n(legacyHingeLambda.data,legacyHingeLambda.n,0.);
#endif
   }
   if(isIntegrated(h)){observeEnvelope(s,true);if(outerAdmission)buildAdmission(s);}
   return s;
 }
 bool onContinuousFloor(){
   if(!floorProof.n)floorProof.allocate(1);
#ifdef __CUDACC__
   {kContinuousFloor<<<1,128,0,stream>>>(acceptedP.data,acceptedPrev.data,init.n,radius,floorProof.data);traceLaunch("kContinuousFloor");}
   U result=0;floorProof.download(&result);return result!=0;
#elif defined(BIOME_METAL)
   metalRuntime().floorProof(acceptedP.data,acceptedPrev.data,init.n,radius,floorProof.data);U result=0;floorProof.download(&result);return result!=0;
#else
   return continuousFloor(acceptedP.data,acceptedPrev.data,init.n,radius);
#endif
 }
 void buildAdmission(Scene s){
   if(!admissionEnvelope.n)admissionEnvelope.allocate(1);
   if(admittedBoxes.n!=boxes.n)admittedBoxes.allocate(boxes.n);
   if(admittedCapsules.n!=capsules.n)admittedCapsules.allocate(capsules.n);
   if(admittedRigids.n!=rigidRoots.n)admittedRigids.allocate(rigidRoots.n);
   RigidScene rigid{rigidNodes.data,rigidRoots.data,rigidPlanes.data,rigidCells.data,U(rigidRoots.n)};
#ifdef __CUDACC__
   // The initial observation just reduced these exact p and prev
   // coordinates. Expand a separate copy to include link targets.
   if(trackEnvelope)admissionEnvelope.copy(sweptEnvelope);
   else {kObserveBounds<<<1,128,0,stream>>>(s,admissionEnvelope.data,true);traceLaunch("kObserveBounds");}
   {kExpandAdmission<<<1,32,0,stream>>>(admissionEnvelope.data,sharedAdmissionLinks?sharedAdmissionLinks:links.data,U(sharedAdmissionLinks?outerAdmissionIndices.n:links.n),sharedAdmissionLinks?outerAdmissionIndices.data:nullptr);traceLaunch("kExpandAdmission");}
   if(boxes.n){kMaskBoxes<<<(boxes.n+127)/128,128,0,stream>>>(boxes.data,U(boxes.n),admissionEnvelope.data,admittedBoxes.data);traceLaunch("kMaskBoxes");}
   if(capsules.n){kMaskCapsules<<<(capsules.n+127)/128,128,0,stream>>>(capsules.data,U(capsules.n),admissionEnvelope.data,admittedCapsules.data);traceLaunch("kMaskCapsules");}
   if(rigid.count){kMaskRigids<<<(rigid.count+127)/128,128,0,stream>>>(rigid,admissionEnvelope.data,admittedRigids.data);traceLaunch("kMaskRigids");}
#elif defined(BIOME_METAL)
   metalRuntime().observe(s,admissionEnvelope.data,true);
   metalRuntime().envelope(admissionEnvelope.data,nullptr,sharedAdmissionLinks?sharedAdmissionLinks:links.data,U(sharedAdmissionLinks?outerAdmissionIndices.n:links.n),sharedAdmissionLinks?outerAdmissionIndices.data:nullptr,true);
   metalRuntime().admission(admissionEnvelope.data,boxes.data,U(boxes.n),capsules.data,U(capsules.n),rigid,admittedBoxes.data,admittedCapsules.data,admittedRigids.data);
#else
   Bounds b=trackEnvelope?*sweptEnvelope.data:emptyBounds();
   if(!trackEnvelope)for(U i=0;i<s.n;i++){b=joinBounds(b,pointEnvelope(s.p[i]));b=joinBounds(b,pointEnvelope(s.prev[i]));}
   expandAdmission(&b,sharedAdmissionLinks?sharedAdmissionLinks:links.data,U(sharedAdmissionLinks?outerAdmissionIndices.n:links.n),sharedAdmissionLinks?outerAdmissionIndices.data:nullptr);*admissionEnvelope.data=b;
   for(U i=0;i<boxes.n;i++)admittedBoxes.data[i]=overlap(b,{boxes.data[i].lo,boxes.data[i].hi});
   for(U i=0;i<capsules.n;i++)admittedCapsules.data[i]=overlap(b,capsules.data[i].bounds);
   for(U i=0;i<rigid.count;i++)admittedRigids.data[i]=rigid.nodes[rigid.roots[i]].type==4||overlap(b,rigid.nodes[rigid.roots[i]].bounds);
#endif
 }
 void beginOuterEnvelope(){
   if(!trackEnvelope)return;
   if(!outerEnvelope.n)outerEnvelope.allocate(1);
   Bounds empty=emptyBounds();outerEnvelope.upload(&empty);
 }
 void keepOuterEnvelope(){
   if(!trackEnvelope)return;
   const Attachment* rows=sharedAdmissionLinks?sharedAdmissionLinks:links.data;
   U n=U(sharedAdmissionLinks?outerAdmissionIndices.n:links.n);const U* ids=sharedAdmissionLinks?outerAdmissionIndices.data:nullptr;
#ifdef __CUDACC__
   {kOuterEnvelope<<<1,32,0,stream>>>(outerEnvelope.data,sweptEnvelope.data,rows,n,ids);traceLaunch("kOuterEnvelope");}
#elif defined(BIOME_METAL)
   metalRuntime().envelope(outerEnvelope.data,sweptEnvelope.data,rows,n,ids,false);
#else
   accumulateOuterEnvelope(outerEnvelope.data,sweptEnvelope.data,rows,n,ids);
#endif
 }
 void publishOuterEnvelope(){if(trackEnvelope)sweptEnvelope.copy(outerEnvelope);}
 void observeEnvelope(Scene s,bool initial=false){
   if(!trackEnvelope)return;
#ifdef __CUDACC__
   {kObserveBounds<<<1,128,0,stream>>>(s,sweptEnvelope.data,initial);traceLaunch("kObserveBounds");}
#elif defined(BIOME_METAL)
   metalRuntime().observe(s,sweptEnvelope.data,initial);
#else
   Bounds b=initial?emptyBounds():*sweptEnvelope.data;
   for(U i=0;i<s.n;i++){b=joinBounds(b,pointEnvelope(s.p[i]));if(initial)b=joinBounds(b,pointEnvelope(s.prev[i]));}
   *sweptEnvelope.data=b;
#endif
 }
 U directionalAfter=UINT32_MAX;
 double projectedDescentScale=1.0;
 void descend(Scene s,U pass){CPU_PHASE(Descend);GPU_PROFILE(Descent);
#ifdef BIOME_METAL
   if(!legacy){metalRuntime().descend(s);metalDescents++;return;}
#endif
   if(s.occupancyCount){
#ifdef __CUDACC__
     {kOccupancySweep<<<(s.n+127)/128,128,0,stream>>>(s);traceLaunch("kOccupancySweep");}
#elif defined(BIOME_METAL)
     metalRuntime().command(s,[&](id<MTLComputeCommandEncoder> enc){metalRuntime().launch(enc,"shellOccupancySweep",s.n);});
#else
     for(U i=0;i<s.n;i++)occupancySweep(s,i);
#endif
   }
   if(legacy){
#ifdef __CUDACC__
     if(legacyPlan.ready){
       auto plan=legacyPlan.schedule(bool(pass&1));
       U width=legacyPlan.directions[pass&1].width;
       U blocks=std::min(U(legacyBlocks),1+(width-1)/128);
       if(blocks>1){
         void* args[]={&s,&legacyFaceLambda.data,&legacyHingeLambda.data,&plan};
         check(cudaLaunchCooperativeKernel(reinterpret_cast<void*>(kLegacyGrid),blocks,128,args,0,stream));
         traceLaunch("kLegacyGrid");
       }else{
         kLegacyLayerSweep<<<1,128,0,stream>>>(s,legacyFaceLambda.data,legacyHingeLambda.data,plan);
         traceLaunch("kLegacyLayerSweep");
       }
     }
     else {kLegacySweep<<<1,1,0,stream>>>(s,legacyFaceLambda.data,legacyHingeLambda.data,bool(pass&1));traceLaunch("kLegacySweep");}
#elif defined(BIOME_METAL)
     if(legacyPlan.ready){
       auto plan=legacyPlan.schedule(bool(pass&1));metalRuntime().legacyLayers(s,legacyFaceLambda.data,legacyHingeLambda.data,plan.faceOrder,plan.faceOffsets,plan.hingeOrder,plan.hingeOffsets,plan.faceLevels,plan.hingeLevels,legacyPlan.directions[pass&1].width);
     }else metalRuntime().legacy(s,legacyFaceLambda.data,legacyHingeLambda.data,bool(pass&1));metalDescents++;
#else
     legacySweep(s,legacyFaceLambda.data,legacyHingeLambda.data,bool(pass&1));
#endif
     return;
   }
#ifdef __CUDACC__
   if(descentBlocks){
     void* args[]={&s};check(cudaLaunchCooperativeKernel(reinterpret_cast<void*>(kDescent),descentBlocks,128,args,0,stream));traceLaunch("kDescent");
   }else{
     LAUNCH(kFace,s.f);LAUNCH(kHinge,s.h);LAUNCH(kGather,s.n);{kBegin<<<1,128,0,stream>>>(s);traceLaunch("kBegin");}
     for(double step=.4;step>EPS;step*=.5){LAUNCH(kPropose,s.n);LAUNCH(kLineFace,s.f);LAUNCH(kLineHinge,s.h);{kAccept<<<1,128,0,stream>>>(s);traceLaunch("kAccept");}}
   }
#else
   for(U i=0;i<s.f;i++)evaluateFace(s,i,true);for(U i=0;i<s.h;i++)evaluateHinge(s,i,true);
#ifdef ROOM_PORTABLE_SKIN_LOD
   if(pass>=directionalAfter){for(U i=0;i<s.n;i++)gatherDirectional(s,i);}
   else
#endif
   {for(U i=0;i<s.n;i++)gather(s,i);}
   CPU_PHASE(LineSearch);
   beginLine(s);
   s.control->step*=projectedDescentScale;
   while(s.control->active){for(U i=0;i<s.n;i++)propose(s,i);for(U i=0;i<s.f;i++)evaluateFace(s,i,false);for(U i=0;i<s.h;i++)evaluateHinge(s,i,false);acceptLine(s);}
#endif
 }
 void projectAttachments(Scene s){CPU_PHASE(Attachments);GPU_PROFILE(Links);
#ifdef __CUDACC__
   if(links.n){kLinks<<<1,32,0,stream>>>(s,links.data,U(links.n),sampleTable());traceLaunch("kLinks");}
#elif defined(BIOME_METAL)
   metalRuntime().links(s,links.data,U(links.n),sampleTable());
#else
   projectLinks(s,links.data,U(links.n),sampleTable());
#endif
 }
 void projectExternal(Scene s,Header h,U pass,bool includeSkin=true){CPU_PHASE(External);
   if(capsuleProtocol)solveCapsules(h.dt);
   RigidScene rigid{rigidNodes.data,rigidRoots.data,rigidPlanes.data,rigidCells.data,U(rigidRoots.n)};
#ifdef __CUDACC__
   {GPU_PROFILE(RigidFloor);
   if(rigidProtocol){if(rigid.count){kRigidNodes<<<(s.n+127)/128,128,0,stream>>>(s,rigid,reactions.data,muS,muK,pass==0,outerAdmission?admittedRigids.data:nullptr);traceLaunch("kRigidNodes");}}
   else if(boxes.n){kBoxes<<<(s.n+127)/128,128,0,stream>>>(s,boxes.data,U(boxes.n),reactions.data,muS,muK,pass==0,outerAdmission?admittedBoxes.data:nullptr);traceLaunch("kBoxes");}
   {kSupport<<<(s.n+127)/128,128,0,stream>>>(s,support.data,radius,muS,muK,(h.f&1)&&pass==0);traceLaunch("kSupport");}}
#elif defined(BIOME_METAL)
   if(rigidProtocol){
     if(metalRigidReady)metalRuntime().rigid(s,rigid,metalRigidFrames.data,metalRigidDepth,reactions.data,muS,muK,pass==0,outerAdmission?admittedRigids.data:nullptr);
     else {metalRuntime().flush();for(U i=0;i<s.n;i++)projectRigidNode(s,i,rigid,reactions.data,muS,muK,pass==0,outerAdmission?admittedRigids.data:nullptr);}
   }
   else metalRuntime().boxes(s,boxes.data,U(boxes.n),reactions.data,muS,muK,pass==0,outerAdmission?admittedBoxes.data:nullptr);
   metalRuntime().floor(s,support.data,radius,muS,muK,(h.f&1)&&pass==0);
#else
   if(rigidProtocol){for(U i=0;i<s.n;i++)projectRigidNode(s,i,rigid,reactions.data,muS,muK,pass==0,outerAdmission?admittedRigids.data:nullptr);}
   else if(boxes.n)for(U i=0;i<s.n;i++)projectBoxes(s,i,boxes.data,U(boxes.n),reactions.data,muS,muK,pass==0,outerAdmission?admittedBoxes.data:nullptr);
   for(U i=0;i<s.n;i++)floorContact(s,i,support.data,radius,muS,muK,(h.f&1)&&pass==0);
#endif
   if(s.occupancyCount){
#ifdef __CUDACC__
     {kOccupancyFinish<<<1,128,0,stream>>>(s);traceLaunch("kOccupancyFinish");}
#elif defined(BIOME_METAL)
     metalRuntime().occupancyFinish(s);
#else
     occupancyFinishSweep(s);
#endif
   }
   observeEnvelope(s);
   if(includeSkin&&skinProtocol&&(skinEvery||pass+1==h.passes)){solveSkin(h.dt);observeEnvelope(s);}
 }
 void finishInterval(Scene s,bool integrated){CPU_PHASE(FinishInterval);
#ifdef __CUDACC__
   {GPU_PROFILE(Fine);if(integrated)fine.evolve(s);}
   {GPU_PROFILE(History);if(integrated){kVelocity<<<(s.n+127)/128,128,0,stream>>>(s,support.data);traceLaunch("kVelocity");}
   LAUNCH(kHistory,s.f);LAUNCH(kFinalHinges,s.h);}
   {GPU_PROFILE(Energy);{kFinal<<<1,128,0,stream>>>(s);traceLaunch("kFinal");}}
#undef LAUNCH
#else
   if(integrated)fine.evolve(s);
#ifdef BIOME_METAL
   if(integrated)metalRuntime().supportFinish(s,support.data);
#else
   if(integrated)for(U i=0;i<s.n;i++)finishSupport(s,i,support.data);
#endif
   if(!s.control->failure){
#ifdef BIOME_METAL
     metalRuntime().history(s);
#else
     for(U i=0;i<s.f;i++)history(s,i);finalEnergy(s);
#endif
   }
#endif
 }
 Reply receipt(Header h,double wall,double kernel){
   Control c{};ctl.download(&c);
   if(!c.failure){pending=true;priorCandidate=h.dt;}
   return {MAGIC,c.failure,
#ifdef __CUDACC__
 2,
#elif defined(BIOME_METAL)
 1,
#else
 0,
#endif
 init.n,init.f,c.accepted,c.tries,
#ifdef BIOME_METAL
 (metalDescents&0x7fffffffu)|((isIntegrated(h)&&canBatchInterval()&&metalDescents)?0x80000000u:0u),
#else
 metalDescents,
#endif
 c.newEnergy,c.tension,wall,kernel};
 }
 Reply step(Header h){
   if(isIntegrated(h))prepareConstraints(h);return stepPrepared(h);
 }
 Reply stepPrepared(Header h,U prefix=0){HostScope cost(HostPhase::Solve);
   const bool integrated=isIntegrated(h);
   auto started=std::chrono::steady_clock::now();
#ifdef BIOME_METAL
   double metalStart=metalRuntime().elapsed;
#endif
#ifdef __CUDACC__
   check(cudaEventRecord(intervalBegin,stream));
#endif
   Scene s=beginInterval(h,prefix);
#ifdef BIOME_METAL
   bool full=canBatchInterval();std::unique_ptr<MetalRuntime::Batch> whole;
   if(full){if(!metalGate.n)metalGate.allocate(1);whole=std::make_unique<MetalRuntime::Batch>(metalRuntime(),true);metalRuntime().resetGate(metalGate.data);}
#endif
   for(U pass=prefix;pass<h.passes;pass++){
#ifdef BIOME_METAL
     std::unique_ptr<MetalRuntime::Batch> batch;
     if(full){metalRuntime().beginSweep();metalRuntime().checkSweep(s.control);metalRuntime().countSweep();}
     else{if(s.control->failure)break;batch=std::make_unique<MetalRuntime::Batch>(metalRuntime());}
#elif !defined(__CUDACC__)
     if(s.control->failure)break;
#endif
     descend(s,pass);
     if(integrated){projectAttachments(s);observeEnvelope(s);}
     if(contactReady&&(checkEvery||h.h||pass==(h.passes-1)/2||pass==h.passes-1))solveContact(h.dt);
     if(integrated)projectExternal(s,h,pass);
#ifdef BIOME_METAL
     if(batch)batch->finish();
#endif
   }
#ifdef BIOME_METAL
   if(whole){whole->finish();MetalGateState g{};metalGate.download(&g);metalDescents=g.sweeps;}
#endif
   finishInterval(s,integrated);
#ifdef __CUDACC__
   float ms=intervalElapsed();
#else
   #ifdef BIOME_METAL
   double ms=metalRuntime().elapsed-metalStart;
#else
   double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();
#endif
#endif
   return receipt(h,std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count(),double(ms));
 }
 // The original outer integrator owns level checkpoints. Keep the
 // corresponding exact numerical states device-resident at those real
 // boundaries; a rewind does not upload an unchanged chart or endpoint.
 struct OuterCheckpoint {Buffer<Vec> p,prev;Buffer<double> q,fine;double dt=0;};
 std::unordered_map<U,std::unique_ptr<OuterCheckpoint>> outer;
 Buffer<OuterHit> compactHits;Buffer<ContactReceipt> compactReceipt;Buffer<OuterTrialWork> trialWork;
 bool saveOuter(U token){
   require(ready&&!pending&&token,"Invalid outer checkpoint identity");
   auto it=outer.find(token);
   if(it==outer.end()){
     const size_t need=acceptedP.n*sizeof(Vec)+acceptedPrev.n*sizeof(Vec)+acceptedQ.n*sizeof(double);
     if(need>budget-usedBytes)return false;
     try{
       auto row=std::make_unique<OuterCheckpoint>();row->p.allocate(acceptedP.n);row->prev.allocate(acceptedPrev.n);row->q.allocate(acceptedQ.n);
       it=outer.emplace(token,std::move(row)).first;
     }catch(const std::exception&){return false;}
   }
   auto& row=*it->second;
   if(fine.outerActive&&row.fine.n!=fine.outerAccepted.n){
     if(fine.outerAccepted.n>(budget-usedBytes)/sizeof(double))return false;
     try{row.fine.allocate(fine.outerAccepted.n);}catch(const std::exception&){return false;}
   }
   row.p.copy(acceptedP);row.prev.copy(acceptedPrev);row.q.copy(acceptedQ);row.dt=prior;
   if(fine.outerActive)row.fine.copy(fine.outerAccepted);return true;
 }
 void restoreOuter(U token){
   require(ready&&!pending&&outer.count(token),"Missing exact device outer checkpoint");
   auto& row=*outer.at(token);acceptedP.copy(row.p);acceptedPrev.copy(row.prev);acceptedQ.copy(row.q);prior=row.dt;if(fine.outerActive)fine.outerAccepted.copy(row.fine);
 }
 // Rewind only the actual numerical state. The immutable rest
 // topology, device allocations and BVH order remain resident.
 void resetAccepted(Header h){
   require(ready&&!pending&&h.n==init.n&&h.f==init.f&&h.previousDt>0&&isFinite(h.previousDt),"Invalid numerical checkpoint");
   auto x=readArray<Vec>(h.n),v=readArray<Vec>(h.n);auto z=readArray<double>(size_t(h.f)*3);
   for(const auto& a:x)require(isFinite(a.x)&&isFinite(a.y)&&isFinite(a.z),"Nonfinite checkpoint");
   for(const auto& a:v)require(isFinite(a.x)&&isFinite(a.y)&&isFinite(a.z),"Nonfinite checkpoint");
   for(double a:z)require(isFinite(a),"Nonfinite checkpoint history");
   acceptedP.upload(x.data());acceptedPrev.upload(v.data());acceptedQ.upload(z.data());prior=h.previousDt;
 }
 double priorCandidate=0;
 void candidate(const Reply&r){
   GPU_PROFILE(AcceptedReadback);
#ifdef __CUDACC__
   auto& a=staging.p;auto& b=staging.prev;auto& z=staging.q;
   a.resize(p.n);b.resize(prev.n);z.resize(q.n);
   {
     const size_t bytes=(p.n+prev.n)*sizeof(Vec)+q.n*sizeof(double);
     HostScope cost(HostPhase::Download,bytes);GPU_PROFILE_BYTES(Download,bytes);
     check(cudaMemcpyAsync(a.data(),p.data,p.n*sizeof(Vec),cudaMemcpyDeviceToHost,stream));
     check(cudaMemcpyAsync(b.data(),prev.data,prev.n*sizeof(Vec),cudaMemcpyDeviceToHost,stream));
     check(cudaMemcpyAsync(z.data(),q.data,q.n*sizeof(double),cudaMemcpyDeviceToHost,stream));
     waitStream();
   }
   emit(&r,1);emit(a.data(),a.size());emit(b.data(),b.size());emit(z.data(),z.size());
#else
#ifdef BIOME_METAL
   metalRuntime().flush();
#endif
   emit(&r,1);emit(p.data,p.n);emit(prev.data,prev.n);emit(q.data,q.n);
#endif
   flushOutput();
 }
 void exchangeState(){acceptedP.exchange(p);acceptedPrev.exchange(prev);acceptedQ.exchange(q);}
 void commit(){require(pending,"No physical candidate");exchangeState();prior=priorCandidate;fine.commit();pending=false;}
};
#include "coupled_worker.hpp"
#include "outer_interval.hpp"
#ifdef __CUDACC__
static void emitPhaseProfile(){
 require(phaseProfile,"CUDA profiling was not requested");
 check(cudaStreamSynchronize(stream));
 constexpr U count=U(ProfilePhase::Count);std::array<U,count> calls{};std::array<uint64_t,count> bytes{};std::array<double,count> device{},host{};
 for(auto& x:phaseSamples){
   float ms=0;if(cudaEventElapsedTime(&ms,x.begin,x.end)!=cudaSuccess)phaseProfileFault=true;
   else{calls[x.phase]++;bytes[x.phase]+=x.bytes;device[x.phase]+=ms;host[x.phase]+=x.hostMs;}
   cudaEventDestroy(x.begin);cudaEventDestroy(x.end);
 }
 phaseSamples.clear();unsigned long long ticks[5]{};
 check(cudaMemcpyFromSymbol(ticks,descentCycles,sizeof(ticks)));
 unsigned long long capsuleRows[5]{};check(cudaMemcpyFromSymbol(capsuleRows,capsuleScheduleCounters,sizeof(capsuleRows)));
 unsigned long long ordered[24]{};check(cudaMemcpyFromSymbol(ordered,orderedCounters,sizeof(ordered)));
 U header[]{0x31505243u,count,U(phaseProfileFault),34};emit(header,4);
 for(U i=0;i<count;i++){emit(&calls[i],1);emit(&bytes[i],1);double row[]{device[i],host[i]};emit(row,2);}
 emit(ticks,5);emit(capsuleRows,5);emit(ordered,24);flushOutput();
}
#endif
static void emitHostProfile(){
 require(hostProfile&&!HostScope::current,"Host profiling was not requested");
 const uint64_t counters[]{allocatedBytes,allocationCount,peakLiveBytes,usedBytes,staging.bytes(),swapBytes,streamWaits,
#ifdef ROOM_PORTABLE_SKIN_LOD
   uint64_t(demandSkinEnabled()),skinLod.sweeps,skinLod.inputs,skinLod.leaves,skinLod.partitions,skinLod.prepareNs,skinLod.solveNs,
   skinCounters.queries,skinCounters.hits,skinCounters.visits,skinCounters.pairs,
   skinCounters.reverse,skinCounters.edges,skinCounters.contacts,skinCounters.initial,
   skinCounters.reused,skinCounters.windings,skinCounters.iterations,skinCounters.refitNs,
   skinCounters.searchNs,skinCounters.projectNs,skinCounters.fallbacks,skinCounters.rebuilds
#endif
 };
 constexpr U count=sizeof(counters)/sizeof(*counters);
 const U header[]{0x31504854u,1,U(hostSamples.size()),count};
 // Exclude the diagnostic itself from both measured windows.
 hostProfile=false;
 emit(header,4);emit(hostSamples.data(),hostSamples.size());emit(counters,count);flushOutput();
#ifdef ROOM_PORTABLE_SKIN_LOD
 skinLod={};skinCounters={};
#endif
 hostSamples={};allocatedBytes=allocationCount=swapBytes=streamWaits=0;
 hostProfile=true;
}
struct PhysicalContext {
 std::unique_ptr<Worker> owner=std::make_unique<Worker>();
 std::unique_ptr<CoupledWorker> coupled;
 bool pending()const{return coupled?coupled->pending:owner->pending;}
};
int main(){
 try{
  const char* hostFlag=std::getenv("TEXTILE_NATIVE_HOST_PROFILE");
  hostProfile=hostFlag&&std::strcmp(hostFlag,"1")==0;
  HostScope startup(HostPhase::Startup);
  if(const char* val=std::getenv("TEXTILE_GPU_BUFFER_BYTES")){
    char* end=nullptr;errno=0;auto value=strtoull(val,&end,10);
    require(!errno&&val[0]>='0'&&val[0]<='9'&&end&&!*end&&value&&value<=SIZE_MAX,"Invalid buffer admission");
    budget=size_t(value);
  }
#ifdef __CUDACC__
  BackgroundStream background;
  phaseProfile=std::getenv("TEXTILE_GPU_PROFILE")!=nullptr;
  if(phaseProfile){U yes=1;check(cudaMemcpyToSymbol(measureOrdered,&yes,sizeof(yes)));check(cudaMemcpyToSymbol(measureDescent,&yes,sizeof(yes)));check(cudaMemcpyToSymbol(measureCapsuleSchedule,&yes,sizeof(yes)));}
#endif
  std::unordered_map<U,std::unique_ptr<PhysicalContext>> contexts;U selected=0;contexts[0]=std::make_unique<PhysicalContext>();Header h{};
  startup.finish();
  while(fread(&h,sizeof(h),1,stdin)==1){
    require(h.magic==MAGIC,"Invalid protocol");
#ifdef __CUDACC__
    if(h.op==289){hostProfile=false;emitPhaseProfile();hostProfile=hostFlag&&std::strcmp(hostFlag,"1")==0;continue;}
#endif
    if(h.op==290){emitHostProfile();continue;}
    HostScope command(HostPhase::Orchestration);
    if(hostProfile){auto& in=hostSamples[U(HostPhase::Input)];in.calls++;in.bytes+=sizeof(Header);}
    if(h.op==279){
      require(!contexts.at(selected)->pending(),"Pending physical context must resolve before selection");
      selected=h.n;if(!contexts.count(selected))contexts[selected]=std::make_unique<PhysicalContext>();continue;
    }
    if(h.op==280){
      require(h.n!=selected,"Select another physical context before release");
      auto it=contexts.find(h.n);require(it!=contexts.end()&&!it->second->pending(),"Invalid physical context release");contexts.erase(it);continue;
    }
    auto& context=*contexts.at(selected);auto& owner=context.owner;auto& coupled=context.coupled;
    if(h.op==258){require(!context.pending(),"Pending physical context reset");owner.reset(new Worker());coupled.reset();continue;}
    if(h.op==270){require(!owner->ready&&!coupled,"Existing device scene");coupled=std::make_unique<CoupledWorker>();coupled->setup(h);continue;}
    if(h.op==282||h.op==283){
      bool ok=true;
      if(coupled){
        require(!coupled->pending,"Pending coupled checkpoint");
        for(auto& p:coupled->pieces){if(h.op==282)p->restoreOuter(h.n);else ok=p->saveOuter(h.n)&&ok;}
      }else if(h.op==282)owner->restoreOuter(h.n);else ok=owner->saveOuter(h.n);
      if(h.op==283){U receipt=ok?1:0;emit(&receipt,1);flushOutput();}
      continue;
    }
    if(h.op==277||h.op==278){
      Worker* piece=owner.get();
      if(coupled){require(h.n<coupled->pieces.size(),"Invalid fine article");piece=coupled->pieces[h.n].get();}
      else require(h.n==0,"Invalid fine article");
      if(h.op==277){HostScope cost(HostPhase::Prepare);require(!piece->pending,"Fine preparation on pending candidate");piece->fine.prepare(h,piece->init.n);}
      else piece->fine.read(h.f,piece->pending);
      continue;
    }
    if(coupled){
      if(h.op==288)coupled->crossClock(h);
      else if(h.op==287){NativeOuter outer(*coupled);outer.run(h);}
      else if(h.op==271)coupled->step(h);
      else if(h.op==272)coupled->reset(h);
      else if(h.op==3||h.op==4)coupled->commit(h.op==3);
      else if(h.op==5)break;
      else throw std::runtime_error("Unsupported coupled command");
      continue;
    }
    Worker& w=*owner;
    if(h.op==286){NativeOuter outer(w);outer.run(h);continue;}
    if(h.op==257||h.op==259||h.op==260||h.op==261||h.op==264||h.op==284){Reply r=w.step(h);w.candidate(r);w.emitConstraints();}
    else if(h.op==1){w.setup(h);Reply r{MAGIC,0,
#ifdef __CUDACC__
 2,
#elif defined(BIOME_METAL)
 1,
#else
 0,
#endif
 h.n,h.f,0,0,0,0,0,0,0};emit(&r,1);flushOutput();}
    else if(h.op==2){Reply r=w.step(h);w.candidate(r);}
    else if(h.op==3){w.commit();}
    else if(h.op==4){require(w.pending,"No candidate");w.pending=false;}
    else if(h.op==5)break;
    else if(h.op==6||h.op==281)w.setupContact(h);
    else if(h.op==262)w.resetAccepted(h);
    else if(h.op==7){Reply r=w.directContact(h);w.candidate(r);}
    else throw std::runtime_error("Unsupported command");
  }
 }catch(const std::exception&e){fprintf(stderr,"%s\n",e.what());return 1;}
}
