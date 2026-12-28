// Portable validation of the same leaf cache, conflict graph and narrow
// phases as CUDA, deliberately scheduling ready work in a different order.
#define main workerMain
#include "../native/textile_gpu/solver.cpp"
#undef main
#include <cassert>
#include <numeric>
#include <random>

struct Fold {
 std::vector<Vec> p,prev,ref;
 std::vector<double> inv,uv;
 std::vector<EdgeIds> edges;
 std::vector<U> order;
 std::vector<ContactNode> tri,edge;
 std::vector<Bounds> points,triangles,boxes;
 ContactStats report{};
 Fold(U layers,double dy){
   for(U j=0;j<layers;j++){
     U i=p.size();
     double z=(j%3)*.00002,y=dy+.00007*j;
     Vec f[]={{0,y,z},{.02,y,z},{0,y,.02+z}};
     for(U k=0;k<3;k++){
       Vec v=f[k];
       prev.push_back(v+Vec{.00002*(k+1),j%2?.00015:-.0001,0});
       p.push_back(v);inv.push_back((j+k)%7?1+j*.25:0);
       ref.push_back(v+Vec{0,j*.002,0});
       uv.push_back(v.x+j*.02);uv.push_back(v.z);
       edges.push_back({i+k,i+(k+1)%3});order.push_back(i+k);
     }
   }
   build(tri,0,layers,false,0);build(edge,0,edges.size(),true,0);
   points.resize(p.size());triangles.resize(tri.size());boxes.resize(edge.size());
   auto c=scene(false);
   for(U i=0;i<c.n;i++)pointBounds(c,i);
   for(int i=int(c.triNodes)-1;i>=0;i--)treeBounds(c,c.triTree,c.triangles,i,tri[i].depth);
   for(int i=int(c.edgeNodes)-1;i>=0;i--)treeBounds(c,c.edgeTree,c.edgeBounds,i,edge[i].depth);
 }
 void build(std::vector<ContactNode>& t,U lo,U hi,bool e,U d){
   U i=t.size();t.emplace_back();
   if(hi-lo==1){
     if(e)t[i]={{edges[lo].a,edges[lo].b,0},2,i+1,lo,d,1};
     else t[i]={{3*lo,3*lo+1,3*lo+2},3,i+1,lo,d,1};
   }else{
     U m=(lo+hi)/2;build(t,lo,m,e,d+1);build(t,m,hi,e,d+1);
     t[i]={{},0,U(t.size()),hi-1,d,0};
   }
 }
 ContactScene scene(bool charts){
   ContactScene c{p.data(),prev.data(),inv.data(),U(p.size()),U(edges.size()),U(tri.size()),U(edge.size()),
      edges.data(),order.data(),tri.data(),edge.data(),points.data(),triangles.data(),boxes.data(),
      .0005,.42,.23,1./240,&report};
   if(charts){c.faceCharts=false;c.uv=uv.data();c.reference=ref.data();}
   return c;
 }
};
struct Fixture {
 Fold a{23,0},b{8,.000135};
 std::vector<U> rankA,rankB;
 U clock=2,touched=0;
 BoundaryJoin join{{1,0},{2,0},1,1};
 Fixture():rankA(a.p.size(),UINT32_MAX),rankB(b.p.size(),UINT32_MAX){
   rankA[1]=0;rankB[2]=1;
   a.report.normalImpulseNs=.123;a.report.maxCorrectionM=.000003;
 }
 CrossContact contact(bool measure,bool chart){
   return {a.scene(chart),b.scene(chart),&join,1,rankA.data(),rankB.data(),&clock,&touched,true,chart,chart,measure};
 }
 void compare(const Fixture& other){
   assert(!memcmp(a.p.data(),other.a.p.data(),a.p.size()*sizeof(Vec)));
   assert(!memcmp(b.p.data(),other.b.p.data(),b.p.size()*sizeof(Vec)));
   assert(!memcmp(&a.report,&other.a.report,sizeof(ContactStats)));
   assert(rankA==other.rankA&&rankB==other.rankB&&clock==other.clock&&touched==other.touched);
 }
};

