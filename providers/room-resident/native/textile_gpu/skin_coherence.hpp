// Portable execution of the same ordered SkinPair stream as CUDA. The
// broad phase sees frozen bounds. Projection sees live Gauss-Seidel points.
// All storage belongs to one Worker and is discarded on budget pressure.
static bool coherentSkinEnabled(){
 static const bool enabled=[](){
   auto value=std::getenv("ROOM_SKIN_COHERENCE");
   return !value||std::strcmp(value,"0");
 }();
 return enabled;
}
static SkinCounters skinCounters;
static uint64_t skinNs(HostScope::Clock::time_point start){
 return std::chrono::duration_cast<std::chrono::nanoseconds>(HostScope::Clock::now()-start).count();
}
struct SkinNeighborhood {
 struct Span {U start,count,capacity;};
 Buffer<Span> spans;
 Buffer<Bounds> windows,reverse;
 Buffer<Vec> initial;
 Buffer<U> leaves;
 Buffer<SkinPair> active;
 Buffer<SkinWitness> witnesses;
 bool valid=false,subinterval=false,exhausted=false;
 uint64_t generation=0;
 U used=0;
 double radius=0;
 bool sign=false,positive=false;

 static bool contains(Bounds a,Bounds b){
   return a.lo.x<=b.lo.x&&a.hi.x>=b.hi.x&&a.lo.y<=b.lo.y&&a.hi.y>=b.hi.y&&
          a.lo.z<=b.lo.z&&a.hi.z>=b.hi.z;
 }
 static Bounds expand(Bounds a,double margin){
   Vec pad{margin,margin,margin};return {a.lo-pad,a.hi+pad};
 }
 void release(){
   valid=false;exhausted=false;spans.release();windows.release();reverse.release();initial.release();
   leaves.release();active.release();witnesses.release();
 }
 bool configure(const ContactScene& a,const ContactScene& b){
   size_t forward=size_t(a.n)+a.edges,total=forward+b.n;
   if(total>UINT32_MAX/4)return false;
   // An overflow changes only execution strategy. Never truncate a scan.
   size_t capacity=4*total;
   if(spans.n==total&&windows.n==forward&&initial.n==a.n&&reverse.n==a.triNodes)return true;
   release();
   const size_t bytes=total*sizeof(Span)+(forward+a.triNodes)*sizeof(Bounds)+a.n*sizeof(Vec)
                      +capacity*(sizeof(U)+sizeof(SkinPair)+sizeof(SkinWitness));
   if(bytes>(budget-usedBytes)/2)return false;
   try{
     spans.allocate(total);windows.allocate(forward);initial.allocate(a.n);
     reverse.allocate(a.triNodes);leaves.allocate(capacity);
     active.allocate(capacity);witnesses.allocate(capacity);
   }catch(const std::bad_alloc&){release();return false;}
   return true;
 }
 // Close overlap can exceed the initial estimate by orders of magnitude.
 // Grow before any projection, charging both old and new arrays until the
 // transfer completes. Do not repeat a failed allocation on every sweep.
 bool grow(U count){
   if(leaves.n>UINT32_MAX/2)return false;
   const size_t capacity=2*leaves.n;
   const size_t bytes=capacity*(sizeof(U)+sizeof(SkinPair)+sizeof(SkinWitness));
   if(bytes>(budget-usedBytes)/2)return false;
   Buffer<U> ids;Buffer<SkinPair> stream;Buffer<SkinWitness> cache;
   try{ids.allocate(capacity);stream.allocate(capacity);cache.allocate(capacity);}
   catch(const std::bad_alloc&){return false;}
   std::memcpy(ids.data,leaves.data,used*sizeof(U));
   std::memcpy(stream.data,active.data,count*sizeof(SkinPair));
   std::memcpy(cache.data,witnesses.data,used*sizeof(SkinWitness));
   auto take=[](auto& a,auto& b){std::swap(a.data,b.data);std::swap(a.n,b.n);};
   take(leaves,ids);take(active,stream);take(witnesses,cache);
   return true;
 }
 bool run(SkinContactScene s,bool sub,uint64_t epoch){
   auto a=s.cloth,b=s.skin;
   auto start=hostProfile?HostScope::Clock::now():HostScope::Clock::time_point{};
   if(exhausted&&sub==subinterval&&epoch==generation)return false;
   if(!configure(a,b))return false;
   exhausted=false;
   bool fresh=!valid||sub!=subinterval||epoch!=generation||radius!=a.radius||
      sign!=s.signedSurface||positive!=s.positive||
      std::memcmp(initial.data,a.prev,a.n*sizeof(Vec))!=0;
   valid=false;
   if(fresh){
     used=0;subinterval=sub;generation=epoch;radius=a.radius;sign=s.signedSurface;positive=s.positive;
     std::memcpy(initial.data,a.prev,a.n*sizeof(Vec));
     if(hostProfile)skinCounters.rebuilds++;
   }
   // The extra margin controls how often a query reopens. Exact overlap
   // below, including the outer radius, is still mandatory for every pair.
   const double pad=.25*a.radius;
   Bounds changed{};bool dirty=false;
   for(U i=0;i<a.triNodes;i++){
     const auto& node=a.triTree[i];if(!node.leaf)continue;
     Bounds exact=a.triangles[i];
     if(fresh||!contains(reverse.data[i],exact)){
       reverse.data[i]=expand(exact,pad);
       changed=dirty?joinBounds(changed,reverse.data[i]):reverse.data[i];dirty=true;
     }
   }
   // Only body points in newly occupied boxes need another reverse query.
   // Old candidates outside the new box are harmless after exact filtering.
   if(dirty)for(U i=a.triNodes;i-->0;){
     auto n=a.triTree[i];if(!n.leaf)reverse.data[i]=joinBounds(reverse.data[i+1],reverse.data[a.triTree[i+1].next]);
   }
   U count=0;uint64_t hits=0,edges=0,reversePairs=0;
   for(U q=0;q<spans.n;q++){
     bool body=q>=a.n+a.edges,edge=!body&&q>=a.n;
     U x=q,y=0;Bounds box;
     if(body){x=q-a.n-a.edges;box=b.points[x];}
     else if(edge){auto e=a.edge[q-a.n];x=e.a;y=e.b;box=joinBounds(a.points[x],a.points[y]);}
     else box=a.points[q];
     auto tree=body?a.triTree:edge?b.edgeTree:b.triTree;
     auto exact=body?a.triangles:edge?b.edgeBounds:b.triangles;
     auto search=body?reverse.data:exact;
     auto& row=spans.data[q];
     if(fresh||(body?(dirty&&overlap(box,changed)):!contains(windows.data[q],box))){
       Bounds range=body?box:expand(box,pad);
       if(!body)windows.data[q]=range;
       // Retain a row's slot while it fits. Expanded queries may add
       // candidates even when all former contacts have disappeared.
       U first=fresh?used:row.start,room=fresh?0:row.capacity,written=0;
       bool append=!room;
       if(append)first=used;
       U n=body?a.triNodes:edge?b.edgeNodes:b.triNodes;
       for(U i=0;i<n;){
         if(hostProfile)skinCounters.visits++;
         const auto& node=tree[i];
         if(overlap(range,search[i])){
           if(!node.leaf){
             if(!body&&s.demand)refineSkinBranch(*s.demand,edge,i,s.authoredFaces,b.edge);
             ++i;continue;
           }
           if(!append&&written==room){
             if(size_t(used)+written>=leaves.n)return false;
             std::memcpy(leaves.data+used,leaves.data+first,written*sizeof(U));
             std::memcpy(witnesses.data+used,witnesses.data+first,written*sizeof(SkinWitness));
             first=used;used+=written;append=true;
           }
           if(append&&used==leaves.n){
             if(!fresh)return false;
             if(!grow(count)){exhausted=true;return false;}
           }
           // Reopening a query need not discard an unchanged leaf's first
           // CCD sample. The same row, same leaf and same generation give
           // the same four starting coordinates. New slots and displaced
           // leaves must never inherit the previous occupant's witness.
           const U slot=first+written;
           if(append||written>=row.count||leaves.data[slot]!=i)
             witnesses.data[slot].kind=SkinWitness::Unknown;
           else if(hostProfile&&witnesses.data[slot].kind!=SkinWitness::Unknown)++skinCounters.retained;
           leaves.data[slot]=i;written++;
           if(append)++used;
         }
         i=node.next;
       }
       row={first,written,append?written:room};
     }else if(hostProfile)++hits;
     for(U j=row.start;j<row.start+row.count;j++){
       U i=leaves.data[j];if(!overlap(box,exact[i]))continue;
       const auto& n=tree[i];
       active.data[count++]=edge?SkinPair{{x,y,n.ids[0],n.ids[1]},2,0,j,0}:
                                    SkinPair{{x,n.ids[0],n.ids[1],n.ids[2]},1,U(body),j,0};
       if(hostProfile){edges+=edge;reversePairs+=body;}
     }
   }
   valid=true;
   if(hostProfile){
     skinCounters.queries+=spans.n;skinCounters.pairs+=count;
     skinCounters.hits+=hits;skinCounters.edges+=edges;skinCounters.reverse+=reversePairs;
     skinCounters.searchNs+=skinNs(start);start=HostScope::Clock::now();
     s.counts=&skinCounters;
   }
   s.witnesses=witnesses.data;
   ContactStats report{};
   if(count)runSkinParallel(s,active.data,count,report);
   s.result->force+=report.normalImpulseNs/a.dt;s.result->work+=report.workBoundJ;
   s.result->signedWork+=report.signedWorkJ;
   if(hostProfile){
     skinCounters.contacts+=report.vertexFace+report.edgeEdge;
     skinCounters.projectNs+=skinNs(start);
   }
   return true;
 }
};
