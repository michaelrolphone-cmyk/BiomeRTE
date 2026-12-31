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
 U maxDepth=7;bool prefer=false,fullMetal=true,strictLocal=false;
 // A positive local gain is irreversible for callers that sum positive parts.
 // Keep the exhausted leaf separate from accepted prefix work.
 double exhaustedGain=0;
 std::vector<Reply> last;
 constexpr static U original=UINT32_MAX;
 struct Trial {std::vector<Reply> reply;double gain=INFINITY,end=INFINITY;U passes=0;double work=0,capsuleWork=0,handleWork=0;};
 // Stop search at non-improvement or measured roundoff scale; this
 // does not relax strict work acceptance.
 template<class Attempt,class Observe>static Trial projectedSearch(Trial best,double start,Attempt attempt,Observe observe){
   const U passes=best.passes;
   for(double scale=.5;scale>EPS;scale*=.5){
     const double prior=best.gain;
     Trial candidate=attempt(scale,passes);observe(scale,candidate.gain,prior);
     if(!isFinite(candidate.gain)||candidate.gain>=prior)break;
     best=std::move(candidate);
     if(best.gain<=0)break;
     const double precision=sqrt(EPS)*(fabs(start)+fabs(best.end)+fabs(best.work));
     if(prior-best.gain<=precision)break;
   }
   return best;
 }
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
 static bool switched(const char* name){const char* s=std::getenv(name);return s&&!std::strcmp(s,"1");}
 // Opt-in replay diagnostics only. Never change the binary protocol and
 // never download device geometry to inspect an in-flight trial.