static U run(Fixture& input,U capacity,U mode,bool edges,bool chart){
 auto c=input.contact(mode==2,chart);bool cross=mode!=0;
 U queries=c.a.n+(edges||!cross?c.a.edges:0);
 std::vector<U> counts(queries),offsets(queries+1),last(c.a.n+c.b.n),l0(capacity+2),l1(capacity),l2(capacity+1);
 std::vector<ContactStats> rows(capacity);
 std::vector<ContactPair> self(capacity);std::vector<CrossPair> both(capacity);
 ContactPlan plan{};CrossPlan dual{};
 OrderedBatch w=cross?crossBatch(c,{queries,capacity,counts.data(),offsets.data(),both.data(),last.data(),l0.data(),l1.data(),l2.data(),&dual},rows.data()):
   selfBatch(c.a,{queries,capacity,counts.data(),offsets.data(),self.data(),rows.data(),last.data(),l0.data(),l1.data(),l2.data(),&plan});
 U total=0;
 for(U q=0;q<queries;q++){
   if(q%128==0)counts[q/128]=total;
   U got=orderedLeaves(w,q,false);
   U expected=cross?crossQuery(c,q,nullptr):queryPairs(c.a,q,nullptr);
   assert(got==expected);total+=got;offsets[q]=total-counts[q/128];
 }
 assert(total>128);
 std::mt19937 rng(343+capacity);
 for(U start=0;start<total;){
   U n=std::min(capacity,total-start);
   for(U q=0;q<queries;q++)emitWindow(w,q,start,start+n);
   std::fill(last.begin(),last.end(),UINT32_MAX);
   std::vector<U> order(n),ready;
   std::iota(order.begin(),order.end(),0u);std::shuffle(order.begin(),order.end(),rng);
   for(U j=0;j<4*n;j++)*w.link(j)=UINT32_MAX;
   for(auto i:order)orderedConnect(w,i);
   for(auto i:order)if(!(rows[i].vertexFace=orderedDegree(w,i)))ready.push_back(i);
   std::fill(last.begin(),last.end(),UINT32_MAX);
   U done=0;
   while(!ready.empty()){
     U i=ready.back();ready.pop_back();orderedProject(w,i);done++;
     for(U j=0;j<4;j++){
       U key=*w.link(i*4+j);if(key==UINT32_MAX)continue;
       assert(key/4>i);
       if(!--rows[key/4].vertexFace)ready.push_back(key/4);
     }
   }
   assert(done==n);
   for(U i=0;i<n;i++){
     if(cross){
       auto& q=both[i];publishCross(c,q.ids,q.split,orderedTouches(w,i));
       if(q.mask)*c.touched=1;
     }
     auto& r=rows[i];auto& dst=*w.a.report;
     dst.vertexFace+=r.vertexFace;dst.edgeEdge+=r.edgeEdge;dst.uncertain+=r.uncertain;
     dst.maxCorrectionM=maxd(dst.maxCorrectionM,r.maxCorrectionM);dst.normalImpulseNs+=r.normalImpulseNs;
   }
   start+=n;
 }
 return total;
}
int main(){
 U checked=0,rows=0;
 for(U mode=0;mode<3;mode++)for(bool edges:{false,true})for(bool chart:{false,true}){
   if(!mode&&!edges)continue;
   Fixture reference;auto c=reference.contact(mode==2,chart);
   if(mode)orderedCross(c,edges);else orderedSelf(c.a);
   if(!chart){if(mode)assert(reference.touched);else assert(reference.a.report.vertexFace+reference.a.report.edgeEdge);}
   for(U cap:{1u,127u,129u,2208u,16384u}){
     Fixture test;rows+=run(test,cap,mode,edges,chart);reference.compare(test);checked++;
   }
 }
 printf("%u exact ordered graph comparisons, %u candidate visits\n",checked,rows);
}
