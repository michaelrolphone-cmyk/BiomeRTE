// A sparse, mixed observation with partial tiles, both directions of
// cross-owner contact, repeated scalar collection, and truncated output.
#define main workerEntry
#include "../native/textile_gpu/solver.cpp"
#undef main

#ifndef __CUDACC__
static void hostTiles(OuterContactScene s){
 ContactReceipt r{};
 auto put=[&](OuterEntry e){
   if(e.invalid)r.invalid=1;
   if(e.force)r.force+=e.force;
   if(e.present)appendOuter(s,r,e.hit);
 };
 for(size_t index=0;index<size_t(s.n)*(s.roots+1);index++)put(outerReaction(s,index));
 auto ranks=[&](const U* rows,U type,U group){for(U i=0;i<s.n;i++)put(outerRank(rows,type,group,i));};
 for(U j=0;j<s.occupancyCount;j++)ranks(s.occupancyRanks+j*s.n,5,s.occupancyRoots[j]);
 for(auto body:{s.capsule,s.skin}){if(!validKinematic(*body))r.invalid=1;r.force+=body->force;}
 for(U j=0;j<s.capsuleGroups;j++)ranks(s.capsuleRanks+j*s.n,2,j);
 ranks(s.skinRanks,3,0);
 for(U j=0;j<s.owners;j++)if(j!=s.owner&&(s.touched[j*s.owners+s.owner]||s.touched[s.owner*s.owners+j])){
   U before=r.count;ranks(s.crossRanks+j*s.allN+s.ownerOffset,4,j);
   if(before==r.count)appendOuter(s,r,{4,j,UINT32_MAX,0});
 }
 if(!isFinite(r.force))r.invalid=1;
 *s.receipt=r;
}
#endif
static void observation(U capacity,bool invalid){
 constexpr U n=257,roots=7,stride=n+17;
 std::vector<double> rigid(n*roots,-1);
 std::vector<Support> supports(n);
 std::vector<U> occupancy(n*2,UINT32_MAX),capsules(n*3,UINT32_MAX),skin(n,UINT32_MAX),cross(stride*4,UINT32_MAX);
 U groups[]{2,6},touch[16]{};touch[1]=touch[6]=1;
 for(U i=0;i<n;i++){
   if(i%3==0)rigid[i]=i==0?1e14:double(i)/127;
   if(i%5==0)rigid[n*2+i]=.01;
   if(i%7==0)rigid[n*4+i]=0;
   if(i%13==0)supports[i].force=.03125;
   if(i%4==0)occupancy[n+i]=n-i;
   if(i%9==0)capsules[n*2+i]=i;
   if(i%17==0)skin[i]=n-i;
   if(i%6==0)cross[2*stride+9+i]=i;
 }
 if(invalid){supports[73].force=-1;rigid[100]=INFINITY;}
 KinematicStats cap{.75,.125,-1,3,0},body{.33,1,.5,7,0};
 ContactReceipt ref{},out{};
 std::vector<OuterHit> expected(capacity),got(capacity);
 OuterContactScene scene{n,roots,2,3,1,1,4,9,stride,rigid.data(),supports.data(),groups,occupancy.data(),
                         capsules.data(),&cap,skin.data(),&body,cross.data(),touch,expected.data(),capacity,&ref};
 gatherOuterContacts(scene);
#ifdef __CUDACC__
 Buffer<double> a;Buffer<Support> b;Buffer<U> c,d,e,f,g,h;Buffer<KinematicStats> j,k;
 Buffer<OuterHit> output;Buffer<ContactReceipt> result;
 auto load=[](auto& buffer,const auto* p,size_t size){buffer.allocate(size);buffer.upload(p);return buffer.data;};
 scene.rigid=load(a,rigid.data(),rigid.size());scene.support=load(b,supports.data(),n);
 scene.occupancyRoots=load(c,groups,2);scene.occupancyRanks=load(d,occupancy.data(),occupancy.size());
 scene.capsuleRanks=load(e,capsules.data(),capsules.size());scene.skinRanks=load(f,skin.data(),n);
 scene.crossRanks=load(g,cross.data(),cross.size());scene.touched=load(h,touch,16);
 scene.capsule=load(j,&cap,1);scene.skin=load(k,&body,1);
 output.allocate(capacity);result.allocate(1);scene.hits=output.data;scene.receipt=result.data;
 kOuterContacts<<<1,128,0,stream>>>(scene);check(cudaGetLastError());
 result.download(&out);if(capacity)output.download(got.data());
#else
 scene.hits=got.data();scene.receipt=&out;hostTiles(scene);
#endif
 require(ref.count>128&&ref.invalid==U(invalid)&&ref.force==out.force&&ref.count==out.count&&ref.invalid==out.invalid,"Outer contact scalar mismatch");
 if(capacity)require(!std::memcmp(expected.data(),got.data(),sizeof(OuterHit)*std::min(capacity,ref.count)),"Outer hit order mismatch");
}
static void sharedSkin(){
 Worker a,b;
 auto topology=std::make_shared<SkinTopology>();
 U faces[]{0,1,2};EdgeIds edges[]={{0,1},{1,2},{0,2}};
 topology->faces.allocate(3);topology->faces.upload(faces);topology->edges.allocate(3);topology->edges.upload(edges);
 topology->triTree.allocate(1);topology->edgeTree.allocate(5);
 auto pose=[&](double dz){
   auto g=std::make_shared<SkinGeometry>();g->topology=topology;
   Vec p[]={{0,0,0},{1,0,0},{0,1,0}};g->p.allocate(3);g->prev.allocate(3);g->prev.upload(p);
   for(auto& q:p)q.z+=dz;g->p.upload(p);return g;
 };
 a.skinGeometry=b.skinGeometry=pose(.125);
 a.skinProtocol=b.skinProtocol=true;a.beginOuterSkin(true);b.beginOuterSkin(true);
 require(a.updateOuterSkin(0,.5),"Initial skin tree failed");
 auto* sweep=&a.skinGeometry->sweep;size_t before=usedBytes;
 sweep->boundsReady=true;
 require(b.updateOuterSkin(0,.5)&&sweep==&b.skinGeometry->sweep&&sweep->boundsReady&&before==usedBytes,"Repeated skin tree or bounds work");
 require(a.updateOuterSkin(.5,1)&&!sweep->boundsReady,"Skin interval incorrectly reused");
 a.skinGeometry=pose(.25);
 require(a.updateOuterSkin(.5,1)&& &a.skinGeometry->sweep!=sweep,"Mutable revision shared cached geometry");
 Vec first[3],second[3];sweep->p.download(first);a.skinGeometry->sweep.p.download(second);
 require(first[0].z==.125&&second[0].z==.25,"Old skin pose overwritten");
}
static void projectedSearchSelection(){
  using Trial=NativeOuter::Trial;
  Trial start{{},.02,1.02,6,0};
  std::vector<double> steps;
  auto candidate=[&](double scale,U passes){require(passes==6,"Projected search changed iteration work");steps.push_back(scale);return Trial{{},scale==.5?.008:-.001,1,passes,0};};
  auto report=NativeOuter::projectedSearch(start,1.,candidate,[](double,double,double){});
  require(steps.size()==2&&steps[0]==.5&&steps[1]==.25&&report.gain==-.001,"Projected search missed accepted physical trial");
  steps.clear();
  report=NativeOuter::projectedSearch(start,1.,[&](double scale,U passes){steps.push_back(scale);return Trial{{},.03,1,passes,0};},[](double,double,double){});
  require(steps.size()==1&&report.gain==start.gain,"Worse projection must not be selected");
  steps.clear();
  report=NativeOuter::projectedSearch(start,1.,[&](double scale,U passes){steps.push_back(scale);return Trial{{},start.gain-1e-15,1,passes,0};},[](double,double,double){});
  require(steps.size()==1&&report.gain>0,"Roundoff stagnation must remain rejected");
}
int main(){
 projectedSearchSelection();
#ifdef __CUDACC__
 check(cudaStreamCreate(&stream));
#endif
 for(U capacity:{0u,17u,2000u})for(bool invalid:{false,true})observation(capacity,invalid);
 sharedSkin();require(!usedBytes,"Residual test device allocation");
#ifdef __CUDACC__
 check(cudaStreamDestroy(stream));
#endif
 std::puts("Outer observation and shared skin subinterval match");
}