#if !defined(__CUDACC__) && !defined(BIOME_METAL)
 bool traceEnergy=switched("TEXTILE_NATIVE_ENERGY_TRACE");
 struct Peak {
   double value=0;U index=UINT32_MAX;
   void add(U i,double amount){if(amount>value){value=amount;index=i;}}
 };
 // Cumulative since the last host report, including open parent scopes.
 // This lets a slow or ultimately rejected interval be costed in flight.
 void traceHost(){
   if(!hostProfile)return;
   auto samples=hostSamples;
   auto now=HostScope::Clock::now();double active=0;
   for(auto p=HostScope::current;p;p=p->parent){
     auto& row=samples[p->row-hostSamples.data()];
     const double ms=std::chrono::duration<double,std::milli>(now-p->started).count();
     row.inclusive+=ms;row.exclusive+=ms-p->children-active;active=ms;
   }
   constexpr const char* names[]{"Startup","Orchestration","Input","Setup","Prepare","Allocation","Upload",
      "Download","Copy","Solve","Output","OuterInterval","Trial","BeginInterval","Descend","LineSearch",
      "Attachments","RefitContact","SolveContact","CrossContact","External","SolveSkin","FinishInterval"};
   static_assert(sizeof(names)/sizeof(*names)==U(HostPhase::Count));
   std::fprintf(stderr,"{\"energy\":\"host\",\"trial\":%u,\"stages\":{",report.trials);
   bool first=true;
   for(U i=0;i<samples.size();++i)if(samples[i].calls){
     auto r=samples[i];
     std::fprintf(stderr,"%s\"%s\":[%llu,%.9g,%.9g]",first?"":",",names[i],
       (unsigned long long)r.calls,r.inclusive,r.exclusive);first=false;
   }
   std::fputs("}",stderr);
   auto number=[](const char* name,uint64_t x){
     std::fprintf(stderr,",\"%s\":%llu",name,(unsigned long long)x);
   };
   number("allocatedBytes",allocatedBytes);number("allocations",allocationCount);
   number("peakLiveBytes",peakLiveBytes);
   #define LOG_SKIN_COUNTER(k) number(#k,skinCounters.k)
   LOG_SKIN_COUNTER(queries);LOG_SKIN_COUNTER(hits);LOG_SKIN_COUNTER(visits);
   LOG_SKIN_COUNTER(pairs);LOG_SKIN_COUNTER(reverse);LOG_SKIN_COUNTER(edges);
   LOG_SKIN_COUNTER(contacts);LOG_SKIN_COUNTER(initial);LOG_SKIN_COUNTER(reused);
   LOG_SKIN_COUNTER(windings);LOG_SKIN_COUNTER(iterations);LOG_SKIN_COUNTER(refitNs);
   LOG_SKIN_COUNTER(searchNs);LOG_SKIN_COUNTER(projectNs);LOG_SKIN_COUNTER(fallbacks);
   LOG_SKIN_COUNTER(rebuilds);LOG_SKIN_COUNTER(separatedReuse);LOG_SKIN_COUNTER(retained);
   #undef LOG_SKIN_COUNTER
   std::fputs("}\n",stderr);
 }
 void traceTrial(double from,double to,Header r,U prefix,double start,OuterTrialWork total){
   if(!traceEnergy)return;
   traceHost();
   std::fprintf(stderr,"{\"energy\":\"trial\",\"trial\":%u,\"from\":%.17g,\"to\":%.17g,\"dt\":%.17g,\"passes\":%u,\"prefix\":%u,"
       "\"startJ\":%.17g,\"endJ\":%.17g,\"workJ\":%.17g,\"gainJ\":%.17g,\"handleWorkJ\":%.17g,\"articles\":[",
       report.trials,from,to,r.dt,r.passes,prefix,start,total.end,total.work,total.gain,total.handleWork);
   for(U k=0;k<count();k++){
     auto& a=item(k);double membrane=0,bend=0,kinetic=0,gravity=0;
     Peak face,hinge,node,stress;
     auto skin=a.skinProtocol?*a.skinStats.data:KinematicStats{};
     auto cap=a.capsuleProtocol?*a.capsuleStats.data:KinematicStats{};
     for(U i=0;i<a.init.f;i++){
       auto& f=a.faces.data[i];auto& m=a.mat.data[f.mat];auto& row=a.fw.data[i];
       double force[3],diag[3];
       double delta=row.energy-f.area*response(m,row.start,a.acceptedQ.data+3*i,force,diag);
       membrane+=delta;face.add(i,delta);
       response(m,row.e,a.q.data+3*i,force,diag);
       for(double value:force)stress.add(i,fabs(value));
     }
     for(U i=0;i<a.init.h;i++){
       auto& h=a.hinges.data[i];auto& row=a.hw.data[i];
       double x=wrap(row.start-h.rest),y=wrap(row.theta-h.rest),delta=.5*h.k*(y*y-x*x);
       bend+=delta;hinge.add(i,delta);
     }
     double g=coupled?coupled->headers[k].gravity:r.gravity;
     for(U i=0;i<a.init.n;i++)if(double inv=a.inv.data[i]){
       Vec old=a.acceptedP.data[i],p=a.p.data[i];
       double delta=.5*((p-a.prev.data[i]).sq()/(inv*r.dt*r.dt)-(old-a.acceptedPrev.data[i]).sq()/(inv*a.prior*a.prior));
       kinetic+=delta;gravity+=g*(p.y-old.y)/inv;node.add(i,delta);
     }
     U touching=0;
     if(face.index!=UINT32_MAX&&a.skinProtocol)
       for(U i:a.faces.data[face.index].idx)touching+=a.skinRanks.data[i]!=UINT32_MAX;
     auto& c=*a.ctl.data;
     std::fprintf(stderr,"%s{\"faces\":%u,\"membraneDeltaJ\":%.17g,\"bendDeltaJ\":%.17g,\"kineticDeltaJ\":%.17g,\"gravityDeltaJ\":%.17g,"
       "\"peakFaceJ\":[%u,%.17g],\"peakFaceSkinNodes\":%u,\"peakHingeJ\":[%u,%.17g],\"peakNodeJ\":[%u,%.17g],\"peakStressNPerM\":[%u,%.17g],"
       "\"skinN\":%.17g,\"skinNodes\":%u,\"skinWorkJ\":%.17g,\"skinBoundJ\":%.17g,\"capsuleN\":%.17g,\"capsuleWorkJ\":%.17g,\"capsuleBoundJ\":%.17g,"
       "\"acceptedLines\":%u,\"lineVisits\":%u}",k?",":"",a.init.f,membrane,bend,kinetic,gravity,
       face.index,face.value,touching,hinge.index,hinge.value,node.index,node.value,stress.index,stress.value,
       skin.force,skin.sequence,skin.signedWork,skin.work,cap.force,cap.signedWork,cap.work,c.accepted,c.tries);
   }
   auto& a=coupled?coupled->shared:w;
   Scene before{},after{};std::vector<Vec> points;
   if(coupled&&a.links.n){
     points.resize(coupled->n);
     for(U i=0;i<count();i++)std::copy_n(item(i).acceptedP.data,item(i).init.n,points.data()+coupled->offsets[i]);
     before.p=points.data();after.p=coupled->joinedP.data;
   }else{before.p=a.acceptedP.data;after.p=a.p.data;}
   double seam=0,handle=total.handleWork;Peak peak,force;
   for(U i=0;i<a.links.n;i++){
     auto& link=a.links.data[i];
     // Both samples use the new goal. Signed actuator work above adds
     // the potential change at the fixed old material location.
     double delta=attachmentPotential(after,link,a.sampleTable())-attachmentPotential(before,link,a.sampleTable());
     if(link.second){seam+=delta;peak.add(i,delta);}else handle+=delta;
     force.add(i,link.lambda/(r.dt*r.dt));
   }
   std::fprintf(stderr,"],\"seamDeltaJ\":%.17g,\"handleDeltaJ\":%.17g,\"peakSeamJ\":[%u,%.17g],\"peakLinkN\":[%u,%.17g]}\n",
                seam,handle,peak.index,peak.value,force.index,force.value);
 }
