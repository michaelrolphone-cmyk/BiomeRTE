// Only true accepted contact observations are gathered from the numerical
// device. Dense per-node reaction/rank arrays stay with their owning scene.
struct OuterHit {U type,group,node,rank;};
struct ContactReceipt {double force;U count,invalid;};
struct OuterContactScene {
 U n,roots,occupancyCount,capsuleGroups,skinActive,owner,owners,ownerOffset,allN;
 const double* rigid;const Support* support;const U* occupancyRoots;const U* occupancyRanks;
 const U* capsuleRanks;const KinematicStats* capsule;const U* skinRanks;const KinematicStats* skin;
 const U* crossRanks;const U* touched;OuterHit* hits;U capacity;ContactReceipt* receipt;
};
HD static void appendOuter(OuterContactScene s,ContactReceipt& r,OuterHit hit){
 if(r.count==UINT32_MAX){r.invalid=1;return;}
 if(r.count<s.capacity)s.hits[r.count]=hit;r.count++;
}
HD static bool validKinematic(KinematicStats r){
 return isFinite(r.force)&&r.force>=0&&isFinite(r.work)&&r.work>=0&&isFinite(r.signedWork);
}
HD static void gatherOuterContacts(OuterContactScene s){
 ContactReceipt r{};
 // Preserve the exact original node-major force summation and rigid /
 // floor hit ordering. No parallel floating point reassociation.
 for(U i=0;i<s.n;i++){
   for(U j=0;j<s.roots;j++){
     double f=s.rigid[size_t(j)*s.n+i];if(!(f>=0))continue;
     if(!isFinite(f)){r.invalid=1;continue;}r.force+=f;
     bool occupancy=false;for(U k=0;k<s.occupancyCount;k++)if(s.occupancyRoots[k]==j){occupancy=true;break;}
     if(!occupancy)appendOuter(s,r,{0,j,i,0});
   }
   double f=s.support[i].force;if(f){
     if(!isFinite(f)||f<=0){r.invalid=1;continue;}
     r.force+=f;appendOuter(s,r,{1,0,i,0});
   }
 }
 // Per-group ranks are copied only for actual touches; the caller
 // stable-sorts these sparse witnesses by rank, exactly as before.
 for(U j=0;j<s.occupancyCount;j++)for(U i=0;i<s.n;i++){
   U rank=s.occupancyRanks[size_t(j)*s.n+i];if(rank!=UINT32_MAX)appendOuter(s,r,{5,s.occupancyRoots[j],i,rank});
 }
 if(s.capsule){
   auto k=*s.capsule;if(!validKinematic(k))r.invalid=1;r.force+=k.force;
   for(U j=0;j<s.capsuleGroups;j++)for(U i=0;i<s.n;i++){
     U rank=s.capsuleRanks[size_t(j)*s.n+i];if(rank!=UINT32_MAX)appendOuter(s,r,{2,j,i,rank});
   }
 }
 if(s.skinActive){
   auto k=*s.skin;if(!validKinematic(k))r.invalid=1;r.force+=k.force;
   for(U i=0;i<s.n;i++)if(s.skinRanks[i]!=UINT32_MAX)appendOuter(s,r,{3,0,i,s.skinRanks[i]});
 }
 for(U j=0;j<s.owners;j++)if(j!=s.owner){
   bool touched=s.touched[size_t(s.owner)*s.owners+j]||s.touched[size_t(j)*s.owners+s.owner];
   if(!touched)continue;U before=r.count;
   for(U i=0;i<s.n;i++){
     U rank=s.crossRanks[size_t(j)*s.allN+s.ownerOffset+i];
     if(rank!=UINT32_MAX)appendOuter(s,r,{4,j,i,rank});
   }
   if(before==r.count)appendOuter(s,r,{4,j,UINT32_MAX,0});
 }
 if(!isFinite(r.force))r.invalid=1;*s.receipt=r;
}
// Scalar adaptive work receipt: no per-owner reaction/energy readback.
// The authoritative outer policy still chooses its real rollback branch;
// its energy/work comparison is now reduced on the numerical device in
// exactly the original owner order, with no reordered arithmetic.
struct OuterTrialWork {double capWork,kinematicWork,end,work,gain,handleWork;};
struct OuterWorkOwner {const Control* control;const KinematicStats* capsule;const KinematicStats* skin;OuterTrialWork* out;};
struct OuterWorkFinish {const DrivenWork* driven;const double* potential;double start;OuterTrialWork* out;};
HD static void addOuterWork(OuterWorkOwner a){
 auto c=a.capsule?*a.capsule:KinematicStats{},s=a.skin?*a.skin:KinematicStats{};
 a.out->capWork+=c.signedWork;a.out->kinematicWork+=c.work+s.work;a.out->end+=a.control->newEnergy;
}
HD static void finishOuterWork(OuterWorkFinish a){
 auto d=a.driven?*a.driven:DrivenWork{};
 a.out->end+=a.potential?*a.potential:0;
 a.out->work=d.positive+a.out->kinematicWork;
 a.out->gain=a.out->end-a.start-a.out->work;a.out->handleWork=d.signedWork;
}
#ifdef __CUDACC__
__global__ void kOuterWorkOwner(OuterWorkOwner a){addOuterWork(a);}
__global__ void kOuterWorkFinish(OuterWorkFinish a){finishOuterWork(a);}
#endif

