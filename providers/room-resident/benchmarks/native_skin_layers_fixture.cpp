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
 kContactPoints<<<(c.n+127)/128,128,0,stream>>>(c);for(int d=c.triNodes>5?6:2;d>=0;d--){kContactBounds<<<1,128,0,stream>>>(c,U(d),false);kContactBounds<<<1,32,0,stream>>>(c,U(d),true);}
#else
 for(U i=0;i<c.n;i++)pointBounds(c,i);
 for(int i=int(c.triNodes)-1;i>=0;i--)treeBounds(c,c.triTree,c.triangles,U(i),c.triTree[i].depth);
 for(int i=int(c.edgeNodes)-1;i>=0;i--)treeBounds(c,c.edgeTree,c.edgeBounds,U(i),c.edgeTree[i].depth);
#endif
}
#if !defined(__CUDACC__) && !defined(BIOME_METAL)
// Drive the shared graph construction in a different order from both the
// serial oracle and the CUDA launch. This catches missing predecessor edges
// and publication accidentally keyed to execution order.
static void portableSkinGraph(SkinContactScene s,SkinWorkspace w){
 U count=0,tile=0;
 for(U i=0;i<w.queries;i++){
   U first=0;tile+=skinQuery(s,i,nullptr,&first);w.counts[i]=first;
   w.offsets[i]=tile;
   if(i%128==127||i+1==w.queries){count+=tile;w.offsets[i]=count;tile=0;}
 }
 U total=count;ContactStats result{};
 *w.plan=SkinPlan{total,0,U(total>w.capacity),0};
 for(U start=0;start<total;){
   count=std::min(total-start,w.capacity);
   std::fill_n(w.last,s.cloth.n,UINT32_MAX);
   for(U i=0;i<w.queries;i++)skinEmitTile(s,w,i,start);
   for(U i=0;i<count;i++)w.levelOffsets[i]=w.levelOrder[i]=w.levelCursor[i]=UINT32_MAX;
   for(U parity=0;parity<2;parity++)for(U i=parity;i<count;i+=2)skinConnect(s,w,i);
   std::vector<U> ready;
   for(U i=0;i<count;i++)if(w.pairs[i].level){
     w.rows[i].vertexFace=skinPredecessors(s,w,i);
     if(!w.rows[i].vertexFace)ready.push_back(i);
   }
   std::fill_n(w.last,s.cloth.n,UINT32_MAX);
   U visited=0;
   while(!ready.empty()){
     U i=ready.back();ready.pop_back();w.plan->levels++;
     skinProjectRun(s,w,i);visited+=w.pairs[i].level-i;
     for(U j=0;j<3;j++){
       U key=*skinSuccessor(w,3*i+j);
       if(key!=UINT32_MAX&&!--w.rows[key/3].vertexFace)ready.push_back(key/3);
     }
   }
   require(visited==count,"Incomplete skin dependency graph");
   for(U i=0;i<count;i++){
     publishSkin(s,w.pairs[i].ids,skinNewTouches(w,i));
     result.normalImpulseNs+=w.rows[i].normalImpulseNs;
     result.workBoundJ+=w.rows[i].workBoundJ;
     result.signedWorkJ+=w.rows[i].signedWorkJ;
   }
   start+=count;
 }
 s.result->force+=result.normalImpulseNs/s.cloth.dt;
 s.result->work+=result.workBoundJ;
 s.result->signedWork+=result.signedWorkJ;
}
#endif
#ifdef __CUDACC__
__global__ void kWindingReference(SkinContactScene s,double* sums){
 Vec point=s.cloth.p[0];
 if(!threadIdx.x)sums[0]=skinWindingSum(s,point,.5,false);
 sums[threadIdx.x+1]=skinWindingSum(s,point,.5,true);
}
#endif
#ifndef BIOME_METAL
// Nine oriented tetrahedra require a full warp and a partial tail.
// Interior cloth points encounter the inward-facing side of the bottom
// triangle, so deciding the signed correction really needs the winding.
static void signedWinding(){
 std::vector<Vec> skin;std::vector<U> faces;
 for(U i=0;i<9;i++){
   double x=2*i;
   for(Vec p:{Vec{x,0,0},Vec{x+1,0,0},Vec{x,1,0},Vec{x,0,1}})skin.push_back(p);
   for(U id:{0,2,1,0,1,3,0,3,2,1,2,3})faces.push_back(4*i+id);
 }
 constexpr U n=9,body=36,nodes=71;
 Vec p[n]{};double mass[n]{};U empty[n]{};
 for(U j=0;j<n;j++){p[j]={2*j+.2,.2,.01};mass[j]=1;empty[j]=UINT32_MAX;}
 Buffer<Vec> points,previous,v;Buffer<U> face,ranks;Buffer<double> inv;
 Buffer<Bounds> boxes,bodyBoxes,treeBoxes;Buffer<KinematicStats> stats;
 points.allocate(n);previous.allocate(n);v.allocate(body);face.allocate(faces.size());ranks.allocate(n);inv.allocate(n);
 boxes.allocate(n);bodyBoxes.allocate(body);treeBoxes.allocate(nodes);stats.allocate(1);
 points.upload(p);previous.upload(p);v.upload(skin.data());face.upload(faces.data());inv.upload(mass);
 SkinTreeBuild tree;
 require(tree.build(v.data,v.data,face.data,nullptr,true,body),"Signed tree build failed");
 ContactScene cloth{},surface{};
 cloth.p=points.data;cloth.prev=previous.data;cloth.inv=inv.data;cloth.n=n;cloth.points=boxes.data;cloth.radius=.02;cloth.dt=1./240;
 surface.p=v.data;surface.prev=v.data;surface.n=body;surface.triTree=tree.nodes.data;surface.triangles=treeBoxes.data;surface.triNodes=nodes;surface.points=bodyBoxes.data;
 SkinContactScene s{cloth,surface,nullptr,nullptr,face.data,body,true,true,ranks.data,stats.data};
#ifdef __CUDACC__
 Buffer<double> sums;sums.allocate(33);double result[33];
 kWindingReference<<<1,32,0,stream>>>(s,sums.data);sums.download(result);
 for(U i=1;i<33;i++)require(result[i]==result[0],"Winding changed authored sum order");
#else
 require(insideSkin(s,p[0],.5),"Wrong oriented tetrahedron winding");
#endif
 Vec oracle[n];U order[n];KinematicStats baseline{};
 for(U capacity:{0u,2u,32u}){
   KinematicStats zero{};stats.upload(&zero);points.upload(p);ranks.upload(empty);
   refitFixture(cloth);refitFixture(surface);
   if(!capacity){
#ifdef __CUDACC__
     kSkin<<<1,1,0,stream>>>(s);
#else
     orderedSkin(s);
#endif
     points.download(oracle);ranks.download(order);stats.download(&baseline);
     require(oracle[0].z<0&&baseline.sequence==n&&baseline.force>0,"No signed winding correction");
   }else{
     Worker worker;worker.init.n=n;worker.capacity=capacity;worker.prepareSkinWorkspace(body);
     require(worker.skinCapacity==capacity,"Missing signed workspace");
#ifdef __CUDACC__
     runSkinParallel(s,worker.skinWorkspace(),worker.skinCooperativeBlocks);
#else
     portableSkinGraph(s,worker.skinWorkspace());
#endif
     Vec x[n];U rank[n];KinematicStats observed{};
     points.download(x);ranks.download(rank);stats.download(&observed);
     require(!memcmp(x,oracle,sizeof(x))&&!memcmp(rank,order,sizeof(rank))&&observed.force==baseline.force&&
       observed.sequence==baseline.sequence&&observed.work==baseline.work&&observed.signedWork==baseline.signedWork,"Signed winding projection mismatch");
   }
 }
}
#endif
int main(){
#ifdef BIOME_METAL
 @autoreleasepool{
#endif
#ifdef __CUDACC__
 check(cudaStreamCreate(&stream));
#endif
#ifndef BIOME_METAL
 signedWinding();
#endif
 Vec a[]={{.002,.002,-.0002},{.018,.002,-.0002},{.002,.018,-.0002}},old[]={{.002,.002,.0015},{.018,.002,.0015},{.002,.018,.0015}};
 Vec b[]={{0,0,0},{.02,0,0},{0,.02,0}},prior[]={{-.0002,0,-.0004},{.0198,0,-.0004},{-.0002,.02,-.0004}};Triangle A(a,old,false),B(b,prior,true);Buffer<KinematicStats> stats;stats.allocate(1);
 auto run=[&](U capacity,bool expectOverflow,U repeats=1,U extra=0){
   A.reset();B.reset();KinematicStats empty{};stats.upload(&empty);
   auto ac=A.scene(false),bc=B.scene(true);
   // Extra remote skin points exercise empty queries across many tiles,
   // without manufacturing a long shared-vertex chain.
   Buffer<Vec> farP,farPrev;Buffer<Bounds> farBounds;
   if(extra){
     bc.n+=extra;
     std::vector<Vec> points(bc.n,{10,10,10});farP.allocate(bc.n);farPrev.allocate(bc.n);farBounds.allocate(bc.n);
     std::copy_n(b,3,points.data());farP.upload(points.data());
     std::copy_n(prior,3,points.data());farPrev.upload(points.data());
     bc.p=farP.data;bc.prev=farPrev.data;bc.points=farBounds.data;
   }
   refitFixture(ac);refitFixture(bc);
   Buffer<EdgeIds> expanded;
   if(repeats>1){
     std::vector<EdgeIds> edges;
     for(U j=0;j<repeats;j++)for(U i=0;i<3;i++)edges.push_back({i,(i+1)%3});
     expanded.allocate(edges.size());expanded.upload(edges.data());ac.edge=expanded.data;ac.edges=U(edges.size());
   }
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
     const U queries=ac.n+ac.edges+bc.n;
     Buffer<U> counts,offsets,last,levels,order,cursor;Buffer<SkinPair> pairs;Buffer<SkinPlan> plan;Buffer<ContactStats> rows;
     counts.allocate(queries);offsets.allocate(queries+1);last.allocate(3);levels.allocate(capacity+2);order.allocate(capacity);cursor.allocate(capacity+1);pairs.allocate(capacity);plan.allocate(1);rows.allocate(capacity);
     SkinWorkspace w{queries,capacity,counts.data,offsets.data,pairs.data,rows.data,last.data,levels.data,order.data,cursor.data,plan.data};
#ifdef BIOME_METAL
     metalRuntime().skinLayers(s,w);
#elif defined(__CUDACC__)
     int blocks=skinProjectionBlocks(capacity);
     runSkinParallel(s,w,blocks);
#else
     portableSkinGraph(s,w);
#endif
     SkinPlan proof{};plan.download(&proof);
     require(bool(proof.overflow)==expectOverflow,"Incorrect actual skin workspace overflow");
#ifdef BIOME_METAL
     if(!expectOverflow)
#endif
     require(proof.count>1&&proof.levels>0,"No actual skin layer");
   }
   Result r{};A.p.download(r.a);B.p.download(r.b);A.ranks.download(r.ranks);stats.download(&r.stats);return r;
 };
 auto serial=run(0,false),parallel=run(128,false),overflow=run(1,true);
 require(serial.stats.sequence>0&&serial.stats.force>0,"No actual skin contact");
 auto exact=[](const Result&a,const Result&b){return !memcmp(a.a,b.a,sizeof(a.a))&&!memcmp(a.b,b.b,sizeof(a.b))&&!memcmp(a.ranks,b.ranks,sizeof(a.ranks))&&a.stats.sequence==b.stats.sequence&&a.stats.force==b.stats.force&&a.stats.work==b.stats.work&&a.stats.signedWork==b.stats.signedWork;};
 require(exact(serial,parallel)&&exact(serial,overflow),"Skin geometry, ordered ranks or reactions differ");
 // End on a partial tile, exactly on a tile and beyond 128 tiles.
 for(U repeats:{41u,126u,127u}){
   U extra=repeats==127?16384:0;
   auto reference=run(0,false,repeats,extra),wide=run(12*repeats+16,false,repeats,extra),small=run(17,true,repeats,extra);
   require(exact(reference,wide)&&exact(reference,small),"Tiled skin graph or overflow differs");
 }
 printf("{\"actualTouchRanks\":%u,\"forceN\":%.17g,\"workJ\":%.17g,\"signedWorkJ\":%.17g,\"serialLayerOverflowExact\":true}\n",serial.stats.sequence,serial.stats.force,serial.stats.work,serial.stats.signedWork);
#ifdef BIOME_METAL
 }
#endif
}
