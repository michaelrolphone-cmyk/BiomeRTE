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
