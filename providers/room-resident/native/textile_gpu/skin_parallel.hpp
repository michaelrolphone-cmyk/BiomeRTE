// One graph node per *run with the same mutable cloth addresses*. All
// triangles for a cloth point and all skin edges for a cloth edge already
// form contiguous runs in authored order. In the reverse direction each
// cloth triangle can have different addresses and gets its own node.
// Reuse the three level arrays as sorted successor links. The queue and
// predecessor count use otherwise unused ContactStats fields; physical
// impulse, work and mask retain one entry per original candidate.
HD static void skinGroup(SkinWorkspace w,U first,U count){
 if(!count)return;
 if(w.pairs[first].bodyFirst){
   for(U i=first;i<first+count;i++)w.pairs[i].level=i+1;
 }else w.pairs[first].level=first+count;
}
HD static U skinMutableNodes(SkinContactScene s,const SkinPair& q,U* ids){
 U n=0;
 for(U j=0;j<4;j++)if((j<q.split)!=bool(q.bodyFirst)){
   U v=q.ids[j];if(!s.cloth.inv[v])continue;
   bool duplicate=false;for(U k=0;k<n;k++)if(ids[k]==v)duplicate=true;
   if(!duplicate)ids[n++]=v;
 }
 return n;
}
HD static U* skinSuccessor(SkinWorkspace w,U key){
 return (key%3==0?w.levelOffsets:key%3==1?w.levelOrder:w.levelCursor)+key/3;
}
HD static void skinConnect(SkinContactScene s,SkinWorkspace w,U i){
 if(!w.pairs[i].level)return;
 U ids[3],n=skinMutableNodes(s,w.pairs[i],ids);
 for(U j=0;j<n;j++){
   U key=3*i+j,*link=w.last+ids[j];
   // Each insertion retains the earlier key and advances the later one.
   // Keys are unique and only move forward; no thread waits for another.
   for(;;){
     U prior=orderedMin(link,key);
     if(prior==UINT32_MAX)break;
     link=skinSuccessor(w,prior<key?prior:key);
     if(prior>key)key=prior;
   }
 }
}
HD static U skinPredecessors(SkinContactScene s,SkinWorkspace w,U i){
 U ids[3],n=skinMutableNodes(s,w.pairs[i],ids),degree=0;
 for(U j=0;j<n;j++)degree+=(w.last[ids[j]]!=3*i+j);
 return degree;
}
HD static void skinProjectRun(SkinContactScene s,SkinWorkspace w,U head,bool warp=false){
 U end=w.pairs[head].level;
 for(U i=head;i<end;i++){
   auto q=w.pairs[i];ContactStats row{};
   U mask=skinProjection(s,q.ids,q.split,bool(q.bodyFirst),row,warp);
#ifdef __CUDA_ARCH__
   // All lanes read the same coordinates, only lane zero publishes.
   // Finish the update before any lane reads the next live pair.
   if(warp){__syncwarp();if(threadIdx.x%32)continue;}
#endif
   w.pairs[i].mask=mask;
   w.rows[i].normalImpulseNs=row.normalImpulseNs;
   w.rows[i].workBoundJ=row.workBoundJ;
   w.rows[i].signedWorkJ=row.signedWorkJ;
   for(U j=0;j<4;j++)if(mask&(1u<<j)){
     U id=q.ids[j];if(s.ranks[id]!=UINT32_MAX)continue;
     orderedMin(w.last+id,i);
   }
 }
}
HD static U skinNewTouches(SkinWorkspace w,U i){
 const auto q=w.pairs[i];U mask=0;
 for(U j=0;j<4;j++)if((q.mask&(1u<<j))&&w.last[q.ids[j]]==i){
   bool repeated=false;for(U k=0;k<j;k++)if((mask&(1u<<k))&&q.ids[k]==q.ids[j])repeated=true;
   if(!repeated)mask|=1u<<j;
 }
 return mask;
}
HD static void skinEmitTile(SkinContactScene s,SkinWorkspace w,U i,U start=0){
 U tile=i/128,lane=i%128;
 if(!w.plan->count||i>=w.queries)return;
 U base=tile?w.offsets[tile*128-1]:0;
 U first=base+(lane?w.offsets[i-1]:0);
 U end=w.offsets[i]+((lane==127||i+1==w.queries)?0:base);
 U limit=start+(w.plan->count-start<w.capacity?w.plan->count-start:w.capacity);
 U lo=first<start?start:first,hi=end<limit?end:limit;
 if(lo>=hi)return;
 skinQuery(s,i,w.pairs+(lo-start),nullptr,w.counts[i],hi-first,lo-first);
 skinGroup(w,lo-start,hi-lo);
}
#ifdef __CUDACC__
// Each 128-query tile leaves its total in its last slot. Convert only
// these slots to global inclusive ends. Save the first hit so an empty
// query never retraverses the BVH, and a singleton emits in one leaf.
__global__ void kSkinTileCount(SkinContactScene s,SkinWorkspace w){
 U i=blockIdx.x*128+threadIdx.x,first=0;
 U count=i<w.queries?skinQuery(s,i,nullptr,&first):0;
 uint64_t end=orderedScan128(count);
 if(i<w.queries){w.counts[i]=first;w.offsets[i]=end>=UINT32_MAX?UINT32_MAX:U(end);}
}
__device__ static U skinTileEnd(U tile,U size){
 return tile==((size-1)/128)?size-1:tile*128+127;
}
__global__ void kSkinTilePrefix(SkinWorkspace w){
 __shared__ uint64_t carry;
 if(!threadIdx.x)carry=0;
 __syncthreads();
 U tiles=(w.queries-1)/128+1;
 for(U first=0;first<tiles;first+=128){
   U tile=first+threadIdx.x,index=skinTileEnd(tile,w.queries);
   uint64_t end=carry+orderedScan128(tile<tiles?w.offsets[index]:0);
   if(tile<tiles)w.offsets[index]=end>=UINT32_MAX?UINT32_MAX:U(end);
   __syncthreads();
   if(threadIdx.x==127)carry=end;
   __syncthreads();
 }
 if(!threadIdx.x)*w.plan=SkinPlan{carry>=UINT32_MAX?0:U(carry),0,U(carry>w.capacity),0};
}
__global__ void kSkinTileEmit(SkinContactScene s,SkinWorkspace w){
 skinEmitTile(s,w,blockIdx.x*128+threadIdx.x);
}
__device__ static void skinInitGraph(SkinContactScene s,SkinWorkspace w,U count,U rank,U stride){
 if(!count)return;
 if(!rank)w.plan->reserved=0;
 for(U i=rank;i<s.cloth.n;i+=stride)w.last[i]=UINT32_MAX;
 for(U i=rank;i<count;i+=stride)w.levelOffsets[i]=w.levelOrder[i]=w.levelCursor[i]=UINT32_MAX;
}
__device__ static void skinRootQueue(SkinContactScene s,SkinWorkspace w,U count,U rank,U stride){
 for(U i=rank;i<count;i+=stride)if(w.pairs[i].level){
   U degree=skinPredecessors(s,w,i);w.rows[i].vertexFace=degree;
   if(!degree)w.rows[atomicAdd(&w.plan->reserved,1u)].edgeEdge=i;
 }
}
__device__ static U skinHeadSize(SkinWorkspace w){
 return w.plan->count<w.capacity?w.plan->count:w.capacity;
}
__global__ void kSkinInitGraph(SkinContactScene s,SkinWorkspace w){
 skinInitGraph(s,w,skinHeadSize(w),blockIdx.x*128+threadIdx.x,gridDim.x*128);
}
__global__ void kSkinConnect(SkinContactScene s,SkinWorkspace w){
 U n=skinHeadSize(w);
 // Start from later keys so successive waves prepend on highly
 // shared vertices. The sorted result is independent of issue order.
 for(U i=blockIdx.x*128+threadIdx.x;i<n;i+=gridDim.x*128)skinConnect(s,w,n-1-i);
}
__global__ void kSkinRootQueue(SkinContactScene s,SkinWorkspace w){
 skinRootQueue(s,w,skinHeadSize(w),blockIdx.x*128+threadIdx.x,gridDim.x*128);
}
// First touches are unique per mutable vertex. Rank them in original
// candidate and local-vertex order, independently of queue order. Compact
// only nonempty receipts before the three ordered binary64 sums.
__device__ static void skinReceipts(SkinContactScene s,SkinWorkspace w,U count,double& sum,bool finish){
 __shared__ U totals[2];
 __shared__ double terms[3][128];
 U lane=threadIdx.x;
 if(!lane)totals[0]=s.result->sequence;
 __syncthreads();
 for(U base=0;base<count;base+=128){
   U i=base+lane;
   U mask=i<count?skinNewTouches(w,i):0;
   U n=__popc(mask),rank=totals[0]+U(orderedScan128(n));
   if(mask){
     U start=rank-n;
     for(U j=0;j<4;j++)if(mask&(1u<<j))s.ranks[w.pairs[i].ids[j]]=start++;
   }
   double impulse=0,work=0,signedWork=0;
   if(i<count){impulse=w.rows[i].normalImpulseNs;work=w.rows[i].workBoundJ;signedWork=w.rows[i].signedWorkJ;}
   U live=impulse!=0||work!=0||signedWork!=0;
   U pos=U(orderedScan128(live));
   if(lane==127){totals[0]=rank;totals[1]=pos;}
   if(live){terms[0][pos-1]=impulse;terms[1][pos-1]=work;terms[2][pos-1]=signedWork;}
   __syncthreads();
   if(lane<3)for(U k=0;k<totals[1];k++)sum+=terms[lane][k];
   __syncthreads();
 }
 if(!lane)s.result->sequence=totals[0];
 if(!finish)return;
 if(!lane)s.result->force+=sum/s.cloth.dt;
 if(lane==1)s.result->work+=sum;
 if(lane==2)s.result->signedWork+=sum;
}
__global__ void kSkinReceipts(SkinContactScene s,SkinWorkspace w){
 if(!w.plan->count||w.plan->overflow)return;
 double sum=0;
 skinReceipts(s,w,w.plan->count,sum,true);
}
// A row is released only after the preceding row on *each* writable
// vertex has finished. All edges point forwards, and every writer also
// orders every reader of that vertex. The release/acquire fences around
// the atomic countdown publish the live Gauss-Seidel coordinates. Follow
// the first ready successor in-register; fanout joins the next frontier.
template<class Group>
__device__ static void skinProjectGraph(Group grid,SkinContactScene s,SkinWorkspace w){
 U rank=grid.thread_rank(),stride=grid.size(),total=w.plan->count,rounds=0;
 const bool warp=s.signedSurface&&s.faceCount>=32;
 U unit=warp?rank/32:rank,workers=warp?stride/32:stride;
 if(!rank)countSchedule(2,total,w.capacity,!total&&w.plan->overflow);
 if(!total){if(w.plan->overflow&&!rank)orderedSkin(s);return;}
 double sum=0;
 for(U start=0;start<total;){
   U count=total-start<w.capacity?total-start:w.capacity;
   if(start){
     // Dense passes keep the frozen query bounds and finish all earlier
     // projections before filling the next window. Carry each ordered sum
     // across the boundary without adding partial totals to the receipt.
     for(U i=rank;i<w.queries;i+=stride)skinEmitTile(s,w,i,start);
     skinInitGraph(s,w,count,rank,stride);
     grid.sync();
     for(U i=rank;i<count;i+=stride)skinConnect(s,w,count-1-i);
     grid.sync();
     skinRootQueue(s,w,count,rank,stride);
     grid.sync();
   }
   U first=0,end=w.plan->reserved;
   for(U i=rank;i<s.cloth.n;i+=stride)w.last[i]=UINT32_MAX;
   while(first<end){
     grid.sync();
     for(U pos=first+unit;pos<end;pos+=workers){
       U head=w.rows[pos].edgeEdge;
       while(head!=UINT32_MAX){
         skinProjectRun(s,w,head,warp);
         U next=UINT32_MAX;
         if(!warp||!(rank%32)){
           __threadfence();
           for(U j=0;j<3;j++){
             U key=*skinSuccessor(w,3*head+j);if(key==UINT32_MAX)continue;
             U successor=key/3;
             if(atomicSub(&w.rows[successor].vertexFace,1u)==1){
               if(next==UINT32_MAX)next=successor;
               else w.rows[atomicAdd(&w.plan->reserved,1u)].edgeEdge=successor;
             }
           }
           __threadfence();
         }
         if(warp){__syncwarp();next=__shfl_sync(0xffffffffu,next,0);}
         head=next;
       }
     }
     grid.sync();first=end;end=w.plan->reserved;rounds++;
   }
   start+=count;
   if(total>w.capacity){
     if(!blockIdx.x)skinReceipts(s,w,count,sum,start==total);
     grid.sync();
   }
 }
 if(!rank)w.plan->levels=rounds;
}
__global__ void kSkinProject(SkinContactScene s,SkinWorkspace w){
 skinProjectGraph(cooperative_groups::this_grid(),s,w);
}
__global__ void kSkinProjectBlock(SkinContactScene s,SkinWorkspace w){
 skinProjectGraph(cooperative_groups::this_thread_block(),s,w);
}
static int skinProjectionBlocks(U capacity){
 if(capacity>UINT32_MAX/3)return 0;
 int device=0,support=0,sm=0,active=0;check(cudaGetDevice(&device));
 check(cudaDeviceGetAttribute(&support,cudaDevAttrCooperativeLaunch,device));
 if(!support)return 0;
 check(cudaDeviceGetAttribute(&sm,cudaDevAttrMultiProcessorCount,device));
 check(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&active,kSkinProject,128,0));
 return std::min(sm*active,int((capacity+127)/128));
}
static void runSkinParallel(SkinContactScene s,SkinWorkspace w,int blocks){
 if(w.capacity>UINT32_MAX/3){kSkin<<<1,1,0,stream>>>(s);traceLaunch("kSkin");return;}
 U scheduleBlocks=blocks?U(blocks):128;
 U tiles=(w.queries-1)/128+1;
 {
   GPU_PROFILE(SkinBroadPhase);
   kSkinTileCount<<<tiles,128,0,stream>>>(s,w);traceLaunch("kSkinTileCount");
   kSkinTilePrefix<<<1,128,0,stream>>>(w);traceLaunch("kSkinTilePrefix");
   kSkinTileEmit<<<tiles,128,0,stream>>>(s,w);traceLaunch("kSkinTileEmit");
 }
 {
   GPU_PROFILE(SkinSchedule);
   kSkinInitGraph<<<scheduleBlocks,128,0,stream>>>(s,w);traceLaunch("kSkinInitGraph");
   kSkinConnect<<<scheduleBlocks,128,0,stream>>>(s,w);traceLaunch("kSkinConnect");
   kSkinRootQueue<<<scheduleBlocks,128,0,stream>>>(s,w);traceLaunch("kSkinRootQueue");
 }
 {
   GPU_PROFILE(SkinApply);
   if(blocks){
     void* args[]={&s,&w};
     check(cudaLaunchCooperativeKernel(reinterpret_cast<void*>(kSkinProject),blocks,128,args,0,stream));traceLaunch("kSkinProject");
   }else{kSkinProjectBlock<<<1,128,0,stream>>>(s,w);traceLaunch("kSkinProjectBlock");}
 }
 {
   GPU_PROFILE(SkinReduction);
   kSkinReceipts<<<1,128,0,stream>>>(s,w);traceLaunch("kSkinReceipts");
 }
}
#endif

