// The existing adaptive work policy, executed on the native worker.
// Its first admitted domain is a single article with fully declarative
// mesh contacts, moving capsules and driven attachment targets. Only actual accepted
// observations/final geometry cross the caller boundary. A positive
// unresolved work residual is NOT a successful native outer proposal.
struct NativeOuterReceipt {
 U magic,accepted,substeps,retries,iterationRetries,maxSweeps,trials,sweeps;
 double end,netResidual,tolerance,kernelMs,workBound,capsuleWork,handleWork;U metalDescents,reserved;double unresolved;
};
static_assert(sizeof(NativeOuterReceipt)==104);
struct OuterObservation {double from,to,force;std::vector<OuterHit> hits;};
struct OuterMemory {};struct OuterSkinOrdering {};struct OuterFineHistory {};
struct NativeOuter {
 Worker& w;CoupledWorker* coupled=nullptr;Header h{};
 NativeOuterReceipt report{MAGIC,0,0,0,0,0,0,0,0,0,0,0};
 std::vector<OuterObservation> observations;
 // Scratch persists for this worker, but a new trial still zeroes its
 // own receipt/work state and only the exact emitted hit prefix is read.
 Buffer<OuterHit>& compactHits=w.compactHits;
 Buffer<ContactReceipt>& compactReceipt=w.compactReceipt;
 Buffer<OuterTrialWork>& trialWork=w.trialWork;
 double energy=0,initial=0,unresolved=0,fullDt=0;
 U maxDepth=7;bool prefer=false,fullMetal=true;
 std::vector<Reply> last;
 constexpr static U original=UINT32_MAX;
 struct Trial {std::vector<Reply> reply;double gain=INFINITY,end=INFINITY;U passes=0;double work=0,capsuleWork=0,handleWork=0;};
 NativeOuter(Worker& worker):w(worker){}
 NativeOuter(CoupledWorker& owner):w(*owner.pieces.front()),coupled(&owner){}
 U count()const{return coupled?U(coupled->pieces.size()):1;}
 Worker& item(U i){return coupled?*coupled->pieces[i]:w;}
 bool pending()const{return coupled?coupled->pending:w.pending;}
 void restore(U token){if(coupled)coupled->pending=false;for(U i=0;i<count();i++){auto& p=item(i);p.pending=false;p.restoreOuter(token);}}
 bool saveAll(U token){bool valid=true;for(U i=0;i<count();i++)valid=item(i).saveOuter(token)&&valid;return valid;}
 void save(U token){if(!saveAll(token))throw OuterMemory{};}
 void commit(){if(coupled)coupled->commit(true);else w.commit();}
 static Header embedded(){HostScope cost(HostPhase::Input,sizeof(Header));Header r{};require(fread(&r,sizeof(r),1,stdin)==1&&r.magic==MAGIC,"Missing native outer interval");return r;}
 Trial trial(double seconds,U passes,double start,double from,double to){
   Header r=h;r.dt=seconds;r.passes=passes;
   r.f=(h.f&2)|((!r.h&&!w.links.n&&w.onContinuousFloor())?1:0);
   for(U i=0;i<count();i++){auto& p=item(i);p.resetIntervalConstraints();p.fine.trialOuter();p.updateOuterCapsules(from,to);if(!p.updateOuterSkin(from,to))throw OuterSkinOrdering{};}
   const DrivenWork* d=nullptr;
   std::vector<Reply> x;
   if(coupled){
     auto& shared=coupled->shared;shared.links.copy(shared.initialLinks);coupled->gather(true);d=shared.queueDriven(from,to,coupled->joinedP.data);
     x=coupled->stepPrepared(r);
   }else{d=w.queueDriven(from,to);x.push_back(w.stepPrepared(r));}
   report.trials++;report.sweeps+=passes;report.kernelMs+=x.front().deviceMs;for(U i=0;i<count();i++){report.metalDescents+=x[i].reserved&0x7fffffffu;fullMetal=fullMetal&&bool(x[i].reserved&0x80000000u);item(i).keepOuterEnvelope();}
   if(std::any_of(x.begin(),x.end(),[](auto& row){return row.status!=0;})||!pending())return {x,INFINITY,INFINITY,passes};
   if(!trialWork.n)trialWork.allocate(1);
   auto& potentialOwner=coupled?coupled->shared:w;
   if(potentialOwner.links.n&&!potentialOwner.linkPotentialValue.n)potentialOwner.linkPotentialValue.allocate(1);
   GPU_PROFILE(OuterWork);OuterTrialWork total{};
#ifdef __CUDACC__
   check(cudaMemsetAsync(trialWork.data,0,sizeof(OuterTrialWork),stream));
#elif defined(BIOME_METAL)
   *trialWork.data={};
   MetalRuntime::Batch batch(metalRuntime(),false,true);
#else
   *trialWork.data={};
#endif
   for(U i=0;i<count();i++){
     auto& p=item(i);OuterWorkOwner row{p.ctl.data,p.capsuleProtocol?p.capsuleStats.data:nullptr,p.skinProtocol?p.skinStats.data:nullptr,trialWork.data};
#ifdef __CUDACC__
     {kOuterWorkOwner<<<1,1,0,stream>>>(row);traceLaunch("kOuterWorkOwner");}
#elif defined(BIOME_METAL)
     metalRuntime().outerWorkOwner(row);
#else
     addOuterWork(row);
#endif
   }
   const double* potential=nullptr;
   if(coupled){coupled->gather(false);potential=coupled->shared.queueLinkPotential(seconds,coupled->joinedP.data);}
   else potential=w.queueLinkPotential(seconds);
   OuterWorkFinish finish{d,potential,start,trialWork.data};
#ifdef __CUDACC__
   {kOuterWorkFinish<<<1,1,0,stream>>>(finish);traceLaunch("kOuterWorkFinish");}
#elif defined(BIOME_METAL)
   metalRuntime().outerWorkFinish(finish);batch.finish();
#else
   finishOuterWork(finish);
#endif
   trialWork.download(&total);
   if(!isFinite(total.end)||!isFinite(total.gain))return {x,INFINITY,INFINITY,passes};
   return {x,total.gain,total.end,passes,total.work,total.capWork,total.handleWork};
 }
 OuterObservation contactsReference(U owner,double from,double to){
   auto& w=item(owner);OuterObservation out{from,to,0,{}};U n=w.init.n;
   std::vector<double> rigid(w.reactions.n);w.reactions.download(rigid.data());
   std::vector<Support> support(n);w.support.download(support.data());
   U roots=n?U(rigid.size()/n):0;
   std::vector<U> occupancyRoots(w.occupancyCount);if(w.occupancyCount)w.occupancyRoots.download(occupancyRoots.data());
   for(U i=0;i<n;i++){
     for(U j=0;j<roots;j++)if(rigid[size_t(j)*n+i]>=0){
       double force=rigid[size_t(j)*n+i];require(isFinite(force),"Nonfinite outer rigid reaction");out.force+=force;if(std::find(occupancyRoots.begin(),occupancyRoots.end(),j)==occupancyRoots.end())out.hits.push_back({0,j,i,0});
     }
     if(support[i].force){require(isFinite(support[i].force)&&support[i].force>0,"Nonfinite outer floor reaction");out.force+=support[i].force;out.hits.push_back({1,0,i,0});}
   }
   if(w.occupancyCount){
     std::vector<U> ranks(w.occupancyRanks.n);w.occupancyRanks.download(ranks.data());
     for(U j=0;j<w.occupancyCount;j++){
       std::vector<OuterHit> hits;
       for(U i=0;i<n;i++)if(ranks[size_t(j)*n+i]!=UINT32_MAX)hits.push_back({5,occupancyRoots[j],i,ranks[size_t(j)*n+i]});
       std::sort(hits.begin(),hits.end(),[](auto a,auto b){return a.rank<b.rank;});out.hits.insert(out.hits.end(),hits.begin(),hits.end());
     }
   }
   if(w.capsuleProtocol){
     KinematicStats r{};w.capsuleStats.download(&r);require(isFinite(r.force)&&r.force>=0&&isFinite(r.work)&&r.work>=0&&isFinite(r.signedWork),"Invalid capsule work in outer interval");out.force+=r.force;
     std::vector<U> rank(w.capsuleRanks.n);w.capsuleRanks.download(rank.data());
     for(U j=0;j<w.capsuleGroups;j++){
       std::vector<OuterHit> hits;for(U i=0;i<n;i++)if(rank[size_t(j)*n+i]!=UINT32_MAX)hits.push_back({2,j,i,rank[size_t(j)*n+i]});
       std::sort(hits.begin(),hits.end(),[](auto a,auto b){return a.rank<b.rank;});out.hits.insert(out.hits.end(),hits.begin(),hits.end());
     }
   }
   if(w.skinProtocol){
     KinematicStats r{};w.skinStats.download(&r);require(isFinite(r.force)&&r.force>=0&&isFinite(r.work)&&r.work>=0&&isFinite(r.signedWork),"Invalid skin work in outer interval");out.force+=r.force;
     std::vector<U> rank(n);w.skinRanks.download(rank.data());
     std::vector<OuterHit> hits;for(U i=0;i<n;i++)if(rank[i]!=UINT32_MAX)hits.push_back({3,0,i,rank[i]});
     std::sort(hits.begin(),hits.end(),[](auto a,auto b){return a.rank<b.rank;});out.hits.insert(out.hits.end(),hits.begin(),hits.end());
   }
   if(coupled){
     std::vector<U> rows(coupled->ranks.n),flags(coupled->touched.n);
     coupled->ranks.download(rows.data());coupled->touched.download(flags.data());
     for(U j=0;j<count();j++)if(j!=owner){
       bool touched=flags[size_t(owner)*count()+j]||flags[size_t(j)*count()+owner];
       if(touched){
         std::vector<OuterHit> hits;
         for(U i=0;i<n;i++){U rank=rows[size_t(j)*coupled->n+coupled->offsets[owner]+i];if(rank!=UINT32_MAX)hits.push_back({4,j,i,rank});}
         if(hits.empty())hits.push_back({4,j,UINT32_MAX,0});
         std::sort(hits.begin(),hits.end(),[](auto a,auto b){return a.rank<b.rank;});out.hits.insert(out.hits.end(),hits.begin(),hits.end());
       }
     }
   }
   require(isFinite(out.force),"Nonfinite native outer contact force");
   return out;
 }
 bool contactsCompact(U owner,double from,double to,OuterObservation& out){
   auto& w=item(owner);U n=w.init.n,roots=n?U(w.reactions.n/n):0;
   if(!compactReceipt.n){if(sizeof(ContactReceipt)>budget-usedBytes)return false;try{compactReceipt.allocate(1);}catch(const std::exception&){compactReceipt.release();return false;}}
   OuterContactScene scene{n,roots,w.occupancyCount,w.capsuleGroups,U(w.skinProtocol),owner,coupled?count():0,coupled?coupled->offsets[owner]:0,coupled?coupled->n:0,
     w.reactions.data,w.support.data,w.occupancyRoots.data,w.occupancyRanks.data,
     w.capsuleRanks.data,w.capsuleProtocol?w.capsuleStats.data:nullptr,w.skinRanks.data,w.skinProtocol?w.skinStats.data:nullptr,
     coupled?coupled->ranks.data:nullptr,coupled?coupled->touched.data:nullptr,
     compactHits.data,U(compactHits.n),compactReceipt.data};
   auto collect=[&](){
#ifdef __CUDACC__
     {kOuterContacts<<<1,128,0,stream>>>(scene);traceLaunch("kOuterContacts");}
#elif defined(BIOME_METAL)
     metalRuntime().collectOuter(scene);
#else
     gatherOuterContacts(scene);
#endif
     ContactReceipt result{};compactReceipt.download(&result);
     require(!result.invalid,"Nonfinite native outer contact observation");
     return result;
   };
   ContactReceipt result=collect();
   if(result.count>compactHits.n){
     if(size_t(result.count)>(budget-usedBytes)/sizeof(OuterHit)+compactHits.n)return false;
     try{compactHits.allocate(result.count);}catch(const std::exception&){compactHits.release();return false;}
     scene.hits=compactHits.data;scene.capacity=U(compactHits.n);auto second=collect();
     require(second.count==result.count&&second.force==result.force,"Outer contact observation changed without physics");result=second;
   }
   out={from,to,result.force,{}};out.hits.resize(result.count);
   if(result.count){
     // Read only the actual prefix, not the retained capacity.
#ifdef __CUDACC__
     {const size_t bytes=size_t(result.count)*sizeof(OuterHit);
     HostScope cost(HostPhase::Download,bytes);GPU_PROFILE_BYTES(Download,bytes);
     check(cudaMemcpyAsync(out.hits.data(),compactHits.data,bytes,cudaMemcpyDeviceToHost,stream));waitStream();}
#else
     std::copy_n(compactHits.data,result.count,out.hits.data());
#endif
     // The original rigid/floor sequence is already exact. Each ranked
     // group is contiguous and sorted by its genuine contact-order key.
     for(size_t a=0;a<out.hits.size();){
       auto first=out.hits[a];if(first.type<2){a++;continue;}
       size_t b=a+1;while(b<out.hits.size()&&out.hits[b].type==first.type&&out.hits[b].group==first.group)b++;
       std::sort(out.hits.begin()+a,out.hits.begin()+b,[](auto x,auto y){return x.rank<y.rank;});a=b;
     }
   }
   return true;
 }
 OuterObservation contacts(U owner,double from,double to){GPU_PROFILE(AcceptedReadback);
   OuterObservation out{};
   if(contactsCompact(owner,from,to,out)){
#ifndef __CUDACC__
#ifndef BIOME_METAL
     // Portable qualification checks the old independent gather exactly.
     const auto ref=contactsReference(owner,from,to);
     require(ref.force==out.force&&ref.hits.size()==out.hits.size()&&(!out.hits.size()||!memcmp(ref.hits.data(),out.hits.data(),out.hits.size()*sizeof(OuterHit))),"Compact observation differs from reference");
#endif
#endif
     require(report.reserved<0x7fffffffu,"Outer observation receipt capacity");report.reserved++;return out;
   }
   fullMetal=false;return contactsReference(owner,from,to);
 }
 bool interval(double from,double to,U level){
   double dt=(to-from)*fullDt,tolerance=1e-8*(to-from),start=energy;
   const size_t historyStart=observations.size();U token=level+1;save(token);
   auto rewind=[&](){restore(token);energy=start;observations.resize(historyStart);};
   Trial best=trial(dt,h.passes,start,from,to),extra;bool haveExtra=false;
   if(prefer&&best.gain>tolerance&&level<maxDepth){
     rewind();report.iterationRetries++;extra=trial(dt,2*h.passes,start,from,to);haveExtra=true;
     if(extra.gain<=tolerance)best=extra;
   }
   // Temporal refinement is exhausted, not spatial convergence. Keep
   // the same physical horizon and measured work test; try the existing
   // spatial retry choices from the exact leaf checkpoint.
   if(prefer&&level==maxDepth&&best.gain>tolerance){
     for(U factor=2;factor<=4;factor*=2){
       rewind();report.iterationRetries++;Trial candidate=trial(dt,factor*h.passes,start,from,to);
       bool chosen=candidate.gain<best.gain;if(chosen)best=candidate;
       if(best.gain<=tolerance||factor==4){if(!chosen&&isFinite(best.gain)){rewind();best=trial(dt,best.passes,start,from,to);}break;}
     }
   }
   U substeps=report.substeps,maxSweeps=report.maxSweeps;double saved=unresolved,priorWork=report.workBound,priorCapsule=report.capsuleWork,priorHandle=report.handleWork;
   if(best.gain>tolerance&&(level<maxDepth||best.gain>fabs(start)+best.work)){
     rewind();double middle=(from+to)/2;
     if(level<maxDepth)report.retries++;
     if(level<maxDepth&&interval(from,middle,level+1)&&unresolved-saved<=best.gain&&
       interval(middle,to,level+1)&&unresolved-saved<=best.gain)return true;
     if(haveExtra&&extra.gain<best.gain)best=extra;
     for(U factor=haveExtra?4:2;factor<=4;factor*=2){
       rewind();report.iterationRetries++;Trial candidate=trial(dt,factor*h.passes,start,from,to);
       bool chosen=candidate.gain<best.gain;if(chosen)best=candidate;
       if(best.gain<=tolerance||factor==4){
         // The current candidate must be the exact selected trial, not a
         // different state with a coincident scalar residual.
         if(!chosen&&isFinite(best.gain)){rewind();best=trial(dt,best.passes,start,from,to);}
         break;
       }
     }
   }
   if(!isFinite(best.gain)||!pending()){rewind();return false;}
   report.workBound=priorWork+best.work;report.capsuleWork=priorCapsule+best.capsuleWork;report.handleWork=priorHandle+best.handleWork;
   unresolved=saved+maxd(0,best.gain);report.substeps=substeps+1;
   report.maxSweeps=std::max(maxSweeps,best.passes);
   for(U i=0;i<count();i++){if(!item(i).fine.acceptOuter())throw OuterFineHistory{};observations.push_back(contacts(i,from,to));}energy=best.end;last=best.reply;commit();
   return true;
 }
 void run(Header cmd){
   require(w.ready&&!pending()&&cmd.n<=cmd.f&&cmd.f<31&&cmd.h<=1&&cmd.materials<=1&&isFinite(cmd.previousDt)&&cmd.dt>0&&isFinite(cmd.dt),"Invalid native outer policy");
   h=embedded();require((coupled?h.op==271:w.isIntegrated(h))&&h.dt==cmd.dt&&h.passes>0&&h.passes<=UINT32_MAX/4,"Invalid native outer material interval");
   if(coupled){coupled->prepare(h);coupled->shared.prepareDriven();}
   else{w.prepareConstraints(h);w.prepareDriven();}
   for(U i=0;i<count();i++){
     auto& p=item(i);p.beginOuterCapsules();
     bool moving=cmd.materials!=0;
     if(coupled){
       auto info=readArray<U>(2);moving=info[0]!=0;
       require(info[0]<=1&&info[1]<=coupled->shared.links.n,"Invalid coupled admission index");
       auto links=readArray<U>(info[1]);for(U j:links)require(j<coupled->shared.links.n,"Invalid coupled admission target");
       if(p.outerAdmissionIndices.n!=links.size())p.outerAdmissionIndices.allocate(links.size());p.outerAdmissionIndices.upload(links.data());
       p.sharedAdmissionLinks=coupled->shared.links.data;
     }
     p.beginOuterSkin(moving);p.beginOuterEnvelope();p.outerAdmission=true;
   }
   fullDt=h.dt;initial=energy=cmd.previousDt;maxDepth=cmd.f;prefer=cmd.h!=0;
   bool fineReady=true;for(U i=0;i<count();i++)fineReady=item(i).fine.beginOuter()&&fineReady;
   bool saved=fineReady&&saveAll(original),valid=saved,memory=fineReady&&!saved,ordering=false,fineFailure=!fineReady;
   try{
     if(saved){U count=U(1)<<cmd.n;
       for(U i=0;i<count;i++)if(!interval(double(i)/count,double(i+1)/count,cmd.n)){valid=false;break;}
     }
   }catch(const OuterMemory&){valid=false;memory=true;}catch(const OuterSkinOrdering&){valid=false;ordering=true;}catch(const OuterFineHistory&){valid=false;fineFailure=true;}
   report.end=energy;report.netResidual=energy-initial-report.workBound;report.unresolved=unresolved;
   report.tolerance=maxd(1e-8,sqrt(EPS)*(fabs(initial)+fabs(energy)+fabs(report.workBound)));
   // Match the existing caller: retain positive local residuals exactly,
   // and accept only its measured signed full-interval work balance.
   // Caller-specific exhausted-resolution/clearance checks remain there.
   valid=valid&&isFinite(unresolved)&&unresolved>=0&&isFinite(energy)&&report.netResidual<=report.tolerance&&
     observations.size()==size_t(report.substeps)*count()&&!observations.empty();
   if(valid){
     double finalDt=w.prior;
     for(U i=0;i<count();i++){auto& p=item(i);p.exchangeState();p.fine.candidateOuter();p.publishOuterEnvelope();}
     restore(original);
     for(U i=0;i<count();i++){auto& p=item(i);p.pending=true;p.priorCandidate=finalDt;}
     if(coupled)coupled->pending=true;
     report.accepted=1;report.end=energy;if(fullMetal)report.reserved|=0x80000000u;
     emit(&report,1);emit(&finalDt,1);
     if(coupled)coupled->emitCandidate(last);else{w.candidate(last.front());w.emitConstraints();}
     for(const auto& o:observations){
       double values[]={o.from,o.to,o.force};U n=U(o.hits.size());
       emit(values,3);emit(&n,1);emit(o.hits.data(),o.hits.size());
     }
   }else{
     if(saved)restore(original);
     report.accepted=memory?2:ordering?3:fineFailure?4:0;emit(&report,1);
   }
   for(U i=0;i<count();i++){auto& p=item(i);p.outerAdmission=false;p.outerSkinActive=false;p.sharedAdmissionLinks=nullptr;p.fine.finishOuter(valid);}flushOutput();
 }
};
