// The existing adaptive work policy, executed on the native worker.
// Its first admitted domain is a single article with fully declarative
// mesh contacts, moving capsules and driven attachment targets. Only actual accepted
// observations/final geometry cross the caller boundary. A positive
// unresolved work residual is NOT a successful native outer proposal.
struct NativeOuterReceipt {
 U magic,accepted,substeps,retries,iterationRetries,maxSweeps,trials,sweeps;
 double end,netResidual,tolerance,kernelMs,workBound,capsuleWork,handleWork;
};
static_assert(sizeof(NativeOuterReceipt)==88);
struct OuterHit {U type,group,node,rank;};
struct OuterObservation {double from,to,force;std::vector<OuterHit> hits;};
struct OuterMemory {};struct OuterSkinOrdering {};
struct NativeOuter {
 Worker& w;Header h{};
 NativeOuterReceipt report{MAGIC,0,0,0,0,0,0,0,0,0,0,0};
 std::vector<OuterObservation> observations;
 double energy=0,initial=0,unresolved=0,fullDt=0;
 U maxDepth=7;bool prefer=false;
 Reply last{};
 constexpr static U original=UINT32_MAX;
 struct Trial {Reply reply{};double gain=INFINITY,end=INFINITY;U passes=0;double work=0,capsuleWork=0,handleWork=0;};
 NativeOuter(Worker& worker):w(worker){}
 void restore(U token){if(w.pending)w.pending=false;w.restoreOuter(token);}
 void save(U token){if(!w.saveOuter(token))throw OuterMemory{};}
 static Header embedded(){Header r{};require(fread(&r,sizeof(r),1,stdin)==1&&r.magic==MAGIC,"Missing native outer interval");return r;}
 Trial trial(double seconds,U passes,double start,double from,double to){
   Header r=h;r.dt=seconds;r.passes=passes;
   r.f=(!r.h&&!w.links.n&&w.onContinuousFloor())?1:0;
   w.resetIntervalConstraints();w.updateOuterCapsules(from,to);if(!w.updateOuterSkin(from,to))throw OuterSkinOrdering{};DrivenWork d=w.moveDriven(from,to);Reply x=w.stepPrepared(r);report.trials++;report.sweeps+=passes;report.kernelMs+=x.deviceMs;
   if(x.status||!w.pending)return {x,INFINITY,INFINITY,passes};
   KinematicStats c{};if(w.capsuleProtocol)w.capsuleStats.download(&c);
   KinematicStats skin{};if(w.skinProtocol)w.skinStats.download(&skin);
   double end=x.energy+w.storedLinkPotential(seconds),gain=end-start-(d.positive+c.work+skin.work);
   if(!isFinite(end)||!isFinite(gain))return {x,INFINITY,INFINITY,passes};
   return {x,gain,end,passes,d.positive+c.work+skin.work,c.signedWork,d.signedWork};
 }
 OuterObservation contacts(double from,double to){
   OuterObservation out{from,to,0,{}};U n=w.init.n;
   std::vector<double> rigid(w.reactions.n);w.reactions.download(rigid.data());
   std::vector<Support> support(n);w.support.download(support.data());
   U roots=n?U(rigid.size()/n):0;
   for(U i=0;i<n;i++){
     for(U j=0;j<roots;j++)if(rigid[size_t(j)*n+i]>=0){
       double force=rigid[size_t(j)*n+i];require(isFinite(force),"Nonfinite outer rigid reaction");out.force+=force;out.hits.push_back({0,j,i,0});
     }
     if(support[i].force){require(isFinite(support[i].force)&&support[i].force>0,"Nonfinite outer floor reaction");out.force+=support[i].force;out.hits.push_back({1,0,i,0});}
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
   require(isFinite(out.force),"Nonfinite native outer contact force");
   return out;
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
   if(!isFinite(best.gain)||!w.pending){rewind();return false;}
   report.workBound=priorWork+best.work;report.capsuleWork=priorCapsule+best.capsuleWork;report.handleWork=priorHandle+best.handleWork;
   unresolved=saved+maxd(0,best.gain);report.substeps=substeps+1;
   report.maxSweeps=std::max(maxSweeps,best.passes);
   observations.push_back(contacts(from,to));energy=best.end;last=best.reply;w.commit();
   return true;
 }
 void run(Header cmd){
   require(w.ready&&!w.pending&&cmd.n<=cmd.f&&cmd.f<31&&cmd.h<=1&&cmd.materials<=1&&isFinite(cmd.previousDt)&&cmd.dt>0&&isFinite(cmd.dt),"Invalid native outer policy");
   h=embedded();require(w.isIntegrated(h)&&h.dt==cmd.dt&&h.passes>0&&h.passes<=UINT32_MAX/4,"Invalid native outer material interval");
   // Rigid bodies retain original geometry; moving triangle skins, capsules
   // and attachment targets are interpolated per actual trial.
   w.prepareConstraints(h);w.beginOuterCapsules();w.beginOuterSkin(cmd.materials!=0);w.prepareDriven();w.fine.active=false;w.outerAdmission=true;
   fullDt=h.dt;initial=energy=cmd.previousDt;maxDepth=cmd.f;prefer=cmd.h!=0;
   bool saved=w.saveOuter(original),valid=saved,memory=!saved,ordering=false;
   try{
     if(saved){U count=U(1)<<cmd.n;
       for(U i=0;i<count;i++)if(!interval(double(i)/count,double(i+1)/count,cmd.n)){valid=false;break;}
     }
   }catch(const OuterMemory&){valid=false;memory=true;}catch(const OuterSkinOrdering&){valid=false;ordering=true;}
   report.end=energy;report.netResidual=energy-initial-report.workBound;
   report.tolerance=maxd(1e-8,sqrt(EPS)*(fabs(initial)+fabs(energy)+fabs(report.workBound)));
   // The caller's established compatibility path handles any positive
   // unresolved local work, unsupported recovery or uncertain proposal.
   valid=valid&&unresolved==0&&isFinite(energy)&&report.netResidual<=report.tolerance&&
     observations.size()==report.substeps&&!observations.empty();
   if(valid){
     w.p.copy(w.acceptedP);w.prev.copy(w.acceptedPrev);w.q.copy(w.acceptedQ);
     double finalDt=w.prior;restore(original);w.pending=true;w.priorCandidate=finalDt;
     report.accepted=1;report.end=energy;
     // Include actual last accepted substep duration in the candidate
     // receipt's reserved field via a separate binary64 value.
     emit(&report,1);emit(&finalDt,1);w.candidate(last);w.emitConstraints();
     for(const auto& o:observations){
       double values[]={o.from,o.to,o.force};U n=U(o.hits.size());
       emit(values,3);emit(&n,1);emit(o.hits.data(),o.hits.size());
     }
   }else{
     if(saved)restore(original);
     report.accepted=memory?2:ordering?3:0;emit(&report,1);
   }
   w.outerAdmission=false;w.outerSkinActive=false;fflush(stdout);
 }
};
