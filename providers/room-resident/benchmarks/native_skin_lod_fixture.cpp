// Portable CPU contact microbenchmark. No private geometry or simulated
// frame-rate claim. Exercise actual subinterval setup, both CCD directions,
// repeated sweeps by a moving cloth patch and a second, distant article.
#define main residentWorkerMain
#include "../native/textile_gpu/solver.cpp"
#undef main
static void cloth(Worker& w){
 w.init.n=3;w.radius=.001;w.muS=.15;w.muK=.08;
 w.p.allocate(3);w.prev.allocate(3);w.inv.allocate(3);
 w.pointBox.allocate(3);w.triBox.allocate(1);w.edgeBox.allocate(5);
 w.triTree.allocate(1);w.triTree.data[0]={{0,1,2},3,1,0,0,1};
 EdgeIds edges[]={{0,1},{1,2},{2,0}};
 ContactNode tree[]={{{},0,5,2,0,0},{{0,1},2,2,0,1,1},{{},0,5,2,1,0},{{1,2},2,4,1,2,1},{{2,0},2,5,2,2,1}};
 w.contactEdges.allocate(3);w.contactEdges.upload(edges);
 w.edgeTree.allocate(5);w.edgeTree.upload(tree);
 w.skinRanks.allocate(3);w.skinStats.allocate(1);w.skinProtocol=true;w.beginOuterSkin(true);
}
static void body(Worker& w,U width,U height){
 const U n=width*height;
 w.skinGeometry=std::make_shared<SkinGeometry>();
 auto& g=*w.skinGeometry;
 g.topology=std::make_shared<SkinTopology>();
 auto& t=*g.topology;
 g.p.allocate(3*n);g.prev.allocate(3*n);
 t.faces.allocate(3*n);t.edges.allocate(3*n);t.triTree.allocate(2*n-1);t.edgeTree.allocate(6*n-1);
 for(U i=0;i<n;i++)for(U j=0;j<3;j++){
   const U k=3*i+j;
   const double x=(i%width)*.01+(j==1?.009:0),y=(i/width)*.01+(j==2?.009:0);
   // Tied keys and a moving skin. Some hits are only mid-sweep.
   g.prev.data[k]={x,y,-.002};g.p.data[k]={x,y,.002};
   t.faces.data[k]=k;
   t.edges.data[k]={k,3*i+(j+1)%3};
 }
}
static void query(Worker& w,double x,double y,bool output){
 Vec offsets[]={{-.001,-.001,0},{.012,-.001,0},{-.001,.012,0}};
 for(U i=0;i<3;i++){
   w.prev.data[i]=Vec{x,y,.006}+offsets[i];
   w.p.data[i]=Vec{x+.001,y,-.005}+offsets[i];
   w.inv.data[i]=1;
   w.skinRanks.data[i]=UINT32_MAX;
 }
 *w.skinStats.data={};
 w.solveSkin(1./120);
 const auto& stats=*w.skinStats.data;
 if(output){
   for(U i=0;i<3;i++){
     const auto q=w.p.data[i];
     std::printf("%a %a %a %u ",q.x,q.y,q.z,w.skinRanks.data[i]);
   }
   std::printf("%a %a %a %u\n",stats.force,stats.work,stats.signedWork,stats.sequence);
 }
 if(x<0)require(!stats.sequence&&!stats.force,"Disjoint patch touched skin");
 else require(stats.sequence&&stats.force>0,"Missed swept contact");
}
static void exercise(U width,U height,U iterations){
 Worker w,other;cloth(w);cloth(other);body(w,width,height);other.skinGeometry=w.skinGeometry;
 const auto& sweep=w.skinGeometry->sweep;
 for(U j=0;j<=iterations;j++){
   if(j==1)skinLod={}; // warm allocation and first trajectory are excluded
   const double from=(j%2)*.125,to=.75+double(j%3)*.0625;
   require(w.updateOuterSkin(from,to),"Invalid first sweep");
   query(w,-.3,-.3,false);
   if(demandSkinEnabled()&&width>1)require(!sweep.tri.publishedLeaves&&!sweep.edge.publishedLeaves,"Disjoint body was refined");
   query(w,0,0,true);
   const auto first=sweep.tri.publishedLeaves+sweep.edge.publishedLeaves;
   require(other.updateOuterSkin(from,to),"Invalid shared sweep");
   query(other,(width-1)*.01,(height-1)*.01,true);
   if(demandSkinEnabled()&&width>=16)
     require(sweep.tri.publishedLeaves+sweep.edge.publishedLeaves>first,"Other article did not refine newly active patch");
   query(w,(width/2)*.01,(height/2)*.01,true);
   query(w,0,0,true);
 }
}
int main(){
 hostProfile=true;
 for(U size:{1u,3u,7u,16u,31u,65u})exercise(size,size,2);
 exercise(113,127,5);
 std::printf("{\"enabled\":%u,\"sweeps\":%llu,\"inputs\":%llu,\"leaves\":%llu,\"partitions\":%llu,\"prepareMs\":%.4f,\"solveMs\":%.4f}\n",
   unsigned(demandSkinEnabled()),(unsigned long long)skinLod.sweeps,(unsigned long long)skinLod.inputs,
   (unsigned long long)skinLod.leaves,(unsigned long long)skinLod.partitions,skinLod.prepareNs/1e6,skinLod.solveNs/1e6);
}
