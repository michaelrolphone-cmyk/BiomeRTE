// Ordered, device-resident broad phase and conflict-layer capsule CCD.
// Candidate geometry is the same frozen swept-point bounds as serial
// projectKinematicCapsules. Endpoint proximity and CCD still evaluate
// the live preceding Gauss-Seidel positions, not the broad-phase pose.
// Each layer is independent on all mutable cloth nodes. Force/work and
// tactile ranks are reduced in the exact original capsule/primitive order.
struct CapsuleCandidate { U shape,primitive,kind,level; U touches; double impulse,signedWork; };
struct CapsuleWorkspace {
 U queries,tiles,blocks,capacity;
 Bounds* primitives;Bounds* tilesBounds;U* counts;U* offsets;CapsuleCandidate* rows;
 U* last;U* levelOffsets;U* levelOrder;U* levelCursor;ContactPlan* plan;
};
HD static bool capsuleSphere(const CapsuleInput& s){return exactly(s.a,s.b)&&exactly(s.oldA,s.oldB);}
HD static Bounds capsulePrimitiveBounds(CapsuleScene s,U primitive){
 if(primitive<s.faces)return primitiveBounds(s,s.materialFaces[primitive].idx,3);
 U i=primitive-s.faces,ids[]={s.materialEdges[i].a,s.materialEdges[i].b};return primitiveBounds(s,ids,2);
}
HD static Bounds capsuleEmptyBounds(){return {{INFINITY,INFINITY,INFINITY},{-INFINITY,-INFINITY,-INFINITY}};}
HD static bool capsuleTileAdmitted(CapsuleScene s,CapsuleWorkspace w,U shape,U tile){
 return (!s.admitted||s.admitted[shape])&&overlap(w.tilesBounds[tile],s.bodies[shape].bounds);
}
HD static void capsuleEmit(U faces,U shape,U primitive,U count,CapsuleCandidate* row){
 if(primitive<faces){
   row[0]={shape,primitive,0,0,0,0,0};
   if(count==2)row[1]={shape,primitive,1,0,0,0,0};
 }else row[0]={shape,primitive-faces,2,0,0,0,0};
}
HD static U capsuleQuery(CapsuleScene s,U query,CapsuleCandidate* row=nullptr,const Bounds* frozen=nullptr){
 U perShape=s.faces+s.edges;
 U shape=query/perShape,primitive=query%perShape;
 if(s.admitted&&!s.admitted[shape])return 0;
 const CapsuleInput& c=s.bodies[shape];bool sphere=capsuleSphere(c);
 if(primitive>=s.faces&&sphere)return 0;
 if(!overlap(frozen?frozen[primitive]:capsulePrimitiveBounds(s,primitive),c.bounds))return 0;
 U count=primitive<s.faces&&!sphere?2:1;
 if(row)capsuleEmit(s.faces,shape,primitive,count,row);
 return count;
}
// Eight words hold the two count bits of each lane in a 128-item tile.
// The projection order scratch is idle until emission has finished.
HD static U capsuleCachedCount(const U* mask,U lane){
 U shift=lane%32,warp=lane/32;
 return ((mask[warp]>>shift)&1u)+((mask[warp+4]>>shift)&1u);
}
HD static U capsuleNodes(CapsuleScene s,CapsuleCandidate row,U* ids){
 if(row.kind==2){ids[0]=s.materialEdges[row.primitive].a;ids[1]=s.materialEdges[row.primitive].b;return 2;}
 for(U i=0;i<3;i++)ids[i]=s.materialFaces[row.primitive].idx[i];
 return 3;
}
HD static void capsulePrefix(CapsuleWorkspace w){
 uint64_t sum=0;w.offsets[0]=0;*w.plan=ContactPlan{};
 for(U i=0;i<w.blocks;i++){
   sum+=w.counts[i];if(sum>w.capacity){w.plan->overflow=1;return;}
   w.offsets[i+1]=U(sum);
 }
 w.plan->count=U(sum);
}
HD static void capsuleLayers(CapsuleScene s,CapsuleWorkspace w){
 if(w.plan->overflow)return;
 U count=w.plan->count,levels=0;
 for(U i=0;i<s.n;i++)w.last[i]=0;
 for(U i=0;i<=count+1;i++)w.levelOffsets[i]=0;
 for(U i=0;i<count;i++){
   auto& row=w.rows[i];U ids[3],n=capsuleNodes(s,row,ids),level=1;
   for(U j=0;j<n;j++)if(s.inv[ids[j]])level=level>w.last[ids[j]]?level:w.last[ids[j]]+1;
   for(U j=0;j<n;j++)if(s.inv[ids[j]])w.last[ids[j]]=level;
   row.level=level;levels=levels>level?levels:level;w.levelOffsets[level+1]++;
 }
 for(U i=1;i<=levels+1;i++)w.levelOffsets[i]+=w.levelOffsets[i-1];
 for(U i=0;i<=levels;i++)w.levelCursor[i]=w.levelOffsets[i];
 for(U i=0;i<count;i++)w.levelOrder[w.levelCursor[w.rows[i].level]++]=i;
 w.plan->levels=levels;
}
HD static void applyCapsuleCandidate(CapsuleScene s,CapsuleCandidate& row){
 const CapsuleInput& c=s.bodies[row.shape];U ids[3],n=capsuleNodes(s,row,ids);
 Vec a=row.kind==1?c.b:c.a,old=row.kind==1?c.oldB:c.oldA;
 if(row.kind!=2&&!capsuleSphere(c)&&!endpointNear(s,ids,a,old,c.radius+s.radius+1e-8))return;
 ContactStats receipt{};
 row.touches=capsuleProjection(s,c,ids,4-n,a,old,receipt);
 row.impulse=receipt.normalImpulseNs;row.signedWork=receipt.signedWorkJ;
}
HD static void reduceCapsuleCandidates(CapsuleScene s,CapsuleWorkspace w){
 if(w.plan->overflow)return;
 ContactStats report{};U i=0;
 for(U j=0;j<s.count;j++){
   if(s.admitted&&!s.admitted[j])continue;
   const CapsuleInput& c=s.bodies[j];double before=report.normalImpulseNs;
   while(i<w.plan->count&&w.rows[i].shape==j){
     const auto& r=w.rows[i++];report.normalImpulseNs+=r.impulse;
     if(r.signedWork)report.signedWorkJ+=r.signedWork;
     if(r.touches){U ids[3],n=capsuleNodes(s,r,ids);for(U k=0;k<n;k++)if(r.touches&(1u<<k))touchKinematic(s,c.group,ids[k]);}
   }
   double speed=maxd(sqrt((c.a-c.oldA).sq()),sqrt((c.b-c.oldB).sq()))/s.dt;
   report.workBoundJ+=(report.normalImpulseNs-before)*hypot(1.0,s.muS)*speed;
 }
 s.result->force+=report.normalImpulseNs/s.dt;
 s.result->work+=report.workBoundJ;s.result->signedWork+=report.signedWorkJ;
}
#ifdef __CUDACC__
__device__ U measureCapsuleSchedule=0;
__device__ unsigned long long capsuleScheduleCounters[5]{};
// Exact union of each original contiguous primitive tile. A disjoint
// tile cannot contain a candidate: this skips entire groups without
// changing the conservative broad-phase domain or primitive order.
__global__ void kCapsuleFreezeBounds(CapsuleScene s,CapsuleWorkspace w){
 __shared__ Bounds bounds[128];U lane=threadIdx.x;size_t i=size_t(blockIdx.x)*128+lane;
 Bounds b=i<size_t(s.faces)+s.edges?capsulePrimitiveBounds(s,U(i)):capsuleEmptyBounds();
 if(i<size_t(s.faces)+s.edges)w.primitives[i]=b;bounds[lane]=b;__syncthreads();
 for(U k=64;k;k/=2){if(lane<k)bounds[lane]=joinBounds(bounds[lane],bounds[lane+k]);__syncthreads();}
 if(!lane)w.tilesBounds[blockIdx.x]=bounds[0];
}
__global__ void kCapsuleBroadCount(CapsuleScene s,CapsuleWorkspace w){
 __shared__ U count[128];U lane=threadIdx.x,shape=blockIdx.x/w.tiles,tile=blockIdx.x%w.tiles;
 if(!capsuleTileAdmitted(s,w,shape,tile)){if(!lane)w.counts[blockIdx.x]=0;return;}
 size_t i=size_t(tile)*128+lane,per=size_t(s.faces)+s.edges;
 U n=i<per?capsuleQuery(s,U(size_t(shape)*per+i),nullptr,w.primitives):0;
 if(w.blocks<=w.capacity/8){
   U first=__ballot_sync(0xffffffffu,n>0),second=__ballot_sync(0xffffffffu,n==2);
   if(lane%32==0){U* mask=w.levelOrder+8*blockIdx.x;mask[lane/32]=first;mask[lane/32+4]=second;}
 }
 count[lane]=n;__syncthreads();
 for(U k=64;k;k/=2){if(lane<k)count[lane]+=count[lane+k];__syncthreads();}
 if(!lane)w.counts[blockIdx.x]=count[0];
}
__global__ void kCapsulePrefix(CapsuleWorkspace w){capsulePrefix(w);}
__global__ void kCapsuleEmit(CapsuleScene s,CapsuleWorkspace w){
 if(w.plan->overflow||!w.counts[blockIdx.x])return;
 __shared__ U scan[128];U lane=threadIdx.x,shape=blockIdx.x/w.tiles,tile=blockIdx.x%w.tiles;
 size_t i=size_t(tile)*128+lane,per=size_t(s.faces)+s.edges;
 U count=w.blocks<=w.capacity/8?capsuleCachedCount(w.levelOrder+8*blockIdx.x,lane):
   i<per?capsuleQuery(s,U(size_t(shape)*per+i),nullptr,w.primitives):0;
 scan[lane]=count;__syncthreads();
 for(U d=1;d<128;d*=2){U prior=lane>=d?scan[lane-d]:0;__syncthreads();scan[lane]+=prior;__syncthreads();}
 if(count)capsuleEmit(s.faces,shape,U(i),count,w.rows+w.offsets[blockIdx.x]+scan[lane]-count);
}
__global__ void kCapsuleLayers(CapsuleScene s,CapsuleWorkspace w){
 capsuleLayers(s,w);
 if(measureCapsuleSchedule){
   capsuleScheduleCounters[0]++;capsuleScheduleCounters[1]+=w.plan->count;
   if(w.plan->levels>capsuleScheduleCounters[2])capsuleScheduleCounters[2]=w.plan->levels;
   capsuleScheduleCounters[3]+=w.plan->overflow;
 }
}
__global__ void kCapsuleApply(CapsuleScene s,CapsuleWorkspace w){
 auto grid=cooperative_groups::this_grid();U rank=grid.thread_rank(),size=grid.size();
 if(w.plan->overflow){if(!rank)projectKinematicCapsules(s);return;}
 for(U l=1;l<=w.plan->levels;l++){
   for(U k=w.levelOffsets[l]+rank;k<w.levelOffsets[l+1];k+=size)applyCapsuleCandidate(s,w.rows[w.levelOrder[k]]);
   grid.sync();
 }
}
__global__ void kCapsuleReduce(CapsuleScene s,CapsuleWorkspace w){reduceCapsuleCandidates(s,w);}
#endif

