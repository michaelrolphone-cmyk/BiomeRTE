// The portable worker and the same count/emit helpers used on CUDA.
// An unbuffered ordered sweep is the comparison oracle on every update.
#define main workerMain
#include "../native/textile_gpu/solver.cpp"
#undef main
#include <cassert>

struct Cloth {
 std::vector<Vec> p,prev;
 std::vector<Face> faces;
 std::vector<EdgeIds> edges;
 std::vector<U> order;
 std::vector<double> inv;
 std::vector<ContactNode> triangles,segments;
 std::vector<Bounds> points,tbox,ebox;
 ContactStats result{};
 void tree(std::vector<ContactNode>& dst,U i,U end,U depth,bool edge){
   U here=dst.size();dst.emplace_back();
   if(end-i==1){
     if(edge)dst[here]={{edges[i].a,edges[i].b,0},2,here+1,i,depth,1};
     else dst[here]={{3*i,3*i+1,3*i+2},3,here+1,i,depth,1};
   }else{
     U mid=(i+end)/2;
     tree(dst,i,mid,depth+1,edge);tree(dst,mid,end,depth+1,edge);
     dst[here]={{},0,U(dst.size()),end-1,depth,0};
   }
 }
 Cloth(U n,bool tiled=false){
   for(U i=0;i<n;i++){
     double x=tiled?double(i/32):0,y=.0008*i;
     U k=3*i;faces.push_back({{k,k+1,k+2}});
     for(Vec a:{Vec{x,y,0},Vec{x+.012,y,0},Vec{x,y,.012}}){
       U j=p.size();
       p.push_back(a);prev.push_back(a+Vec{0,.0001,0});
       edges.push_back({j,k+(j+1)%3});order.push_back(j);inv.push_back(j%11?1.:0.);
     }
   }
   tree(triangles,0,n,0,false);tree(segments,0,edges.size(),0,true);
   points.resize(p.size());tbox.resize(triangles.size());ebox.resize(segments.size());
 }
 ContactScene refit(){
   ContactScene c{p.data(),prev.data(),inv.data(),U(p.size()),U(edges.size()),U(triangles.size()),U(segments.size()),
     edges.data(),order.data(),triangles.data(),segments.data(),points.data(),tbox.data(),ebox.data(),
     .0005,.6,.2,1./240,&result};
   for(U i=0;i<c.n;i++)pointBounds(c,i);
   for(U i=c.triNodes;i-->0;)treeBounds(c,c.triTree,c.triangles,i,c.triTree[i].depth);
   for(U i=c.edgeNodes;i-->0;)treeBounds(c,c.edgeTree,c.edgeBounds,i,c.edgeTree[i].depth);
   return c;
 }
};

static void checkSelf(U capacity,bool complete){
 Cloth a(10);auto original=a;
 SelfNeighborhood cache;cache.configure(a.p.size(),a.p.size()+a.edges.size(),capacity);
 if(capacity>=160)assert(cache.leaves.n==capacity);
 const auto allocated=usedBytes;
 for(U step=0;step<12;step++){
   a=original;
   if(step==1||step==2)a.p[5].y-=.0004; // covered change, new possible pairs
   if(step==2)a.prev[8].y+=.0002;          // old time-zero planes are no longer valid
   if(step==3)a.p[6].z+=.05;               // escaped point
   if(step>=5)for(U i=0;i<a.p.size();i++)a.p[i].x+=.0002*((i+step)%8);
   auto b=a;
   auto c=a.refit();auto d=b.refit();
   if(complete){
     if(step==1||step==2)assert(cache.covered(c));
     if(step==0||step==3)assert(!cache.covered(c));
   }
   cache.project(c);orderedSelf(d);
   assert(cache.valid==complete);
   assert(!std::memcmp(a.p.data(),b.p.data(),a.p.size()*sizeof(Vec)));
   assert(!std::memcmp(&a.result,&b.result,sizeof(ContactStats)));
   assert(allocated==usedBytes);
 }
}

static void checkCapsules(){
 Cloth a(75,true);a.refit();
 CapsuleInput shapes[]={
   {{0,.001,0},{.015,.003,0},{0,-.002,0},{.015,-.002,0},.002,{{-.02,-.02,-.02},{.03,.02,.02}},0,1},
   {{0,0,0},{0,0,0},{0,0,0},{0,0,0},.001,{{-1,-1,-1},{3,3,3}},0,1},
   {{2,.055,0},{2,.055,0},{2,.056,0},{2,.056,0},.002,{{1.9,.04,-.05},{2.1,.06,.05}},1,0},
   {{0,.003,0},{0,.004,.012},{0,.002,0},{0,.003,.012},.002,{{-.02,-.02,-.02},{.03,.02,.02}},0,0}
 };
 U admitted[]{1,0,1,1};
 auto b=a;
 std::vector<U> ranks(2*a.p.size(),UINT32_MAX),other=ranks;
 KinematicStats report{},control{};
 CapsuleScene s{a.p.data(),a.prev.data(),a.inv.data(),U(a.p.size()),U(a.faces.size()),U(a.edges.size()),2,4,
    a.faces.data(),a.edges.data(),shapes,a.points.data(),ranks.data(),&report,.0005,.6,.2,1./240,admitted};
 auto ref=s;ref.p=b.p.data();ref.ranks=other.data();ref.result=&control;
 CapsuleTiles f,e;
 f.freeze(a.tbox.data(),a.tbox.size(),s.faces,[&](U i){return capsulePrimitiveBounds(s,i);});
 e.freeze(a.ebox.data(),a.ebox.size(),s.edges,[&](U i){return capsulePrimitiveBounds(s,s.faces+i);});
 assert(f.boxes&&e.boxes);
 const U primitives=s.faces+s.edges;
 for(U j=0;j<s.count;j++)for(U t=0;t<primitives;t+=128){
   U masks[8]{};
   for(U k=0;k<128&&k+t<primitives;k++){
     U n=capsuleQuery(s,j*primitives+t+k);
     if(n)masks[k/32]|=1u<<(k%32);
     if(n==2)masks[4+k/32]|=1u<<(k%32);
   }
   for(U k=0;k<128;k++){
     U n=capsuleCachedCount(masks,k);
     if(k+t>=primitives){assert(!n);continue;}
     CapsuleCandidate rows[2]{};
     if(n)capsuleEmit(s.faces,j,t+k,n,rows);
     const bool sphere=capsuleSphere(shapes[j]),face=t+k<s.faces;
     bool hit=admitted[j]&&(face||!sphere)&&overlap(face?f.boxes[t+k]:e.boxes[t+k-s.faces],shapes[j].bounds);
     assert(n==(hit?face&&!sphere?2:1:0));
     for(U i=0;i<n;i++){
       assert(rows[i].kind==(face?i:2)&&rows[i].shape==j);
       assert(rows[i].primitive==(face?t+k:t+k-s.faces));
     }
   }
 }
 projectKinematicCapsules(s,f,e);projectKinematicCapsules(ref);
 assert(!std::memcmp(a.p.data(),b.p.data(),a.p.size()*sizeof(Vec)));
 assert(!std::memcmp(&report,&control,sizeof(report))&&report.force>0&&ranks==other);
}
int main(){
 checkSelf(0,false);checkSelf(1,false);
 checkSelf(160,false); // Allocated, but the complete padded list overflows.
 checkSelf(16*60,true);
 checkCapsules();assert(!usedBytes);
}
