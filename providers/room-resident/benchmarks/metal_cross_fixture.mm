// Neutral actual native GPU ordered cross-owner fixture: deliberately
// reserve one candidate slot to exercise exact device overflow traversal.
#define main roomWorkerMain
#include "../native/textile_gpu/solver_metal.mm"
#undef main
struct Triangle {
 Buffer<Vec> p,prev;Buffer<double> inv;Buffer<ContactNode> tree;
 Buffer<Bounds> points,bounds;Buffer<U> ranks;
 Vec input[3],previous[3];
 Triangle(const Vec* x,const Vec* y){
   std::copy_n(x,3,input);std::copy_n(y,3,previous);p.allocate(3);prev.allocate(3);inv.allocate(3);tree.allocate(1);
   points.allocate(3);bounds.allocate(1);ranks.allocate(3);
   double mass[]{1,1,1};inv.upload(mass);ContactNode node{{0,1,2},3,1,0,0,1};tree.upload(&node);reset();
 }
 void reset(){p.upload(input);prev.upload(previous);U empty[]{UINT32_MAX,UINT32_MAX,UINT32_MAX};ranks.upload(empty);}
 ContactScene scene(){
   ContactScene c{};c.p=p.data;c.prev=prev.data;c.inv=inv.data;c.n=3;c.triNodes=1;c.triTree=tree.data;c.points=points.data;c.triangles=bounds.data;
   c.radius=.0005;c.muS=.3;c.muK=.2;c.dt=1./240.;c.faceCharts=true;return c;
 }
};
struct Result {Vec a[3],b[3];U ra[3],rb[3],clock,touched;};
int main(){
 @autoreleasepool{
   Vec a[]={{.002,.002,-.0002},{.005,.002,-.0002},{.002,.005,-.0002}},old[]={{.002,.002,.0015},{.005,.002,.0015},{.002,.005,.0015}};
   Vec b[]={{0,0,0},{.02,0,0},{0,.02,0}};Triangle A(a,old),B(b,b);Buffer<U> clock,touched;clock.allocate(1);touched.allocate(1);
   auto run=[&](U capacity,bool expectOverflow){
     A.reset();B.reset();U zero=0;clock.upload(&zero);touched.upload(&zero);
     auto ac=A.scene(),bc=B.scene();metalRuntime().refit(ac,0);metalRuntime().refit(bc,0);
     CrossContact c{ac,bc,nullptr,0,A.ranks.data,B.ranks.data,clock.data,touched.data,false,false,false};
     if(!capacity)metalRuntime().cross(c,false);
     else{
       Buffer<U> counts,offsets,last,levels,order,cursor;Buffer<CrossPair> pairs;Buffer<CrossPlan> plan;
       counts.allocate(3);offsets.allocate(4);last.allocate(6);levels.allocate(capacity+2);order.allocate(capacity);cursor.allocate(capacity+1);pairs.allocate(capacity);plan.allocate(1);
       CrossWorkspace w{3,capacity,counts.data,offsets.data,pairs.data,last.data,levels.data,order.data,cursor.data,plan.data};
       metalRuntime().crossLayers(c,w,false);CrossPlan proof{};plan.download(&proof);
       require(bool(proof.overflow)==expectOverflow,"Incorrect actual cross workspace overflow");
       if(!expectOverflow)require(proof.count>1&&proof.levels>0,"No actual cross layer");
     }
     Result r{};A.p.download(r.a);B.p.download(r.b);A.ranks.download(r.ra);B.ranks.download(r.rb);clock.download(&r.clock);touched.download(&r.touched);return r;
   };
   auto serial=run(0,false),parallel=run(128,false),overflow=run(1,true);
   require(serial.clock>0&&serial.touched,"No actual cross contact");
   require(!memcmp(&serial,&parallel,sizeof(serial))&&!memcmp(&serial,&overflow,sizeof(serial)),"Cross geometry or actual ranks differ");
   printf("{\"device\":\"metal\",\"actualTouchRanks\":%u,\"serialLayerOverflowExact\":true}\n",serial.clock);
 }
}
