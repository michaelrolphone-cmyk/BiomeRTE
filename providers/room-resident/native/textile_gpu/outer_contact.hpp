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
#ifdef __CUDACC__
__global__ void kOuterContacts(OuterContactScene s){gatherOuterContacts(s);}
#endif
