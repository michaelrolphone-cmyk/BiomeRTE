// Same source fixture runs portable and actual Metal/CUDA. Multiple swept
// features share cloth nodes; exact ordered geometry, force, positive and
// signed work, sequence/ranks and overflow must all match the serial device.
#define main roomWorkerMain
#ifdef __OBJC__
#include "../native/textile_gpu/solver_metal.mm"
#else
#include "../native/textile_gpu/solver.cpp"
#endif
#undef main
struct Triangle {
 Buffer<Vec> p,prev;Buffer<double> inv;Buffer<ContactNode> tree,edgeTree;
 Buffer<EdgeIds> edges;Buffer<Bounds> points,bounds,edgeBounds;
 Buffer<U> ranks,faces,offsets,incident;
 Vec input[3],previous[3];
 Triangle(const Vec* x,const Vec* y,bool skin){
   std::copy_n(x,3,input);std::copy_n(y,3,previous);p.allocate(3);prev.allocate(3);inv.allocate(3);tree.allocate(1);edgeTree.allocate(5);edges.allocate(3);edgeBounds.allocate(5);
   points.allocate(3);bounds.allocate(1);ranks.allocate(3);faces.allocate(3);offsets.allocate(4);incident.allocate(3);
   double mass[]{skin?0.:1.,skin?0.:1.,skin?0.:1.};inv.upload(mass);ContactNode node{{0,1,2},3,1,0,0,1};tree.upload(&node);
   EdgeIds e[]={{0,1},{1,2},{0,2}};edges.upload(e);
   ContactNode en[]={{{0,1,0},2,5,0,0,0},{{0,1,0},2,2,0,1,1},{{1,2,0},2,5,1,1,0},{{1,2,0},2,4,1,2,1},{{0,2,0},2,5,2,2,1}};edgeTree.upload(en);
   U f[]={0,1,2},of[]={0,1,2,3},inc[]={0,0,0};faces.upload(f);offsets.upload(of);incident.upload(inc);reset();
 }
 void reset(){p.upload(input);prev.upload(previous);U empty[]{UINT32_MAX,UINT32_MAX,UINT32_MAX};ranks.upload(empty);}
 ContactScene scene(bool skin){
   ContactScene c{};c.p=p.data;c.prev=prev.data;c.inv=inv.data;c.n=3;c.triNodes=1;c.triTree=tree.data;c.points=points.data;c.triangles=bounds.data;
   c.edges=3;c.edgeNodes=5;c.edge=edges.data;c.edgeTree=edgeTree.data;c.edgeBounds=edgeBounds.data;c.radius=skin?0:.0005;c.muS=.3;c.muK=.2;c.dt=1./240.;return c;
 }
};
struct Result {Vec a[3],b[3];U ranks[3];KinematicStats stats;};
static void refitFixture(ContactScene c){
#ifdef BIOME_METAL
 metalRuntime().refit(c,2);
#elif defined(__CUDACC__)
 kContactPoints<<<1,32,0,stream>>>(c);for(int d=2;d>=0;d--){kContactBounds<<<1,32,0,stream>>>(c,U(d),false);kContactBounds<<<1,32,0,stream>>>(c,U(d),true);}
#else
 for(U i=0;i<c.n;i++)pointBounds(c,i);
 for(int i=int(c.triNodes)-1;i>=0;i--)treeBounds(c,c.triTree,c.triangles,U(i),c.triTree[i].depth);
 for(int i=int(c.edgeNodes)-1;i>=0;i--)treeBounds(c,c.edgeTree,c.edgeBounds,U(i),c.edgeTree[i].depth);
#endif
}
int main(){
#ifdef BIOME_METAL
 @autoreleasepool{
#endif
#ifdef __CUDACC__
 check(cudaStreamCreate(&stream));
#endif
 Vec a[]={{.002,.002,-.0002},{.018,.002,-.0002},{.002,.018,-.0002}},old[]={{.002,.002,.0015},{.018,.002,.0015},{.002,.018,.0015}};
 Vec b[]={{0,0,0},{.02,0,0},{0,.02,0}},prior[]={{-.0002,0,-.0004},{.0198,0,-.0004},{-.0002,.02,-.0004}};Triangle A(a,old,false),B(b,prior,true);Buffer<KinematicStats> stats;stats.allocate(1);
 auto run=[&](U capacity,bool expectOverflow){
   A.reset();B.reset();KinematicStats empty{};stats.upload(&empty);
   auto ac=A.scene(false),bc=B.scene(true);refitFixture(ac);refitFixture(bc);
   SkinContactScene s{ac,bc,B.offsets.data,B.incident.data,B.faces.data,1,false,true,A.ranks.data,stats.data};
   if(!capacity){
#ifdef BIOME_METAL
     metalRuntime().skin(s);
#elif defined(__CUDACC__)
     kSkin<<<1,1,0,stream>>>(s);
#else
     orderedSkin(s);
#endif
   }else{
     const U queries=9;
     Buffer<U> counts,offsets,last,levels,order,cursor;Buffer<SkinPair> pairs;Buffer<SkinPlan> plan;Buffer<ContactStats> rows;
     counts.allocate(queries);offsets.allocate(queries+1);last.allocate(3);levels.allocate(capacity+2);order.allocate(capacity);cursor.allocate(capacity+1);pairs.allocate(capacity);plan.allocate(1);rows.allocate(capacity);
     SkinWorkspace w{queries,capacity,counts.data,offsets.data,pairs.data,rows.data,last.data,levels.data,order.data,cursor.data,plan.data};
#ifdef BIOME_METAL
     metalRuntime().skinLayers(s,w);
#elif defined(__CUDACC__)
     kSkinCount<<<1,32,0,stream>>>(s,w);kSkinPrefix<<<1,1,0,stream>>>(w);kSkinEmit<<<1,32,0,stream>>>(s,w);kSkinLayers<<<1,1,0,stream>>>(s,w);kSkinApply<<<1,128,0,stream>>>(s,w);
#else
     for(U i=0;i<queries;i++)w.counts[i]=skinQuery(s,i,nullptr);skinPrefix(w);
     if(w.plan->overflow)orderedSkin(s);else{
       for(U i=0;i<queries;i++)skinQuery(s,i,w.pairs+w.offsets[i]);skinLayers(s,w);
       for(U l=1;l<=w.plan->levels;l++)for(U i=w.levelOffsets[l];i<w.levelOffsets[l+1];i++)applySkin(s,w,w.levelOrder[i]);orderedSkinRanks(s,w);
     }
#endif
     SkinPlan proof{};plan.download(&proof);
     require(bool(proof.overflow)==expectOverflow,"Incorrect actual skin workspace overflow");
     if(!expectOverflow)require(proof.count>1&&proof.levels>0,"No actual skin layer");
   }
   Result r{};A.p.download(r.a);B.p.download(r.b);A.ranks.download(r.ranks);stats.download(&r.stats);return r;
 };
 auto serial=run(0,false),parallel=run(128,false),overflow=run(1,true);
 require(serial.stats.sequence>0&&serial.stats.force>0,"No actual skin contact");
 auto exact=[](const Result&a,const Result&b){return !memcmp(a.a,b.a,sizeof(a.a))&&!memcmp(a.b,b.b,sizeof(a.b))&&!memcmp(a.ranks,b.ranks,sizeof(a.ranks))&&a.stats.sequence==b.stats.sequence&&a.stats.force==b.stats.force&&a.stats.work==b.stats.work&&a.stats.signedWork==b.stats.signedWork;};
 require(exact(serial,parallel)&&exact(serial,overflow),"Skin geometry, ordered ranks or reactions differ");
 printf("{\"actualTouchRanks\":%u,\"forceN\":%.17g,\"workJ\":%.17g,\"signedWorkJ\":%.17g,\"serialLayerOverflowExact\":true}\n",serial.stats.sequence,serial.stats.force,serial.stats.work,serial.stats.signedWork);
#ifdef BIOME_METAL
 }
#endif
}
