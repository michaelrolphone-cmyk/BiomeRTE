// Device-resident variational shell equations from textile_shell.js.
// Binary64 portable and CUDA share the exact kernel source. This first
// protocol is a numerical shell qualification adapter, not a replacement
// for the complete contact/accepted-work solver until all families port.
#include <algorithm>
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
#ifdef __CUDACC__
#include <cuda_runtime.h>
#include <cooperative_groups.h>
#define HD __host__ __device__
#define KERNEL __global__
#else
#define HD
#define KERNEL static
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
HD static bool isFinite(double x){return isfinite(x);}
#include "ordered_contact.hpp"
struct Material {
 double C[9],compression[3],hardening[3],loss[3],relax,relaxTime,viscosity;
};
struct Face { U idx[3],mat; double u[3],v[3],area; };
struct Hinge { U idx[4]; double k,rest; };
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
 if(!frame(t,s.p,r)){r.energy=INFINITY;for(U j=0;j<3;j++){r.first[j]={};r.second[j]={};r.diag[j]=0;}return;}
 double stress[3],d[3],energy=response(mat,r.e,s.q+3*i,stress,d);
 double rate=mat.viscosity/s.dt,viscous=0,scale=s.dt*s.dt;
 for(U a=0;a<3;a++){double f=0;for(U b=0;b<3;b++)f+=mat.C[3*a+b]*(r.e[b]-r.start[b]);viscous+=(r.e[a]-r.start[a])*f;stress[a]+=rate*f;d[a]+=rate*mat.C[3*a+a];}
 r.energy=t.area*(energy+.5*rate*viscous);
 if(!gradient)return;
 double area=t.area*scale,a=stress[0]*r.iu,b=stress[1]*r.iv,c=stress[2],uu=r.Uv.sq(),vv=r.W.sq(),uv=r.Uv.dot(r.W);
 for(U j=0;j<3;j++){
   double x=t.u[j],y=t.v[j];
   r.first[j]=r.Uv*(area*(a*x+c*y));r.second[j]=r.W*(area*(b*y+c*x));
   r.diag[j]=area*(d[0]*x*x+d[1]*y*y+d[2]*(x*x*vv+y*y*uu+2*x*y*uv));
 }
}
HD static void evaluateHinge(Scene s,U i,bool gradient){
 const Hinge&h=s.hinges[i];HingeWork&r=s.hw[i];
 if(!hingeFrame(h,s.p,r)){r.energy=INFINITY;for(U j=0;j<4;j++){r.grad[j]={};r.diag[j]=0;}return;}
 double rate=s.hingeViscosity/s.dt,x=wrap(r.theta-h.rest),y=wrap(r.theta-r.start),k=s.dt*s.dt*h.k;
 r.energy=.5*h.k*(x*x+rate*y*y);
 if(gradient)for(U j=0;j<4;j++){Vec g=r.grad[j];r.diag[j]=k*(1+rate)*g.sq();r.grad[j]=g*(k*(x+rate*y));}
}
HD static void predict(Scene s,U i){
 if(i>=s.n)return;
 Vec p=s.p[i],delta=(p-s.prev[i])*(exp(-s.drag*s.dt)*s.dt/s.previousDt);
 s.prev[i]=p;s.p[i]=p+delta;s.p[i].y-=s.gravity*s.dt*s.dt;s.predicted[i]=s.p[i];
}
HD static void initialFace(Scene s,U i){
 FaceWork&r=s.fw[i];if(!frame(s.faces[i],s.prev,r)){r.start[0]=r.start[1]=r.start[2]=NAN;return;}
 for(U j=0;j<3;j++)r.start[j]=r.e[j];
}
HD static void initialHinge(Scene s,U i){HingeWork&r=s.hw[i];r.start=hingeFrame(s.hinges[i],s.prev,r)?r.theta:0;}
HD static void gather(Scene s,U i){
 Vec p=s.p[i];s.old[i]=p;double mass=s.inv[i]?1/s.inv[i]:0,d=mass;
 Vec g=(p-s.predicted[i])*mass;s.nodeEnergy[i]=.5*mass*(p-s.predicted[i]).sq();
 for(U k=s.offsets[i];k<s.offsets[i+1];k++){
   Incident a=s.incident[k];
   if(!a.kind){FaceWork&w=s.fw[a.index];g+=w.first[a.slot];g+=w.second[a.slot];d+=w.diag[a.slot];}
   else{HingeWork&w=s.hw[a.index];g+=w.grad[a.slot];d+=w.diag[a.slot];}
 }
 s.nodeDiag[i]=s.inv[i]?g.sq()/d:0;s.direction[i]=s.inv[i]?g*(-1/d):Vec{0,0,0};
}
HD static void beginLine(Scene s){
 Control&c=*s.control;double scale=s.dt*s.dt,energy=0,slope=0;
 // Same deterministic binary64 reduction order as the JS objective.
 // Parallel terms, serial reduction on the device, no host sync/readback.
 for(U i=0;i<s.n;i++){energy+=s.nodeEnergy[i];slope+=s.nodeDiag[i];}
 for(U i=0;i<s.f;i++)energy+=s.fw[i].energy*scale;
 for(U i=0;i<s.h;i++)energy+=s.hw[i].energy*scale;
 if(!isFinite(energy)||!isFinite(slope)){c.failure=1;c.active=0;return;}
 c.oldEnergy=energy;c.slope=slope;c.step=.4;c.active=slope>0&&!c.failure;
}
HD static void propose(Scene s,U i){
 if(!s.control->active)return;
 if(s.inv[i])s.p[i]=s.old[i]+s.direction[i]*s.control->step;
}
HD static void acceptLine(Scene s){
 Control&c=*s.control;if(!c.active)return;double cost=0;
 for(U i=0;i<s.f;i++)cost+=s.fw[i].energy;
 for(U i=0;i<s.h;i++)cost+=s.hw[i].energy;
 cost*=s.dt*s.dt;
 for(U i=0;i<s.n;i++)if(s.inv[i])cost+=.5*(s.p[i]-s.predicted[i]).sq()/s.inv[i];
 c.tries++;c.newEnergy=cost;
 if(isFinite(cost)&&cost<=c.oldEnergy-c.step*c.slope*1e-4){c.active=0;c.accepted++;return;}
 c.step*=.5;
 if(c.step<=EPS){for(U i=0;i<s.n;i++)s.p[i]=s.old[i];c.active=0;}
}
HD static void history(Scene s,U i){
 FaceWork&r=s.fw[i];const Face&t=s.faces[i];const Material&mat=s.materials[t.mat];
 if(!frame(t,s.p,r)){r.energy=INFINITY;return;}
 double* q=s.q+3*i,alpha=mat.relax?-expm1(-s.dt/mat.relaxTime):0;
 for(U j=0;j<3;j++)if(alpha)q[j]+=alpha*(r.e[j]-q[j]);
 for(U j=0;j<2;j++)if(mat.loss[j])q[j]=r.e[j]<=1e-12?0:maxd(q[j],r.e[j]);
 double stress[3],diag[3];r.energy=t.area*response(mat,r.e,q,stress,diag);
}
HD static void finalEnergy(Scene s){
 Control&c=*s.control;double e=0,tension=0;
 for(U i=0;i<s.f;i++){e+=s.fw[i].energy;tension=maxd(tension,maxd(s.fw[i].e[0],s.fw[i].e[1]));}
 for(U i=0;i<s.h;i++){HingeWork&r=s.hw[i];if(hingeFrame(s.hinges[i],s.p,r)){double x=wrap(r.theta-s.hinges[i].rest);e+=.5*s.hinges[i].k*x*x;}else e=INFINITY;}
 for(U i=0;i<s.n;i++)if(s.inv[i])e+=.5*(s.p[i]-s.prev[i]).sq()/(s.inv[i]*s.dt*s.dt)+s.gravity*s.p[i].y/s.inv[i];
 c.newEnergy=e;c.tension=tension;if(!isFinite(e))c.failure=1;
}
#ifdef __CUDACC__
#define PER(NAME,COUNT,FN) __global__ void NAME(Scene s){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<s.COUNT&&!s.control->failure){FN;}}
PER(kPredict,n,predict(s,i))
PER(kStartFace,f,initialFace(s,i))
PER(kStartHinge,h,initialHinge(s,i))
PER(kFace,f,evaluateFace(s,i,true))
PER(kHinge,h,evaluateHinge(s,i,true))
PER(kGather,n,gather(s,i))
PER(kPropose,n,propose(s,i))
PER(kLineFace,f,if(s.control->active)evaluateFace(s,i,false))
PER(kLineHinge,h,if(s.control->active)evaluateHinge(s,i,false))
PER(kHistory,f,history(s,i))
__global__ void kBegin(Scene s){if(!s.control->failure)beginLine(s);}
__global__ void kAccept(Scene s){if(!s.control->failure)acceptLine(s);}
__global__ void kFinal(Scene s){if(!s.control->failure)finalEnergy(s);}
__global__ void kContactPoints(ContactScene c){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<c.n)pointBounds(c,i);}
__global__ void kContactBounds(ContactScene c,U depth,bool edges){U i=blockIdx.x*blockDim.x+threadIdx.x;
 if(edges){if(i<c.edgeNodes)treeBounds(c,c.edgeTree,c.edgeBounds,i,depth);}
 else if(i<c.triNodes)treeBounds(c,c.triTree,c.triangles,i,depth);
}
__global__ void kOrderedSelf(ContactScene c){orderedSelf(c);}
__global__ void kCountPairs(ContactScene c,ContactWorkspace w){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<w.queries)w.counts[i]=queryPairs(c,i,nullptr);}
__global__ void kPrefix(ContactWorkspace w){prefix(w);}
__global__ void kEmitPairs(ContactScene c,ContactWorkspace w){U i=blockIdx.x*blockDim.x+threadIdx.x;if(!w.plan->overflow&&i<w.queries)queryPairs(c,i,w.pairs+w.offsets[i]);}
__global__ void kLayers(ContactScene c,ContactWorkspace w){dependencyLayers(c,w);}
__global__ void kApplyLayers(ContactScene c,ContactWorkspace w){
 auto grid=cooperative_groups::this_grid();U rank=grid.thread_rank(),size=grid.size();
 if(w.plan->overflow){if(!rank)orderedSelf(c);return;}
 for(U level=1;level<=w.plan->levels;level++){
   for(U i=w.levelOffsets[level]+rank;i<w.levelOffsets[level+1];i+=size)applyOneContact(c,w,w.levelOrder[i]);
   grid.sync();
 }
 if(!rank)reduceOrdered(c,w);
}
static void check(cudaError_t e){if(e!=cudaSuccess)throw std::runtime_error(cudaGetErrorString(e));}
#endif
template<class T> struct Buffer {
 T* data=nullptr;size_t n=0;
 ~Buffer(){release();}
 void release(){
#ifdef __CUDACC__
 if(data)cudaFree(data);
#else
 delete[] data;
#endif
 data=nullptr;n=0;
 }
 void allocate(size_t count){release();n=count;if(!count)return;
#ifdef __CUDACC__
 check(cudaMalloc(reinterpret_cast<void**>(&data),n*sizeof(T)));
#else
 data=new T[n];
#endif
 }
 void upload(const T* p){
#ifdef __CUDACC__
 if(n)check(cudaMemcpy(data,p,n*sizeof(T),cudaMemcpyHostToDevice));
#else
 if(n)std::copy(p,p+n,data);
#endif
 }
 void download(T* p)const{
#ifdef __CUDACC__
 if(n)check(cudaMemcpy(p,data,n*sizeof(T),cudaMemcpyDeviceToHost));
#else
 if(n)std::copy(data,data+n,p);
#endif
 }
 void copy(const Buffer&src){if(src.n!=n)throw std::runtime_error("Buffer topology mismatch");
#ifdef __CUDACC__
 if(n)check(cudaMemcpy(data,src.data,n*sizeof(T),cudaMemcpyDeviceToDevice));
#else
 if(n)std::copy(src.data,src.data+n,data);
#endif
 }
};
static void require(bool ok,const char* m){if(!ok)throw std::runtime_error(m);}
template<class T> static std::vector<T> readArray(size_t n){
 std::vector<T> v(n);if(n)require(fread(v.data(),sizeof(T),n,stdin)==n,"Short request");return v;
}
template<class T> static void emit(const T*p,size_t n){if(n)require(fwrite(p,sizeof(T),n,stdout)==n,"Short response");}
struct Worker {
 Buffer<Face> faces;Buffer<Hinge> hinges;Buffer<Material> mat;Buffer<U> offsets;Buffer<Incident> incident;
 Buffer<double> inv,q,acceptedQ,diag,nodeEnergy;
 Buffer<Vec> p,prev,acceptedP,acceptedPrev,predicted,old,direction;
 Buffer<FaceWork> fw;Buffer<HingeWork> hw;Buffer<Control> ctl;
 Header init{};bool ready=false,pending=false;double prior=0;
 Buffer<EdgeIds> contactEdges;Buffer<U> edgeOrder;
 Buffer<ContactNode> triTree,edgeTree;Buffer<Bounds> pointBox,triBox,edgeBox;Buffer<ContactStats> contactStats;
 U depth=0;double radius=0,muS=0,muK=0;bool contactReady=false,checkEvery=false;
 Buffer<U> queryCounts,queryOffsets,lastLevel,levelOffsets,levelOrder,levelCursor;
 Buffer<ContactPair> contactPairs;Buffer<ContactStats> contactRows;Buffer<ContactPlan> contactPlan;
 U capacity=0;
#ifdef __CUDACC__
 int cooperativeBlocks=0;
#endif
 void setupContact(Header h){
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
   pointBox.allocate(init.n);triBox.allocate(h.f);edgeBox.allocate(h.h);contactStats.allocate(1);
   radius=h.dt;muS=h.gravity;muK=h.drag;checkEvery=h.passes!=0;contactReady=true;
   capacity=h.materials;
   if(capacity){
     const size_t queries=size_t(init.n)+h.n;
     require(queries<=UINT32_MAX&&capacity<UINT32_MAX-2,"Contact workspace representation overflow");
     queryCounts.allocate(queries);queryOffsets.allocate(queries+1);lastLevel.allocate(init.n);
     levelOffsets.allocate(size_t(capacity)+2);levelOrder.allocate(capacity);levelCursor.allocate(size_t(capacity)+1);
     contactPairs.allocate(capacity);contactRows.allocate(capacity);contactPlan.allocate(1);
#ifdef __CUDACC__
     int device=0,support=0,sm=0,blocks=0;check(cudaGetDevice(&device));check(cudaDeviceGetAttribute(&support,cudaDevAttrCooperativeLaunch,device));
     if(support){check(cudaDeviceGetAttribute(&sm,cudaDevAttrMultiProcessorCount,device));check(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&blocks,kApplyLayers,128,0));cooperativeBlocks=sm*blocks;}
#endif
   }
 }
 void resetContact(){if(contactReady){ContactStats c{};contactStats.upload(&c);}}
 void solveContact(double dt){
   if(!contactReady)return;
   ContactScene c{p.data,prev.data,inv.data,init.n,U(contactEdges.n),U(triTree.n),U(edgeTree.n),contactEdges.data,edgeOrder.data,triTree.data,edgeTree.data,pointBox.data,triBox.data,edgeBox.data,radius,muS,muK,dt,contactStats.data};
   ContactWorkspace w{U(queryCounts.n),capacity,queryCounts.data,queryOffsets.data,contactPairs.data,contactRows.data,lastLevel.data,levelOffsets.data,levelOrder.data,levelCursor.data,contactPlan.data};
#ifdef __CUDACC__
   kContactPoints<<<(c.n+127)/128,128>>>(c);
   for(int d=int(depth);d>=0;d--){kContactBounds<<<(c.triNodes+127)/128,128>>>(c,U(d),false);kContactBounds<<<(c.edgeNodes+127)/128,128>>>(c,U(d),true);}
   if(capacity&&cooperativeBlocks>0){
     kCountPairs<<<(w.queries+127)/128,128>>>(c,w);kPrefix<<<1,1>>>(w);kEmitPairs<<<(w.queries+127)/128,128>>>(c,w);kLayers<<<1,1>>>(c,w);
     void* args[]={&c,&w};check(cudaLaunchCooperativeKernel(reinterpret_cast<void*>(kApplyLayers),cooperativeBlocks,128,args,0,nullptr));
   }else kOrderedSelf<<<1,1>>>(c);
#else
   for(U i=0;i<c.n;i++)pointBounds(c,i);
   // Preorder children follow their parent: a reverse traversal refits
   // the identical leaves and full conservative subtree boxes.
   for(int i=int(c.triNodes)-1;i>=0;i--)treeBounds(c,c.triTree,c.triangles,U(i),c.triTree[i].depth);
   for(int i=int(c.edgeNodes)-1;i>=0;i--)treeBounds(c,c.edgeTree,c.edgeBounds,U(i),c.edgeTree[i].depth);
   if(capacity){
     for(U i=0;i<w.queries;i++)w.counts[i]=queryPairs(c,i,nullptr);prefix(w);
     if(w.plan->overflow)orderedSelf(c);else{
       for(U i=0;i<w.queries;i++)queryPairs(c,i,w.pairs+w.offsets[i]);dependencyLayers(c,w);
       for(U level=1;level<=w.plan->levels;level++)for(U i=w.levelOffsets[level];i<w.levelOffsets[level+1];i++)applyOneContact(c,w,w.levelOrder[i]);
       reduceOrdered(c,w);
     }
   }else orderedSelf(c);
#endif
 }
 Reply directContact(Header h){
   require(ready&&contactReady&&!pending&&h.dt>0&&isFinite(h.dt),"Invalid contact request");
   p.copy(acceptedP);prev.copy(acceptedPrev);q.copy(acceptedQ);resetContact();
   auto begin=std::chrono::steady_clock::now();solveContact(h.dt);
#ifdef __CUDACC__
   check(cudaGetLastError());check(cudaDeviceSynchronize());
#endif
   ContactStats row{};contactStats.download(&row);pending=true;priorCandidate=prior;
   double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-begin).count();
   return {MAGIC,0,
#ifdef __CUDACC__
 2,
#else
 0,
#endif
 init.n,init.f,row.vertexFace,row.edgeEdge,row.uncertain,row.normalImpulseNs,row.maxCorrectionM,ms,ms};
 }
 void setup(Header h){
   require(!ready&&h.n&&h.f&&h.materials&&h.incidents,"Invalid initial topology");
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
   p.allocate(h.n);prev.allocate(h.n);predicted.allocate(h.n);old.allocate(h.n);direction.allocate(h.n);diag.allocate(h.n);nodeEnergy.allocate(h.n);q.allocate(size_t(h.f)*3);fw.allocate(h.f);hw.allocate(h.h);ctl.allocate(1);ready=true;
 }
 Reply step(Header h){
   require(ready&&!pending&&h.dt>0&&isFinite(h.dt)&&h.passes>0&&isFinite(h.gravity)&&isFinite(h.drag)&&h.drag>=0&&isFinite(h.hingeViscosity)&&h.hingeViscosity>=0,"Invalid interval");
   auto started=std::chrono::steady_clock::now();p.copy(acceptedP);prev.copy(acceptedPrev);q.copy(acceptedQ);Control c{};ctl.upload(&c);resetContact();
   Scene s{init.n,init.f,init.h,faces.data,hinges.data,mat.data,offsets.data,incident.data,inv.data,p.data,prev.data,predicted.data,old.data,direction.data,q.data,diag.data,nodeEnergy.data,fw.data,hw.data,ctl.data,h.dt,h.gravity,h.drag,prior,h.hingeViscosity};
#ifdef __CUDACC__
   cudaEvent_t begin,end;check(cudaEventCreate(&begin));check(cudaEventCreate(&end));check(cudaEventRecord(begin));
#define LAUNCH(K,N) if(N)K<<<((N)+127)/128,128>>>(s)
   LAUNCH(kPredict,s.n);LAUNCH(kStartFace,s.f);LAUNCH(kStartHinge,s.h);
   for(U pass=0;pass<h.passes;pass++){
     LAUNCH(kFace,s.f);LAUNCH(kHinge,s.h);LAUNCH(kGather,s.n);kBegin<<<1,1>>>(s);
     // Device owns the acceptance/line state; subsequent inactive launches
     // do nothing. The numeric termination is exactly the JS loop's EPS.
     for(double step=.4;step>EPS;step*=.5){LAUNCH(kPropose,s.n);LAUNCH(kLineFace,s.f);LAUNCH(kLineHinge,s.h);kAccept<<<1,1>>>(s);}
     if(contactReady&&(checkEvery||pass==(h.passes-1)/2||pass==h.passes-1))solveContact(h.dt);
   }
   LAUNCH(kHistory,s.f);kFinal<<<1,1>>>(s);check(cudaGetLastError());check(cudaEventRecord(end));check(cudaEventSynchronize(end));float ms=0;check(cudaEventElapsedTime(&ms,begin,end));cudaEventDestroy(begin);cudaEventDestroy(end);
#else
   for(U i=0;i<s.n;i++)predict(s,i);for(U i=0;i<s.f;i++)initialFace(s,i);for(U i=0;i<s.h;i++)initialHinge(s,i);
   for(U pass=0;pass<h.passes&&!s.control->failure;pass++){
     for(U i=0;i<s.f;i++)evaluateFace(s,i,true);for(U i=0;i<s.h;i++)evaluateHinge(s,i,true);for(U i=0;i<s.n;i++)gather(s,i);beginLine(s);
     while(s.control->active){for(U i=0;i<s.n;i++)propose(s,i);for(U i=0;i<s.f;i++)evaluateFace(s,i,false);for(U i=0;i<s.h;i++)evaluateHinge(s,i,false);acceptLine(s);}
     if(contactReady&&(checkEvery||pass==(h.passes-1)/2||pass==h.passes-1))solveContact(h.dt);
   }
   if(!s.control->failure){for(U i=0;i<s.f;i++)history(s,i);finalEnergy(s);}
   double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();
#endif
   ctl.download(&c);
   if(!c.failure){pending=true;priorCandidate=h.dt;}
   return {MAGIC,c.failure,
#ifdef __CUDACC__
 2,
#else
 0,
#endif
 init.n,init.f,c.accepted,c.tries,0,c.newEnergy,c.tension,std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count(),double(ms)};
 }
 double priorCandidate=0;
 void candidate(const Reply&r){std::vector<Vec> a(init.n),b(init.n);std::vector<double> z(size_t(init.f)*3);p.download(a.data());prev.download(b.data());q.download(z.data());emit(&r,1);emit(a.data(),a.size());emit(b.data(),b.size());emit(z.data(),z.size());fflush(stdout);}
 void commit(){require(pending,"No physical candidate");acceptedP.copy(p);acceptedPrev.copy(prev);acceptedQ.copy(q);prior=priorCandidate;pending=false;}
};
int main(){
 try{
  Worker w;Header h{};
  while(fread(&h,sizeof(h),1,stdin)==1){
    require(h.magic==MAGIC,"Invalid protocol");
    if(h.op==1){w.setup(h);Reply r{MAGIC,0,
#ifdef __CUDACC__
 2,
#else
 0,
#endif
 h.n,h.f,0,0,0,0,0,0,0};emit(&r,1);fflush(stdout);}
    else if(h.op==2){Reply r=w.step(h);w.candidate(r);}
    else if(h.op==3){w.commit();}
    else if(h.op==4){require(w.pending,"No candidate");w.pending=false;}
    else if(h.op==5)break;
    else if(h.op==6)w.setupContact(h);
    else if(h.op==7){Reply r=w.directContact(h);w.candidate(r);}
    else throw std::runtime_error("Unsupported command");
  }
 }catch(const std::exception&e){fprintf(stderr,"%s\n",e.what());return 1;}
}
