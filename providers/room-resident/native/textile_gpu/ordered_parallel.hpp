// Frozen broad phase, exact live Gauss-Seidel projection. A candidate owns
// up to four successor slots. Reuse the old per-level scratch plus the
// candidate's level field. ContactStats::reserved holds a queue index and
// vertexFace holds the countdown until its sole producer writes the receipt.
// Self and cross sweeps cannot overlap: cross borrows one owner's row buffer.
#ifdef __CUDACC__
// Profiling only. One writer per launch on the same ordered stream.
// Count complete windows and exact serial paths separately so a fallback
// cannot be misread as a successful parallel workload.
__device__ U measureOrdered=0;
__device__ unsigned long long orderedCounters[24]{};
__device__ static void countSchedule(U family,U rows,U capacity,bool serial){
 if(!measureOrdered)return;
 auto p=orderedCounters+4*family;
 if(serial){p[3]++;return;}
 p[0]++;p[1]+=rows;
 if(rows)p[2]+=1+(rows-1)/capacity;
}
// Inclusive, uniform 128-thread block scan. No dependence on lane progress
// outside the warp. Carry query counts in 64 bits before admission.
__device__ static uint64_t orderedScan128(U value){
 __shared__ unsigned long long partial[4];
 unsigned long long x=value;
 U lane=threadIdx.x%32,warp=threadIdx.x/32;
 for(U d=1;d<32;d*=2){
   auto y=__shfl_up_sync(0xffffffffu,x,d);
   if(lane>=d)x+=y;
 }
 if(lane==31)partial[warp]=x;
 __syncthreads();
 for(U i=0;i<warp;i++)x+=partial[i];
 __syncthreads();
 return x;
}
#endif

struct OrderedBatch {
 ContactScene a,b; CrossContact cross;
 U queries,capacity,*counts,*offsets,*last,*links[3];
 ContactPair* selfPairs;CrossPair* crossPairs;ContactStats* rows;
 U *count,*tail,*overflow,*active;
 HD bool shared()const{return crossPairs!=nullptr;}
 HD U vertices()const{return a.n+(shared()?b.n:0);}
 HD U* link(U key)const{
   U i=key/4,j=key%4;
   return j<3?links[j]+i:shared()?&crossPairs[i].level:&selfPairs[i].level;
 }
 HD ContactPair pair(U i)const{
   if(shared()){
     auto& q=crossPairs[i];
     return {{q.ids[0],q.ids[1],q.ids[2],q.ids[3]},q.split,0};
   }
   auto& q=selfPairs[i];
   return {{q.ids[0],q.ids[1],q.ids[2],q.ids[3]},q.split,0};
 }
 HD U keys(U i,U* ids)const{
   auto q=pair(i);U n=0;
   for(U j=0;j<4;j++){
     bool other=shared()&&j>=q.split;
     U v=q.ids[j];if(!(other?b:a).inv[v])continue;
     v+=other?a.n:0;
     bool duplicate=false;
     for(U k=0;k<n;k++)if(ids[k]==v)duplicate=true;
     if(!duplicate)ids[n++]=v;
   }
   return n;
 }
};
static OrderedBatch selfBatch(ContactScene c,ContactWorkspace w){
 return {c,c,{},w.queries,w.capacity,w.counts,w.offsets,w.last,
   {w.levelOffsets,w.levelOrder,w.levelCursor},w.pairs,nullptr,w.rows,
   &w.plan->count,&w.plan->levels,&w.plan->overflow,&w.plan->potential};
}
static OrderedBatch crossBatch(CrossContact c,CrossWorkspace w,ContactStats* rows){
 return {c.a,c.b,c,w.queries,w.capacity,w.counts,w.offsets,w.last,
   {w.levelOffsets,w.levelOrder,w.levelCursor},nullptr,w.pairs,rows,
   &w.plan->count,&w.plan->levels,&w.plan->overflow,&w.plan->reserved};
}