#ifdef ROOM_PORTABLE_SKIN_LOD
#include <atomic>
#include <condition_variable>
#include <mutex>
#include <thread>

// Host command submission is serial. Only the narrow phase enters this
// pool, after all demand BVH mutations and candidate emission have ended.
// Keep workers asleep between commands; the invoking thread is lane zero.
static U skinThreadCount(){
 static const U count=[](){
   const U available=std::max(1u,std::thread::hardware_concurrency());
   if(const char* raw=std::getenv("ROOM_SKIN_THREADS")){
     char* end=nullptr;
     auto value=std::strtoul(raw,&end,10);
     if(*raw>='1'&&*raw<='9'&&!*end&&value<=available)return U(value);
   }
   // Cohesive patches can spend more time scheduling than projecting.
   // Opt in on hosts where matched workload timings justify it.
   return 1u;
 }();
 return count;
}
struct SkinIslandPool {
 std::mutex mutex;
 std::condition_variable start,done;
 std::vector<std::thread> workers;
 size_t epoch=0;
 U pending=0;
 bool stop=false;
 void* job=nullptr;
 void (*step)(void*,U)=nullptr;
 void worker(U lane){
   size_t seen=0;
   std::unique_lock<std::mutex> lock(mutex);
   for(;;){
     start.wait(lock,[&]{return stop||epoch!=seen;});
     if(stop)return;
     seen=epoch;
     lock.unlock();
     step(job,lane);
     lock.lock();
     if(!--pending)done.notify_one();
   }
 }
 explicit SkinIslandPool(U count){
   workers.reserve(count-1);
   try{
     for(U i=1;i<count;i++)workers.emplace_back(&SkinIslandPool::worker,this,i);
   }catch(const std::exception&){
     // Resource pressure can reduce worker count; no candidate has run.
   }
 }
 ~SkinIslandPool(){
   {std::lock_guard<std::mutex> lock(mutex);stop=true;}
   start.notify_all();
   for(auto& w:workers)w.join();
 }
 template<class F> void run(F& fn){
   {
     std::lock_guard<std::mutex> lock(mutex);
     job=&fn;step=[](void* arg,U i){(*static_cast<F*>(arg))(i);};
     pending=U(workers.size());epoch++;
   }
   start.notify_all();
   fn(0);
   std::unique_lock<std::mutex> lock(mutex);
   done.wait(lock,[&]{return !pending;});
 }
};

