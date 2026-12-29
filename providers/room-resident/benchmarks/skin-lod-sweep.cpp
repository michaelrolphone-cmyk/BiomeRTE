// One real portable-CPU moving-skin CCD projection on controlled surfaces.
// This does not run a constitutive solve, accept a time step or draw a frame.
#include <ctime>
#define main residentWorkerMain
#include "../native/textile_gpu/solver.cpp"
#undef main

namespace {
constexpr double span=.384;
struct Grid {
 std::vector<Vec> p,previous;
 std::vector<U> faces;
 std::vector<EdgeIds> edges;
 Grid(U n,bool body,bool far){
   const double width=body?span:n*.016;
   const double base=(span-width)/2;
   for(U j=0;j<=n;j++)for(U i=0;i<=n;i++){
     const U v=U(p.size());
     const double x=base+i*width/n+(far?span:0),y=base+j*width/n;
     if(body){
       const double z=.0008*std::cos(4*PI*x/span)*std::cos(4*PI*y/span);
       previous.push_back({x,y,z-.002});p.push_back({x,y,z+.001});
     }else{
       previous.push_back({x,y,.001});p.push_back({x+.0003,y+.0001,.0005});
     }
     if(i)edges.push_back({v-1,v});
     if(j)edges.push_back({v-n-1,v});
     if(i&&j){
       edges.push_back({v-n-2,v});
       faces.insert(faces.end(),{v-n-2,v-n-1,v,v-n-2,v,v-1});
     }
   }
 }
};
template<class T> void load(Buffer<T>& b,const std::vector<T>& xs){
 b.allocate(xs.size());b.upload(xs.data());
}
static void setup(Worker& w,const Grid& patch,const Grid& skin){
 w.init.n=U(patch.p.size());w.radius=.0005;w.muS=.15;w.muK=.08;
 load(w.p,patch.p);load(w.prev,patch.previous);load(w.contactEdges,patch.edges);
 w.inv.allocate(w.init.n);
 std::fill_n(w.inv.data,w.init.n,1/(.16*.016*.016));
 w.pointBox.allocate(w.init.n);
 w.skinRanks.allocate(w.init.n);w.skinStats.allocate(1);
 // Keep the cloth's own broad-phase order identical in both experiments.
 SkinTreeBuild trees;
 for(bool triangle:{true,false}){
   const U count=U(triangle?patch.faces.size()/3:patch.edges.size());
   require(trees.build(w.p.data,w.prev.data,patch.faces.data(),patch.edges.data(),triangle,count),"Cloth tree failed");
   auto& dest=triangle?w.triTree:w.edgeTree;
   dest.allocate(trees.nodes.n);dest.upload(trees.nodes.data);
   (triangle?w.triBox:w.edgeBox).allocate(trees.nodes.n);
 }
 w.skinGeometry=std::make_shared<SkinGeometry>();
 auto& g=*w.skinGeometry;
 g.topology=std::make_shared<SkinTopology>();
 auto& t=*g.topology;
 load(g.p,skin.p);load(g.prev,skin.previous);
 load(t.faces,skin.faces);load(t.edges,skin.edges);
 // The test always uses an interpolated subinterval. Its trees are built
 // from actual endpoints by updateOuterSkin, never the full pose buffers.
 t.triTree.allocate(2*skin.faces.size()/3-1);
 t.edgeTree.allocate(2*skin.edges.size()-1);
 w.skinProtocol=true;w.beginOuterSkin(true);
}
void run(U cells,U patchCells,bool far,U repeats){
 const Grid skin(cells,true,false),cloth(patchCells,false,far);
 Worker w;setup(w,cloth,skin);
 std::printf("{\"bodyCells\":%u,\"clothCells\":%u,\"separated\":%s,\"lod\":%s,\"warm\":[",
   cells,patchCells,far?"true":"false",demandSkinEnabled()?"true":"false");
 for(U i=0;i<=repeats;i++){
   w.p.upload(cloth.p.data());
   *w.skinStats.data={};std::fill_n(w.skinRanks.data,w.init.n,UINT32_MAX);
   // Each sample starts a distinct immutable sweep at the same pose. Do
   // not time a cache hit, cold allocation, input construction or output.
   w.skinGeometry->sweep.valid=false;
   skinLod={};
   const auto cpu=std::clock();
   const auto started=HostScope::Clock::now();
   require(w.updateOuterSkin(.125,.875),"Body interpolation failed");
   const auto prepared=HostScope::Clock::now();
   w.solveSkin(1./120);
   const auto finished=HostScope::Clock::now();
   const auto elapsed=std::clock()-cpu;
   require(skinLod.sweeps==1&&skinLod.inputs==skin.faces.size()/3+skin.edges.size(),"Invalid skin profile");
   if(!i)continue;
   auto ms=[](auto end,auto start){return std::chrono::duration<double,std::milli>(end-start).count();};
   std::printf("%s[%.6f,%.6f,%.6f,%.6f]",i==1?"":",",ms(prepared,started),ms(finished,prepared),ms(finished,started),1000.*elapsed/CLOCKS_PER_SEC);
 }
 const auto& s=*w.skinStats.data;
 require(far?(!s.sequence&&!s.force):(s.sequence&&s.force>0),"Unexpected contact outcome");
 std::printf("],\"inputs\":%llu,\"leaves\":%llu,\"partitions\":%llu,\"forceN\":%.17g,\"workJ\":%.17g,\"signedWorkJ\":%.17g,\"contacts\":%u,\"points\":[",
   (unsigned long long)skinLod.inputs,(unsigned long long)skinLod.leaves,(unsigned long long)skinLod.partitions,
   s.force,s.work,s.signedWork,s.sequence);
 for(U i=0;i<w.init.n;i++){
   const Vec v=w.p.data[i];
   std::printf("%s[%.17g,%.17g,%.17g,%u]",i?",":"",v.x,v.y,v.z,w.skinRanks.data[i]);
 }
 std::puts("]}");
}
}
#ifndef SKIN_GRID_LIBRARY
int main(){
 hostProfile=true;
 for(U n:{6u,12u,24u,48u,96u}){
   run(n,3,true,5);
   for(U patch:{3u,12u,24u})run(n,patch,false,5);
 }
 return 0;
}
#endif