// Flatten node-major rigid and support entries, then compact each ranked
// stream in the same group-major order used by gatherOuterContacts. A zero
// rigid reaction is a contact even though it adds no force. Occupancy
// reactions contribute force here, but hits only in the later ranked pass.
struct OuterEntry {OuterHit hit;double force;U present,invalid;};
HD static OuterEntry outerReaction(OuterContactScene s,size_t index){
 const size_t columns=size_t(s.roots)+1;U i=U(index/columns),j=U(index%columns);
 if(i>=s.n)return {};
 if(j==s.roots){
   double f=s.support[i].force;if(!f)return {};
   if(!isFinite(f)||f<=0)return {{},0,0,1};
   return {{1,0,i,0},f,1,0};
 }
 double f=s.rigid[size_t(j)*s.n+i];
 if(!(f>=0))return {};
 if(!isFinite(f))return {{},0,0,1};
 for(U k=0;k<s.occupancyCount;k++)if(s.occupancyRoots[k]==j)return {{},f,0,0};
 return {{0,j,i,0},f,1,0};
}
HD static OuterEntry outerRank(const U* ranks,U type,U group,U i){
 U rank=ranks[i];
 return {{type,group,i,rank},0,U(rank!=UINT32_MAX),0};
}
#ifdef __CUDACC__
// A packed scan needs one byte per count (at most 128 in either
// column). Preserve addition order for nonzero binary64 terms; the
// floating-point recurrence is the only dependent force operation.
template<bool reaction>
__device__ static void compactOuterTile(OuterContactScene s,OuterEntry e,ContactReceipt& r){
 __shared__ U total;
 __shared__ double terms[128];
 U lane=threadIdx.x,live=U(reaction&&e.force!=0);
 U offset=U(orderedScan128((live<<8)+e.present));
 if(lane==127)total=offset;
 if(live)terms[(offset>>8)-1]=e.force;
 if(e.present){
   uint64_t pos=uint64_t(r.count)+(offset&255)-1;
   if(pos<s.capacity)s.hits[pos]=e.hit;
 }
 if(__syncthreads_or(e.invalid))r.invalid=1;
 U n=total&255;
 if(n>UINT32_MAX-r.count){r.count=UINT32_MAX;r.invalid=1;}
 else r.count+=n;
 if(reaction&&!lane)for(U i=0;i<(total>>8);i++)r.force+=terms[i];
 __syncthreads();
}
__device__ static void compactOuterRanks(OuterContactScene s,ContactReceipt& r,const U* ranks,U type,U group){
 for(size_t start=0;start<s.n;start+=128){
   size_t i=start+threadIdx.x;
   compactOuterTile<false>(s,i<s.n?outerRank(ranks,type,group,U(i)):OuterEntry{},r);
 }
}
__global__ void kOuterContacts(OuterContactScene s){
 ContactReceipt r{};U lane=threadIdx.x;
 const size_t entries=size_t(s.n)*(size_t(s.roots)+1);
 for(size_t start=0;start<entries;start+=128){
   size_t index=start+lane;
   compactOuterTile<true>(s,index<entries?outerReaction(s,index):OuterEntry{},r);
 }
 for(U j=0;j<s.occupancyCount;j++)compactOuterRanks(s,r,s.occupancyRanks+size_t(j)*s.n,5,s.occupancyRoots[j]);
 if(s.capsule){
   if(!lane){auto k=*s.capsule;if(!validKinematic(k))r.invalid=1;r.force+=k.force;}
   for(U j=0;j<s.capsuleGroups;j++)compactOuterRanks(s,r,s.capsuleRanks+size_t(j)*s.n,2,j);
 }
 if(s.skinActive){
   if(!lane){auto k=*s.skin;if(!validKinematic(k))r.invalid=1;r.force+=k.force;}
   compactOuterRanks(s,r,s.skinRanks,3,0);
 }
 for(U j=0;j<s.owners;j++)if(j!=s.owner){
   if(!s.touched[size_t(s.owner)*s.owners+j]&&!s.touched[size_t(j)*s.owners+s.owner])continue;
   U before=r.count;
   compactOuterRanks(s,r,s.crossRanks+size_t(j)*s.allN+s.ownerOffset,4,j);
   if(before==r.count){
     // A real cross contact can have no movable vertex on this owner.
     if(!lane)appendOuter(s,r,{4,j,UINT32_MAX,0});
     else if(r.count!=UINT32_MAX)r.count++;
   }
 }
 if(!lane){if(!isFinite(r.force))r.invalid=1;*s.receipt=r;}
}
#endif