#else
 static constexpr bool traceEnergy=false;
 void traceTrial(double,double,Header,U,double,OuterTrialWork){}
#endif
 bool blockRetry=switched("TEXTILE_NATIVE_BLOCK_RETRY"),directional=false;
 bool replayPrefix=switched("TEXTILE_NATIVE_REPLAY_PREFIX");
 bool reusablePrefix(U done,U target){
#ifdef BIOME_METAL
   // The Metal gate owns its own completion state.
   return false;
#else
   // Continuation is local to one call to interval(), with no intervening
   // subdivision, commit or change of external geometry. Last-pass-only
   // projections or a pass-count-dependent self schedule break the prefix.
   if(replayPrefix||!pending())return false;
   for(U i=0;i<count();i++){
     auto& p=item(i);
     if(!p.pending||p.deferredFlags||(p.skinProtocol&&!p.skinEvery))return false;
     if(!coupled&&p.contactReady&&!p.checkEvery&&!h.h){
#ifdef __CUDACC__
       return false; // no synchronization just to inspect contact counters
#else
       // In a doubling, the old last pass becomes the new midpoint.
       // The old midpoint must have been a no-op. Cumulative zero
       // corrections also certifies inherited midpoints on later doubles.
       const auto& c=*p.contactStats.data;
       if(target!=2*done||c.vertexFace||c.edgeEdge||c.uncertain||c.maxCorrectionM!=0)return false;
#endif
     }
   }
   return true;
#endif
 }
 Trial trial(double seconds,U passes,double start,double from,double to,U prefix=0,double descentScale=1.0){
   CPU_PHASE(Trial);
   const auto trialStarted=std::chrono::steady_clock::now();
   Header r=h;r.dt=seconds;r.passes=passes;
   r.f=(h.f&2)|((!r.h&&!w.links.n&&w.onContinuousFloor())?1:0);
   for(U i=0;i<count();i++){
     auto& p=item(i);p.fine.trialOuter();
     if(prefix)continue;
     p.resetIntervalConstraints();p.updateOuterCapsules(from,to);
     if(!p.updateOuterSkin(from,to))throw OuterSkinOrdering{};
   }
   auto& owner=coupled?coupled->shared:w;
   const DrivenWork* d=owner.drivenInputs.n?owner.drivenResult.data:nullptr;
   if(!prefix){
     if(coupled){
       owner.links.copy(owner.initialLinks);
       if(owner.drivenInputs.n)coupled->gather(true);
     }
     d=owner.queueDriven(from,to,coupled?coupled->joinedP.data:nullptr);
   }
   std::vector<Reply> x;
   struct Scope {NativeOuter& owner;Scope(NativeOuter& value,double scale):owner(value){
     for(U i=0;i<owner.count();i++)owner.item(i).projectedDescentScale=scale;
   }~Scope(){for(U i=0;i<owner.count();i++)owner.item(i).projectedDescentScale=1.0;}};
   const Scope scope(*this,descentScale);
   if(coupled)x=coupled->stepPrepared(r,prefix);
   else x.push_back(w.stepPrepared(r,prefix));
   report.trials++;report.sweeps+=passes-prefix;report.kernelMs+=x.front().deviceMs;
   for(U i=0;i<count();i++){report.metalDescents+=x[i].reserved&0x7fffffffu;fullMetal=fullMetal&&bool(x[i].reserved&0x80000000u);item(i).keepOuterEnvelope();}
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
   if(coupled){
     if(coupled->shared.links.n){
       coupled->gather(false);
       potential=coupled->shared.queueLinkPotential(seconds,coupled->joinedP.data);
     }
   }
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
   if(switched("TEXTILE_NATIVE_RETRY_TELEMETRY")){
     double elapsed=std::chrono::duration<double>(std::chrono::steady_clock::now()-trialStarted).count();
     std::fprintf(stderr,"{\"physicalTrial\":%u,\"from\":%.17g,\"to\":%.17g,\"passes\":%u,\"prefix\":%u,\"startJ\":%.17g,\"endJ\":%.17g,\"workJ\":%.17g,\"gainJ\":%.17g,\"wallSeconds\":%.9g}\n",
       report.trials,from,to,passes,prefix,start,total.end,total.work,total.gain,elapsed);
     std::fflush(stderr);
   }
   traceTrial(from,to,r,prefix,start,total);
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
   CPU_PHASE(OuterInterval);
   double dt=(to-from)*fullDt,tolerance=strictLocal?0:1e-8*(to-from),start=energy;
   const size_t historyStart=observations.size();U token=level+1;save(token);
   auto rewind=[&](){restore(token);energy=start;observations.resize(historyStart);};
   // Extending the current candidate never rewinds the accepted state.
   // No other path may reuse a prefix, even at a coincident timestep.
   auto extend=[&](U done,U target){
     report.iterationRetries++;
     if(!reusablePrefix(done,target)){rewind();return trial(dt,target,start,from,to);}
     if(coupled)coupled->pending=false;
     for(U i=0;i<count();i++)item(i).pending=false;
     return trial(dt,target,start,from,to,done);
   };
   Trial best=trial(dt,h.passes,start,from,to),extra;bool haveExtra=false;
   // A projection's kinetic cost grows as 1/dt² for an already present
   // thickness deficit. Close measured local work at this horizon before
   // shortening it. A positive residual still appears in the receipt.
   bool compared=false;
   if((directional||strictLocal)&&best.gain>0){
     U done=h.passes;
     // An existing geometric correction costs more kinetic energy after
     // subdivision. Continue at this dt only while the last doubling won.
     for(U factor=2;best.gain>0&&(factor<=4||(strictLocal&&factor==8&&best.passes==done));factor*=2){
       Trial candidate=extend(done,factor*h.passes);done=candidate.passes;
       const double priorGain=best.gain;
       if(candidate.gain<best.gain)best=candidate;
       if(strictLocal&&switched("TEXTILE_NATIVE_STAGNATION_PRUNE")&&isFinite(priorGain)&&isFinite(candidate.gain)&&candidate.gain>=priorGain){
         if(switched("TEXTILE_NATIVE_RETRY_TELEMETRY"))std::fprintf(stderr,"{\"convergence\":\"no-improvement\",\"trial\":%u,\"from\":%.17g,\"to\":%.17g,\"priorGainJ\":%.17g,\"nextGainJ\":%.17g}\n",report.trials,from,to,priorGain,candidate.gain);
         break;
       }
     }
     compared=true;
     if((best.gain<=tolerance||(!strictLocal&&level==maxDepth))&&best.passes!=done&&isFinite(best.gain)){
       rewind();best=trial(dt,best.passes,start,from,to);
     }
   }
#if !defined(__CUDACC__) && !defined(BIOME_METAL)
   // Experimental complete projected-update line search. Only a failed
   // strict leaf opts in. Recompute all strain, contact and attachment
   // projections from the EXACT leaf start for every descent quotient;
   // the ordinary material Armijo search alone precedes those projections.
   // Never blend a corrected position with a penetrating old candidate.
   // A nonpositive signed physical work residual is still required, and
   // the ordinary independent renderer clearance checks remain mandatory.
   if(strictLocal&&best.gain>0&&isFinite(best.gain)&&switched("TEXTILE_NATIVE_PROJECTED_SEARCH")){
     bool native=true;for(U i=0;i<count();i++)native=native&&!item(i).legacy;
     if(native){
       best=projectedSearch(best,start,[&](double scale,U passes){
         rewind();report.iterationRetries++;
         return trial(dt,passes,start,from,to,0,scale);
       },[&](double scale,double gain,double priorGain){
         if(isFinite(gain)&&switched("TEXTILE_NATIVE_RETRY_TELEMETRY"))std::fprintf(stderr,"{\"convergence\":\"projected-search\",\"trial\":%u,\"scale\":%.17g,\"from\":%.17g,\"to\":%.17g,\"gainJ\":%.17g,\"priorGainJ\":%.17g}\n",
             report.trials,scale,from,to,gain,priorGain);
       });
     }
   }
#endif
   if(strictLocal&&best.gain>0){
     // All same-horizon candidates failed. No later sibling can cancel
     // max(0,gain). A failed prefix never publishes state or observations.
     rewind();
     if(level==maxDepth){
       if(isFinite(best.gain))exhaustedGain=best.gain;
       return false;
     }
     report.retries++;
     double middle=(from+to)/2;
     return interval(from,middle,level+1)&&interval(middle,to,level+1);
   }
   if(!compared&&prefer&&best.gain>tolerance&&level<maxDepth){
     extra=extend(h.passes,2*h.passes);haveExtra=true;
     if(extra.gain<=tolerance)best=extra;
   }
   // Temporal refinement is exhausted, not spatial convergence. Keep
   // the same physical horizon and measured work test; try the existing
   // spatial retry choices from the exact leaf checkpoint.
   if(!compared&&prefer&&level==maxDepth&&best.gain>tolerance){
     for(U factor=2;factor<=4;factor*=2){
       Trial candidate=extend((factor/2)*h.passes,factor*h.passes);
       bool chosen=candidate.gain<best.gain;if(chosen)best=candidate;
       if(best.gain<=tolerance||factor==4){if(!chosen&&isFinite(best.gain)){rewind();best=trial(dt,best.passes,start,from,to);}break;}
     }
   }
   U substeps=report.substeps,maxSweeps=report.maxSweeps;double saved=unresolved,priorWork=report.workBound,priorCapsule=report.capsuleWork,priorHandle=report.handleWork;
   // A deepest preferred leaf has already compared all three
   // candidates. Repeating the exact same attempts cannot improve it.
   if(best.gain>tolerance&&(level<maxDepth||(!prefer&&best.gain>fabs(start)+best.work))){
     rewind();double middle=(from+to)/2;
     if(level<maxDepth)report.retries++;
     if(level<maxDepth&&interval(from,middle,level+1)&&unresolved-saved<=best.gain&&
       interval(middle,to,level+1)&&unresolved-saved<=best.gain)return true;
     if(haveExtra&&extra.gain<best.gain)best=extra;
     if(compared){
       if(!isFinite(best.gain)){rewind();return false;}
       rewind();best=trial(dt,best.passes,start,from,to);
     }
     else for(U factor=haveExtra?4:2;factor<=4;factor*=2){
       Trial candidate;
       if(factor==4&&!haveExtra)candidate=extend(2*h.passes,4*h.passes);
       else{rewind();report.iterationRetries++;candidate=trial(dt,factor*h.passes,start,from,to);}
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
   if(traceEnergy)std::fprintf(stderr,"{\"energy\":\"select\",\"trial\":%u,\"level\":%u,\"from\":%.17g,\"to\":%.17g,\"slot\":%u,\"gainJ\":%.17g}\n",
                               report.trials,level,from,to,substeps,best.gain);
   report.workBound=priorWork+best.work;report.capsuleWork=priorCapsule+best.capsuleWork;report.handleWork=priorHandle+best.handleWork;
   unresolved=saved+maxd(0,best.gain);report.substeps=substeps+1;
   report.maxSweeps=std::max(maxSweeps,best.passes);
   for(U i=0;i<count();i++){if(!item(i).fine.acceptOuter())throw OuterFineHistory{};observations.push_back(contacts(i,from,to));}energy=best.end;last=best.reply;commit();
   return true;
 }
 void run(Header cmd){
   require(w.ready&&!pending()&&cmd.n<=cmd.f&&cmd.f<31&&cmd.h<=1&&cmd.materials<=1&&isFinite(cmd.previousDt)&&cmd.dt>0&&isFinite(cmd.dt),"Invalid native outer policy");
   strictLocal=cmd.incidents==1; // outer headers only, opt-in per endpoint
   h=embedded();require((coupled?h.op==271:w.isIntegrated(h))&&h.dt==cmd.dt&&h.passes>0&&h.passes<=UINT32_MAX/(strictLocal?8:4),"Invalid native outer material interval");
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
#ifdef ROOM_PORTABLE_SKIN_LOD
     if(blockRetry&&cmd.h&&p.skinProtocol&&p.skinEvery&&!p.legacy){p.directionalAfter=h.passes;directional=true;}
#endif
   }
   fullDt=h.dt;initial=energy=cmd.previousDt;maxDepth=cmd.f;prefer=cmd.h!=0;
   bool fineReady=true;for(U i=0;i<count();i++)fineReady=item(i).fine.beginOuter()&&fineReady;
   bool saved=fineReady&&saveAll(original),valid=saved,memory=fineReady&&!saved,ordering=false,fineFailure=!fineReady;
   try{
     if(saved){U count=U(1)<<cmd.n;
       for(U i=0;i<count;i++)if(!interval(double(i)/count,double(i+1)/count,cmd.n)){valid=false;break;}
     }
   }catch(const OuterMemory&){valid=false;memory=true;}catch(const OuterSkinOrdering&){valid=false;ordering=true;}catch(const OuterFineHistory&){valid=false;fineFailure=true;}
   report.end=energy;report.netResidual=energy-initial-report.workBound;report.unresolved=unresolved+exhaustedGain;
   report.tolerance=maxd(1e-8,sqrt(EPS)*(fabs(initial)+fabs(energy)+fabs(report.workBound)));
   // Match the existing caller: retain positive local residuals exactly,
   // and accept only its measured signed full-interval work balance.
   // Caller-specific exhausted-resolution/clearance checks remain there.
   valid=valid&&(!strictLocal||report.unresolved==0)&&isFinite(unresolved)&&unresolved>=0&&isFinite(energy)&&report.netResidual<=report.tolerance&&
     observations.size()==size_t(report.substeps)*count()&&!observations.empty();
   if(traceEnergy)std::fprintf(stderr,"{\"energy\":\"outer\",\"valid\":%u,\"substeps\":%u,\"trials\":%u,\"sweeps\":%u,\"netJ\":%.17g,\"unresolvedJ\":%.17g}\n",
                               U(valid),report.substeps,report.trials,report.sweeps,report.netResidual,report.unresolved);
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
     report.accepted=memory?2:ordering?3:fineFailure?4:exhaustedGain>0?5:0;emit(&report,1);
   }
   for(U i=0;i<count();i++){auto& p=item(i);p.directionalAfter=UINT32_MAX;p.outerAdmission=false;p.outerSkinActive=false;p.sharedAdmissionLinks=nullptr;p.fine.finishOuter(valid);}flushOutput();
 }
};