#if defined(BIOME_CAPSULE_LAYER_REFERENCE) && !defined(__CUDACC__)
static void capsuleLayerReference(CapsuleScene s,U capacity){
 const size_t primitives=size_t(s.faces)+s.edges;
 if(!capacity||!primitives||primitives>UINT32_MAX||s.count>UINT32_MAX/primitives){projectKinematicCapsules(s);return;}
 U queries=U(primitives*s.count),tiles=U((primitives+127)/128),blocks=U(size_t(tiles)*s.count);
 std::vector<U> counts(blocks),offsets(size_t(blocks)+1);ContactPlan plan{};
 std::vector<Bounds> frozen(primitives),tileBounds(tiles,capsuleEmptyBounds());
 for(U i=0;i<primitives;i++){frozen[i]=capsulePrimitiveBounds(s,i);tileBounds[i/128]=joinBounds(tileBounds[i/128],frozen[i]);}
 CapsuleWorkspace w{queries,tiles,blocks,capacity,frozen.data(),tileBounds.data(),counts.data(),offsets.data(),nullptr,nullptr,nullptr,nullptr,nullptr,&plan};
 auto forTile=[&](U b,auto visit){U shape=b/tiles,tile=b%tiles;if(!capsuleTileAdmitted(s,w,shape,tile))return;
   for(size_t i=size_t(tile)*128;i<primitives&&i<size_t(tile+1)*128;i++)visit(U(size_t(shape)*primitives+i));};
 for(U b=0;b<blocks;b++)forTile(b,[&](U i){counts[b]+=capsuleQuery(s,i,nullptr,w.primitives);});
 capsulePrefix(w);if(plan.overflow){std::fprintf(stderr,"capsule-layer proof: overflow=1\n");projectKinematicCapsules(s);return;}
 std::vector<CapsuleCandidate> rows(plan.count);std::vector<U> last(s.n),levels(size_t(plan.count)+2),order(plan.count),cursor(size_t(plan.count)+1);
 w.rows=rows.data();w.last=last.data();w.levelOffsets=levels.data();w.levelOrder=order.data();w.levelCursor=cursor.data();
 for(U b=0;b<blocks;b++){U out=offsets[b];if(counts[b])forTile(b,[&](U i){out+=capsuleQuery(s,i,out<plan.count?rows.data()+out:nullptr,w.primitives);});if(out!=offsets[b+1])throw std::runtime_error("Capsule candidate count changed");}
 capsuleLayers(s,w);
 std::fprintf(stderr,"capsule-layer proof: rows=%u levels=%u overflow=%u\n",plan.count,plan.levels,plan.overflow);
 for(U l=1;l<=plan.levels;l++)for(U k=levels[l];k<levels[l+1];k++)applyCapsuleCandidate(s,rows[order[k]]);
 reduceCapsuleCandidates(s,w);
}
#endif