// Cache each query's ordered leaf indices in the future successor array.
// The normal workspace admits 16 per query. Long queries alone resume at
// the first uncached leaf. Traversal uses the frozen boxes even if another
// article has already projected points in this sweep.
HD static U orderedLeaves(OrderedBatch w,U query,bool emit,U first=0,U stop=0,U base=0,bool reuse=true){
 bool edge=query>=w.a.n;U x=query,y=0,minOrder=0,count=0;
 auto tree=edge?w.b.edgeTree:w.b.triTree;
 auto boxes=edge?w.b.edgeBounds:w.b.triangles;U size=edge?w.b.edgeNodes:w.b.triNodes;
 Bounds box{};
 if(edge){
   auto e=w.a.edge[query-w.a.n];x=e.a;y=e.b;box=joinBounds(w.a.points[x],w.a.points[y]);
   if(!w.shared())minOrder=w.a.edgeOrder[query-w.a.n];
 }else box=w.a.points[x];
 U slots=w.capacity/w.queries;
 U* cache=w.links[0]+slots*query;
 // The first window is emitted before any coordinates change. Keep
 // exactly those CCD probes performed by count in a second unused
 // successor array. Later windows must probe the updated coordinates.
 U* probes=w.links[1]+slots*query;
 bool probe=!emit&&!w.shared(),hit=false;
 for(U i=0;i<size;){
   bool cached=emit&&reuse&&count<slots;
   if(cached)i=cache[count];
   ContactNode node=tree[i];
   if(cached||((!edge||w.shared()||node.order>minOrder)&&overlap(box,boxes[i]))){
     if(!node.leaf){i++;continue;}
     U p=node.ids[0],q=node.ids[1],r=node.ids[2];
     if(w.shared()||(x!=p&&x!=q&&(edge?y!=p&&y!=q:x!=r))){
       ContactPair pair=edge?ContactPair{{x,y,p,q},2,0}:ContactPair{{x,p,q,r},1,0};
       if(!emit){
         if(count<slots)cache[count]=i;
         if(probe){
           const bool test=!hit;
           if(test)hit=possibleImpact(w.a,pair);
           if(count<slots)probes[count]=test?U(hit):UINT32_MAX;
         }
       }else if(count>=first){
         U dst=base+(count-first);
         if(w.shared())w.crossPairs[dst]={{pair.ids[0],pair.ids[1],pair.ids[2],pair.ids[3]},pair.split,0,0};
         else {
           w.selfPairs[dst]=pair;
           // The complete frozen swept test is conservative: no hit on
           // unchanged vertices proves no projection or receipt effect.
           w.rows[dst].edgeEdge=cached&&probes[count]!=UINT32_MAX?
             probes[count]:U(possibleImpact(w.a,pair));
         }
       }
       count++;
       if(emit&&count==stop)break;
     }
   }
   i=node.next;
 }
 if(hit){
#ifdef __CUDA_ARCH__
   atomicExch(w.active,1u);
#else
   *w.active=1;
#endif
 }
 return count;
}