// Each run has the same mutable cloth addresses (never skin). Connect
// every possible read/write to the preceding run at each address, even
// when narrow phase may later reject it. All arcs point forward. As in
// the CUDA projection graph each worker can continue directly into a
// successor once its last incoming dependency completes.
struct SkinIslands {
 static constexpr U capacity=16384,slots=2*capacity;
 struct Run {
   U end,degree,successor[3],next,path;
   std::atomic<U> pending;
 };
 Run runs[capacity];
 U last[slots],roots[capacity],ready;
 ContactStats rows[capacity];
 SkinIslandPool pool;
 std::vector<SkinCounters> counts;
 explicit SkinIslands(U lanes):pool(lanes),counts(pool.workers.size()+1){}
 bool schedule(SkinContactScene s,const SkinPair* pairs,U count){
   std::fill_n(last,std::min(s.cloth.n,slots),UINT32_MAX);
   ready=0;U longest=0;
   for(U i=0;i<count;){
     auto& run=runs[i];const auto& pair=pairs[i];
     U end=i+1;
     // Contiguous point and edge queries address identical cloth nodes.
     if(!pair.bodyFirst)while(end<count&&!pairs[end].bodyFirst&&
        pairs[end].split==pair.split&&pairs[end].ids[0]==pair.ids[0]&&
        (pair.split==1||pairs[end].ids[1]==pair.ids[1]))end++;
     U ids[3],n=skinMutableNodes(s,pair,ids),degree=0;
     run.end=end;run.degree=0;run.path=0;
     for(U j=0;j<n;j++){
       // Upper addresses may alias a slot. This can serialize additional
       // rows, but never drops a dependency or splits a shared address.
       U& prev=last[ids[j]%slots];
       if(prev==i)continue;
       if(prev!=UINT32_MAX){
         auto& parent=runs[prev];
         parent.successor[parent.degree++]=i;
         run.path=std::max(run.path,parent.path);
         degree++;
       }
       prev=i;
     }
     run.path+=end-i;longest=std::max(longest,run.path);
     run.pending.store(degree,std::memory_order_relaxed);
     if(!degree)roots[ready++]=i;
     i=end;
   }
   // A long critical path leaves too little independent work to pay
   // for worker wake-up, synchronization and the serial receipt pass.
   return ready>1&&longest<=count/2;
 }
 void execute(SkinContactScene s,SkinPair* pairs,size_t base,U lane,U lanes){
   SkinCounters counters{};
   if(s.counts)s.counts=&counters;
   U begin=U(size_t(ready)*lane/lanes),end=U(size_t(ready)*(lane+1)/lanes);
   for(U j=begin;j<end;j++){
     U head=roots[j];runs[head].next=UINT32_MAX;
     while(head!=UINT32_MAX){
       auto& run=runs[head];
       for(U i=head;i<run.end;i++){
         auto& q=pairs[base+i];auto& row=rows[i];row={};
         q.mask=portableSkinProjection(s,q,base+i,row);
       }
       head=run.next;
       // The last decrement acquires all predecessors' writes. It alone
       // owns the now-ready successor and its local stack link.
       for(U k=0;k<run.degree;k++){
         U next=run.successor[k];auto& successor=runs[next];
         if(successor.pending.fetch_sub(1,std::memory_order_acq_rel)==1){
           successor.next=head;head=next;
         }
       }
     }
   }
   counts[lane]=counters;
 }
};
static void runSkinParallel(SkinContactScene s,SkinPair* pairs,size_t count,ContactStats& report){
 auto serial=[&](size_t begin,size_t end){
   for(size_t i=begin;i<end;i++){
     auto& q=pairs[i];
     q.mask=portableSkinProjection(s,q,i,report);
     publishSkin(s,q.ids,q.mask);
   }
 };
 // Small batches avoid the cost of launching a parallel region. This is
 // a scheduling choice only; the same projection runs on every pair.
 constexpr U minBatch=1024;
 if(count<minBatch||skinThreadCount()==1){serial(0,count);return;}
 // Reserve bounded host scratch once. The optional resource fallback is
 // before the first projection, never a replay over already-mutated nodes.
 static thread_local std::unique_ptr<SkinIslands> scratch;
 if(!scratch){
   try{scratch=std::make_unique<SkinIslands>(skinThreadCount());}
   catch(const std::bad_alloc&){serial(0,count);return;}
 }
 auto& work=*scratch;
 const U lanes=U(work.counts.size());
 if(lanes==1){serial(0,count);return;}
 for(size_t base=0;base<count;){
   U n=U(std::min<size_t>(count-base,SkinIslands::capacity));
   if(n<minBatch||!work.schedule(s,pairs+base,n))serial(base,base+n);
   else{
     auto project=[&](U lane){work.execute(s,pairs,base,lane,lanes);};
     work.pool.run(project);
     if(s.counts)for(const auto& c:work.counts){
       s.counts->initial+=c.initial;s.counts->reused+=c.reused;
       s.counts->separatedReuse+=c.separatedReuse;
       s.counts->windings+=c.windings;s.counts->iterations+=c.iterations;
     }
     // Preserve first-touch rank and the original binary64 left folds
     // across every candidate and window. Do not sum lane subtotals.
     for(U i=0;i<n;i++){
       auto& q=pairs[base+i];const auto& row=work.rows[i];
       publishSkin(s,q.ids,q.mask);
       report.vertexFace+=row.vertexFace;report.edgeEdge+=row.edgeEdge;
       report.uncertain+=row.uncertain;
       report.maxCorrectionM=maxd(report.maxCorrectionM,row.maxCorrectionM);
       report.normalImpulseNs+=row.normalImpulseNs;
       report.workBoundJ+=row.workBoundJ;
       report.signedWorkJ+=row.signedWorkJ;
     }
   }
   base+=n;
 }
}
#endif
