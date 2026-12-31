// Validate the actual portable projection against in-order, one-pair-at-a-time
// application. No physical interval is advanced by this scheduling test.
#define main workerMain
#include "../native/textile_gpu/solver.cpp"
#undef main

struct Projection {
 std::vector<Vec> p;
 std::vector<U> ranks;
 std::vector<SkinWitness> witnesses;
 KinematicStats stats{};
 SkinCounters counts{};
 ContactStats report{};
};
// A previous miss must never mask an impact from a changed trial endpoint.
// Hold the four starts fixed, vary the live travel on either side of the
// separation test, and compare each projection with full CCD.
static void changeTravel(SkinContactScene s){
 s.counts=nullptr;
 Vec prev[2]={{.33,.2,-.01},{.55,.2,-.01}},end[2]{};
 const double inv[2]={1,2};
 s.cloth.prev=prev;s.cloth.inv=inv;s.cloth.p=end;s.cloth.n=2;
 for(const SkinPair& pair:{SkinPair{{0,0,2,1},1,0},SkinPair{{0,1,0,1},2,0}}){
   if(pair.split==2)prev[0].y=prev[1].y=0;
   SkinWitness witness{};
   for(double dz:{-.001,.003,.016,.001,.009,.04}){
     ContactStats reference{};
     Vec points[2]{};
     U expected=0;
     for(bool cache:{false,true}){
       for(U i=0;i<2;i++)end[i]=prev[i]+Vec{.001,0,dz};
       s.witnesses=cache?&witness:nullptr;
       ContactStats row{};
       U mask=skinProjection(s,pair.ids,pair.split,false,row);
       if(!cache){
         expected=mask;reference=row;std::copy_n(end,2,points);
       }else{
         require(witness.kind==SkinWitness::Separated,"Missing separation witness");
         require(mask==expected&&!memcmp(points,end,sizeof(points))&&!memcmp(&reference,&row,sizeof(row)),
           "Stale separation changed projection or receipt");
         require(dz<.009?!mask:bool(mask),"Changed motion did not cross contact threshold");
       }
     }
   }
 }
}
int main(){
 // Alternating inside/outside cloth samples, repeated edges, immutable
 // cloth anchors and reverse skin-point queries on a moving tetrahedron.
 Vec old[]={{0,0,0},{1,0,0},{0,1,0},{0,0,1}};
 Vec skin[4];for(U i=0;i<4;i++)skin[i]=old[i]+Vec{.0002,0,-.001};
 U faces[]={0,2,1,0,1,3,0,3,2,1,2,3};
 U offsets[]={0,3,6,9,12},incident[]={0,1,2,0,1,3,0,2,3,1,2,3};
 constexpr U n=SkinIslands::slots+120;
 std::vector<Vec> prev(n),p(n);
 std::vector<double> inv(n);
 std::vector<SkinPair> pairs;
 for(U i=0;i<n;i++){
   prev[i]={.001+.03*(i%3),.001+.03*(i%5),i%2?.001:-.003};
   p[i]=prev[i]+Vec{.0002,.0001,.004};
   inv[i]=i%19?1+.1*(i%17):0;
 }
 // Each island has forward, reverse and shared-edge dependencies. Include
 // addresses colliding in the bounded scratch table and a long serial run.
 for(U i=0;i<6000;i++){
   U a=i%4000,b=a+1,c=a+2;
   if(i%67==0)a=SkinIslands::slots+i%100;
   pairs.push_back({{a,0,2,1},1,0});
   pairs.push_back({{b,0,2,1},1,0});
   pairs.push_back({{b,c,0,1},2,0});
   pairs.push_back({{a,b,0,2},2,0});
   pairs.push_back({{0,a,b,c},1,1});
   pairs.push_back({{1,a,a,b},1,1});
 }
 for(U i=0;i<2000;i++)pairs.push_back({{3,0,2,1},1,0});
 for(U i=0;i<pairs.size();i++)pairs[i].level=U(pairs.size()-i-1);
 SkinContactScene s{};
 s.cloth.prev=prev.data();s.cloth.inv=inv.data();s.cloth.n=n;
 s.cloth.dt=1./240;s.cloth.radius=.002;s.cloth.muS=.25;s.cloth.muK=.15;
 s.skin.prev=old;s.skin.p=skin;s.skin.n=4;
 s.faceOffset=offsets;s.incidentFaces=incident;s.authoredFaces=faces;s.faceCount=4;s.positive=true;
 auto schedule=std::make_unique<SkinIslands>(2);
 require(schedule->schedule(s,pairs.data(),SkinIslands::capacity),"No parallel island coverage");
 require(!schedule->schedule(s,pairs.data()+pairs.size()-2000,2000),"Single chain should be serial");
 for(bool signedSurface:{false,true}){
   s.signedSurface=signedSurface;
   changeTravel(s);
   Projection serial,test,uncached;
   serial.witnesses.resize(pairs.size());test.witnesses.resize(pairs.size());
   for(U repeat=0;repeat<4;repeat++){
     // Vary the proposed endpoint while keeping every initial witness valid.
     for(U i=0;i<n;i++)p[i].z+=.00001*(i%4);
     for(Projection* dst:{&serial,&test,&uncached}){
       dst->p=p;dst->ranks.assign(n,UINT32_MAX);dst->ranks[4]=0;
       dst->stats={0,0,0,1};dst->report={};dst->counts={};
       s.cloth.p=dst->p.data();s.ranks=dst->ranks.data();s.result=&dst->stats;
       s.witnesses=dst==&uncached?nullptr:dst->witnesses.data();s.counts=&dst->counts;
       if(dst!=&test){
         for(size_t i=0;i<pairs.size();i++){
           const auto& q=pairs[i];
           publishSkin(s,q.ids,portableSkinProjection(s,q,i,dst->report));
         }
       }else runSkinParallel(s,pairs.data(),pairs.size(),dst->report);
     }
     require(serial.stats.sequence>1&&serial.report.normalImpulseNs>0,"No real contacts");
     require(!memcmp(serial.p.data(),test.p.data(),n*sizeof(Vec))&&serial.ranks==test.ranks&&
       serial.stats.sequence==test.stats.sequence&&!memcmp(&serial.report,&test.report,sizeof(ContactStats)),
       "Contact ordering, correction, work or impulse changed");
     require(!memcmp(&serial.counts,&test.counts,sizeof(SkinCounters)),"Per-thread skin counters changed");
     require(!memcmp(uncached.p.data(),test.p.data(),n*sizeof(Vec))&&uncached.ranks==test.ranks&&
       uncached.stats.sequence==test.stats.sequence&&!memcmp(&uncached.report,&test.report,sizeof(ContactStats)),
       "Witness cache differs from full CCD");
     require(repeat?test.counts.separatedReuse>0:!test.counts.separatedReuse,"Separation reuse not exercised");
     require(repeat?test.counts.reused>0:test.counts.initial>0,"Witness path inactive");
     if(signedSurface&&!repeat)require(test.counts.windings>0,"Missing signed query");
     for(U i=0;i<pairs.size();i++)require(pairs[i].level==pairs.size()-i-1,"Witness address changed");
   }
 }
}