HD static U orderedMin(U* slot,U value){
#ifdef __CUDA_ARCH__
 return atomicMin(slot,value);
#else
 U old=*slot;if(old>value)*slot=value;return old;
#endif
}
HD static void orderedConnect(OrderedBatch w,U i){
 U ids[4],n=w.keys(i,ids);
 for(U j=0;j<n;j++){
   // Insert an incidence into the vertex's increasing list. Each
   // displaced key proceeds to a later slot, with no spinning on locks.
   U key=i*4+j,*slot=w.last+ids[j];
   for(;;){
     U prior=orderedMin(slot,key);if(prior==UINT32_MAX)break;
     slot=w.link(prior<key?prior:key);
     if(prior>key)key=prior;
   }
 }
}
HD static U orderedDegree(OrderedBatch w,U i){
 U ids[4],n=w.keys(i,ids),degree=0;
 for(U j=0;j<n;j++)degree+=w.last[ids[j]]!=i*4+j;
 return degree;
}
// Reachability in exact frozen candidate order. A no-hit row with no
// potentially changed predecessor is a proof of no effect, not a spatial
// approximation. Retain the original index/receipt ordering for all rows.
HD static U selfReachability(OrderedBatch w,U count){
 U active=0;
 for(U i=0;i<count;i++){
   U ids[4],n=w.keys(i,ids);auto& r=w.rows[i];
   bool needed=r.edgeEdge!=0;
   for(U j=0;j<n;j++)needed=needed||w.last[ids[j]]!=0;
   r.workBoundJ=needed?1:0;r.signedWorkJ=0;
   if(needed){active++;for(U j=0;j<n;j++)w.last[ids[j]]=1;}
   else {r.vertexFace=0;r.edgeEdge=0;r.uncertain=0;r.normalImpulseNs=0;r.maxCorrectionM=0;}
 }
 return active;
}
// Monotone earliest-mutation fixed point. A candidate is reachable iff
// its frozen inputs can contact or an earlier reachable candidate can
// write an incident vertex. Atomic minima are independent of GPU schedule;
// indices only decrease, and a whole-grid no-change round proves closure.
HD static U selfEarliest(U* key){
#ifdef __CUDA_ARCH__
 return atomicAdd(key,0u);
#else
 return *key;
#endif
}
HD static bool selfNeeded(OrderedBatch w,U i,const U* ids,U n){
 if(w.rows[i].edgeEdge)return true;
 for(U j=0;j<n;j++)if(selfEarliest(w.last+ids[j])<i)return true;
 return false;
}
HD static bool selfPropagate(OrderedBatch w,U i){
 U ids[4],n=w.keys(i,ids);
 if(!selfNeeded(w,i,ids,n))return false;
 bool changed=false;
 for(U j=0;j<n;j++)if(orderedMin(w.last+ids[j],i)>i)changed=true;
 return changed;
}
HD static void selfClassify(OrderedBatch w,U i){
 U ids[4],n=w.keys(i,ids);auto& r=w.rows[i];bool needed=selfNeeded(w,i,ids,n);
 r.workBoundJ=needed?1:0;r.signedWorkJ=0;
 if(!needed){r.vertexFace=0;r.edgeEdge=0;r.uncertain=0;r.normalImpulseNs=0;r.maxCorrectionM=0;}
}
HD static void orderedProject(OrderedBatch w,U i){
 auto q=w.pair(i);ContactStats r{};
 if(w.shared()){
   auto c=w.cross;c.a.report=&r;
   U mask=crossProjection(c,q.ids,q.split);w.crossPairs[i].mask=mask;
   for(U j=0;j<4;j++)if(mask&(1u<<j)){
     U v=q.ids[j];if((j<q.split?c.rankA:c.rankB)[v]==UINT32_MAX)
       orderedMin(w.last+v+(j<q.split?0:w.a.n),i);
   }
 }else{
   auto c=w.a;c.report=&r;
   bool needed=w.rows[i].edgeEdge!=0;
   for(U j=0;j<4;j++)needed=needed||w.last[q.ids[j]]!=0;
   if(needed){
     U changed=narrowContact(c,q.ids,q.split);
     for(U j=0;j<4;j++)if(changed&(1u<<j))w.last[q.ids[j]]=1;
     w.rows[i].signedWorkJ=1;
   }
 }
 // Never overwrite the concurrently consumed queue at rows[i].reserved.
 auto& out=w.rows[i];
 out.vertexFace=r.vertexFace;out.edgeEdge=r.edgeEdge;out.uncertain=r.uncertain;
 out.normalImpulseNs=r.normalImpulseNs;out.maxCorrectionM=r.maxCorrectionM;
}
HD static U orderedTouches(OrderedBatch w,U i){
 auto& q=w.crossPairs[i];U mask=0;
 for(U j=0;j<4;j++)if(q.mask&(1u<<j)){
   U v=q.ids[j]+(j<q.split?0:w.a.n);
   if(w.last[v]!=i)continue;
   bool duplicate=false;
   for(U k=0;k<j;k++)if((mask&(1u<<k))&&v==q.ids[k]+(k<q.split?0:w.a.n))duplicate=true;
   if(!duplicate)mask|=1u<<j;
 }
 return mask;
}

HD static void emitWindow(OrderedBatch w,U query,U start,U limit){
 U tile=query/128,base=w.counts[tile],end=base+w.offsets[query];
 U first=base+(query%128?w.offsets[query-1]:0);
 if(first==end||end<=start||first>=limit)return;
 U skip=start>first?start-first:0;
 orderedLeaves(w,query,true,skip,(end<limit?end:limit)-first,first+skip-start,!start);
}

#ifdef __CUDACC__
__global__ void kOrderedCount(OrderedBatch w){
 U i=blockIdx.x*128+threadIdx.x;
 bool stopped=w.shared()&&w.cross.measure&&w.a.report->reserved;
 U n=i<w.queries&&!stopped?orderedLeaves(w,i,false):0;
 uint64_t end=orderedScan128(n);
 if(i<w.queries)w.offsets[i]=U(end);
 if(threadIdx.x==127)w.counts[blockIdx.x]=end>UINT32_MAX?UINT32_MAX:U(end);
}
__global__ void kOrderedPrefix(OrderedBatch w){
 __shared__ uint64_t carry;
 U tiles=1+(w.queries-1)/128;
 if(!threadIdx.x)carry=0;
 __syncthreads();
 for(U base=0;base<tiles;base+=128){
   U i=base+threadIdx.x,n=i<tiles?w.counts[i]:0;
   uint64_t end=carry+orderedScan128(n);
   if(i<tiles)w.counts[i]=U(end-n);
   __syncthreads();
   if(threadIdx.x==127)carry=end;
   __syncthreads();
 }
 if(!threadIdx.x){
   uint64_t count=w.shared()||*w.active?carry:0;
   *w.overflow=count>=UINT32_MAX;
   *w.count=*w.overflow?0:U(count);
 }
}
__global__ void kOrderedEmit(OrderedBatch w){
 U i=blockIdx.x*128+threadIdx.x,n=*w.count;
 if(n&&i<w.queries)emitWindow(w,i,0,n<w.capacity?n:w.capacity);
}

// Only actual impulses participate in the original left fold. Integer
// counts and maxima are combined in parallel. Ranks use the first contact
// in input order, independent of the order lanes finished projection.
__device__ static void orderedReceipts(OrderedBatch w,U count){
 __shared__ double impulses[128],correction[128];
 __shared__ U sequence,live,faces[128],edges[128],uncertain[128],touched[128],reachable[128];
 U lane=threadIdx.x;
 if(!lane)sequence=w.shared()?*w.cross.clock:0;
 bool measure=!w.shared()||w.cross.measure;
 double impulse=lane==0&&measure?w.a.report->normalImpulseNs:0,maxDepth=0;
 U vf=0,ee=0,unknown=0,any=0,actual=0,reached=0;
 __syncthreads();
 for(U base=0;base<count;base+=128){
   U i=base+lane;
   if(w.shared()){
     U mask=i<count?orderedTouches(w,i):0,n=__popc(mask);
     U end=sequence+U(orderedScan128(n));
     if(mask){
       auto& q=w.crossPairs[i];U rank=end-n;
       for(U j=0;j<4;j++)if(mask&(1u<<j))(j<q.split?w.cross.rankA:w.cross.rankB)[q.ids[j]]=rank++;
     }
     if(i<count)any|=w.crossPairs[i].mask;
     __syncthreads();
     if(lane==127)sequence=end;
     __syncthreads();
   }
   if(measure){
     double term=0;
     if(i<count){
       auto& r=w.rows[i];if(!w.shared()&&measureOrdered){actual+=U(r.signedWorkJ);reached+=U(r.workBoundJ);}vf+=r.vertexFace;ee+=r.edgeEdge;unknown+=r.uncertain;
       maxDepth=maxd(maxDepth,r.maxCorrectionM);term=r.normalImpulseNs;
     }
     U pos=U(orderedScan128(term!=0));
     if(term!=0)impulses[pos-1]=term;
     if(lane==127)live=pos;
     __syncthreads();
     if(!lane)for(U k=0;k<live;k++)impulse+=impulses[k];
     __syncthreads();
   }
 }
 correction[lane]=maxDepth;faces[lane]=vf;edges[lane]=ee;uncertain[lane]=unknown;touched[lane]=w.shared()?any:actual;reachable[lane]=reached;
 __syncthreads();
 for(U d=64;d;d/=2){
   if(lane<d){
     correction[lane]=maxd(correction[lane],correction[lane+d]);
     faces[lane]+=faces[lane+d];edges[lane]+=edges[lane+d];uncertain[lane]+=uncertain[lane+d];if(w.shared())touched[lane]|=touched[lane+d];else {touched[lane]+=touched[lane+d];reachable[lane]+=reachable[lane+d];}
   }
   __syncthreads();
 }
 if(!lane){
   if(w.shared()){*w.cross.clock=sequence;if(touched[0])*w.cross.touched=1;}
   else if(measureOrdered){orderedCounters[14]+=reachable[0];orderedCounters[15]+=count-reachable[0];orderedCounters[16]+=touched[0];}
   if(measure){
     auto& r=*w.a.report;r.normalImpulseNs=impulse;r.maxCorrectionM=maxd(r.maxCorrectionM,correction[0]);
     r.vertexFace+=faces[0];r.edgeEdge+=edges[0];r.uncertain+=uncertain[0];
   }
 }
}

// Consume a dependency graph without a device/host rendezvous per level.
// A countdown becomes zero exactly once. Fences before and after its RMW
// publish preceding coordinate stores before the next narrow phase. A
// lane follows one successor immediately, enqueuing only additional fanout.
template<class Group>
__device__ static void orderedApply(Group grid,OrderedBatch w,bool edges){
 U rank=grid.thread_rank(),stride=grid.size();
 if(!rank)countSchedule(w.shared()?1:0,*w.count,w.capacity,*w.overflow);
 if(*w.overflow){
   if(!rank){if(w.shared())orderedCross(w.cross,edges);else orderedSelf(w.a);}
   return;
 }
 U total=*w.count;
 for(U start=0;start<total;){
   U count=total-start<w.capacity?total-start:w.capacity;
   if(start){
     for(U i=rank;i<w.queries;i+=stride)emitWindow(w,i,start,start+count);
     grid.sync();
   }
   unsigned long long stamp=0;
   if(!rank&&!w.shared()&&measureOrdered)stamp=clock64();
   if(!w.shared()){
     for(U i=rank;i<w.vertices();i+=stride)w.last[i]=UINT32_MAX;
     grid.sync();
     for(;;){
       if(!rank)*w.active=0;
       grid.sync();
       bool changed=false;
       for(U i=rank;i<count;i+=stride)changed=selfPropagate(w,i)||changed;
       if(changed)atomicExch(w.active,1u);
       grid.sync();
       bool again=*w.active!=0;
       grid.sync();
       if(!rank&&measureOrdered)orderedCounters[23]++;
       if(!again)break;
     }
     for(U i=rank;i<count;i+=stride)selfClassify(w,i);
     grid.sync();
     if(!rank&&measureOrdered){orderedCounters[19]+=clock64()-stamp;stamp=clock64();}
   }
   if(!rank)*w.tail=0;
   for(U i=rank;i<w.vertices();i+=stride)w.last[i]=UINT32_MAX;
   for(U i=rank;i<count;i+=stride){
     for(U j=0;j<4;j++)*w.link(4*i+j)=UINT32_MAX;
   }
   grid.sync();
   // Insert later incidences first so a sequentially scheduled run
   // prepends at the head instead of repeatedly chasing its whole list.
   for(U i=rank;i<count;i+=stride){U row=count-1-i;if(w.shared()||w.rows[row].workBoundJ)orderedConnect(w,row);}
   grid.sync();
   for(U i=rank;i<count;i+=stride){
     if(!w.shared()&&!w.rows[i].workBoundJ)continue;
     U degree=orderedDegree(w,i);w.rows[i].vertexFace=degree;
     if(!degree)w.rows[atomicAdd(w.tail,1u)].reserved=i;
   }
   grid.sync();
   for(U i=rank;i<w.vertices();i+=stride)w.last[i]=w.shared()?UINT32_MAX:0;
   grid.sync();
   if(!rank&&!w.shared()&&measureOrdered){orderedCounters[20]+=clock64()-stamp;stamp=clock64();}
   U first=0,end=*w.tail;
   while(first<end){
     if(!rank&&!w.shared()&&measureOrdered){orderedCounters[17]++;auto width=static_cast<unsigned long long>(end-first);if(width>orderedCounters[18])orderedCounters[18]=width;}
     grid.sync();
     for(U pos=first+rank;pos<end;pos+=stride){
       U head=w.rows[pos].reserved;
       while(head!=UINT32_MAX){
         orderedProject(w,head);
         __threadfence();
         U next=UINT32_MAX;
         for(U j=0;j<4;j++){
           U key=*w.link(4*head+j);if(key==UINT32_MAX)continue;
           U successor=key/4;
           if(atomicSub(&w.rows[successor].vertexFace,1u)==1){
             if(next==UINT32_MAX)next=successor;
             else w.rows[atomicAdd(w.tail,1u)].reserved=successor;
           }
         }
         __threadfence();
         head=next;
       }
     }
     grid.sync();
     first=end;end=*w.tail;
   }
   if(!rank&&!w.shared()&&measureOrdered){orderedCounters[21]+=clock64()-stamp;stamp=clock64();}
   if(!blockIdx.x)orderedReceipts(w,count);
   grid.sync();
   if(!rank&&!w.shared()&&measureOrdered)orderedCounters[22]+=clock64()-stamp;
   start+=count;
 }
}
__global__ void kApplyLayers(OrderedBatch w){orderedApply(cooperative_groups::this_grid(),w,false);}
__global__ void kApplyCrossGraph(OrderedBatch w,bool edges){orderedApply(cooperative_groups::this_grid(),w,edges);}
__global__ void kApplyContactBlock(OrderedBatch w,bool edges){orderedApply(cooperative_groups::this_thread_block(),w,edges);}
#endif
