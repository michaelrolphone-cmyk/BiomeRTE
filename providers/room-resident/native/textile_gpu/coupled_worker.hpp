// The common single-shell Worker provides the exact same prediction,
// nonlinear descent, history and supports in both standalone and coupled
// intervals. The coupled owner never moves geometry to the host between
// sweeps: shared links and cross-contact read/write device coordinates.
struct CoupledWorker {
 std::vector<std::unique_ptr<Worker>> pieces;
 std::vector<U> offsets,faceOffsets;
 Worker shared;
 Buffer<Vec> joinedP;
 Buffer<double> joinedInv;
 Buffer<U> ranks,touched,clock;
 Buffer<ContactStats> crossPass,crossTotal;
 Buffer<BoundaryJoin> seamRows;
 Buffer<CrossPair> crossPairs;Buffer<CrossPlan> crossPlan;
 Buffer<U> crossCounts,crossOffsets,crossLast,crossLevelOffsets,crossLevelOrder,crossLevelCursor;
 U crossCapacity=0;
#ifdef __CUDACC__
 int crossBlocks=0;
 ContactStats* crossRows=nullptr;
 void projectCross(CrossContact c,bool edges){
   if(crossCapacity){
     CrossWorkspace w{c.a.n+(edges?c.a.edges:0),crossCapacity,crossCounts.data,crossOffsets.data,crossPairs.data,crossLast.data,crossLevelOffsets.data,crossLevelOrder.data,crossLevelCursor.data,crossPlan.data};
     runOrderedBatch(crossBatch(c,w,crossRows),crossBlocks,edges);
   }else {kCross<<<1,1,0,stream>>>(c,edges);traceLaunch("kCross");}
 }
#endif
 void prepareCrossWorkspace(){
   U cap=0,queries=0;for(auto& w:pieces){cap=std::max(cap,w->capacity);size_t sum=size_t(w->init.n)+w->contactEdges.n;if(sum>UINT32_MAX)return;queries=std::max(queries,U(sum));}
   if(!cap)return;
#ifdef __CUDACC__
   if(cap>UINT32_MAX/4)return;
   for(auto& w:pieces)if(w->capacity==cap){crossRows=w->contactRows.data;break;}
   int device=0,support=0,sm=0,blocks=0;
   check(cudaGetDevice(&device));check(cudaDeviceGetAttribute(&support,cudaDevAttrCooperativeLaunch,device));
   if(support){
     check(cudaDeviceGetAttribute(&sm,cudaDevAttrMultiProcessorCount,device));
     check(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&blocks,kApplyCrossGraph,128,0));
     crossBlocks=sm*blocks;
   }
#endif
   size_t bytes=size_t(cap)*sizeof(CrossPair)+(size_t(queries)*2+1+n+size_t(cap)*3+3)*sizeof(U)+sizeof(CrossPlan);
   if(bytes>budget-usedBytes)return;
   try{crossPairs.allocate(cap);crossPlan.allocate(1);crossCounts.allocate(queries);crossOffsets.allocate(size_t(queries)+1);crossLast.allocate(n);crossLevelOffsets.allocate(size_t(cap)+2);crossLevelOrder.allocate(cap);crossLevelCursor.allocate(size_t(cap)+1);crossCapacity=cap;}
   catch(const std::exception&){crossPairs.release();crossPlan.release();crossCounts.release();crossOffsets.release();crossLast.release();crossLevelOffsets.release();crossLevelOrder.release();crossLevelCursor.release();crossCapacity=0;}
 }
#ifdef BIOME_METAL
 Buffer<MetalGateState> metalGate;
#endif
 std::vector<U> seamOffsets,positive,sharedChart;
 U n=0,f=0;bool pending=false;
 static Header nextHeader(){HostScope cost(HostPhase::Input,sizeof(Header));Header h{};require(fread(&h,sizeof(h),1,stdin)==1&&h.magic==MAGIC,"Missing coupled header");return h;}
 template<class T> static void copyPart(T*dst,const T*src,size_t n){
   if(!n)return;
   HostScope cost(HostPhase::Copy,n*sizeof(T));GPU_PROFILE_BYTES(Copy,n*sizeof(T));
#ifdef __CUDACC__
   check(cudaMemcpyAsync(dst,src,n*sizeof(T),cudaMemcpyDeviceToDevice,stream));
#elif defined(BIOME_METAL)
   metalRuntime().copy(dst,src,n*sizeof(T));
#else
   std::copy_n(src,n,dst);
#endif
 }
 void setup(Header h){
   require(pieces.empty()&&h.n>1&&h.n<=budget/sizeof(Worker),"Invalid coupled chart count");
   offsets={0};faceOffsets={0};
   for(U i=0;i<h.n;i++){
     auto p=std::make_unique<Worker>();p->deferredIndex=i;Header x=nextHeader();
     require(x.op==1&&x.n<=UINT32_MAX-n&&x.f<=UINT32_MAX-f,"Invalid coupled chart");
     p->setup(x);Header t=nextHeader();require(t.op==6||t.op==281,"Missing coupled contact topology");p->setupContact(t);
     n+=x.n;f+=x.f;offsets.push_back(n);faceOffsets.push_back(f);pieces.push_back(std::move(p));
   }
   require(size_t(h.n)<=budget/sizeof(U)/n&&size_t(h.n)<=UINT32_MAX/n&&size_t(h.n)<=budget/sizeof(U)/h.n,"Coupled receipt admission exceeded");
   joinedP.allocate(n);joinedInv.allocate(n);ranks.allocate(size_t(n)*h.n);touched.allocate(size_t(h.n)*h.n);clock.allocate(1);
   shared.init.n=n;
#if defined(__CUDACC__) || defined(BIOME_METAL)
   prepareCrossWorkspace();
#endif
   for(U i=0;i<h.n;i++)copyPart(joinedInv.data+offsets[i],pieces[i]->inv.data,pieces[i]->init.n);
   require(h.n<=UINT32_MAX,"Invalid article count");
   Reply r{MAGIC,0,
#ifdef __CUDACC__
     2,
#elif defined(BIOME_METAL)
     1,
#else
     0,
#endif
     n,f,0,0,h.n,0,0,0,0};emit(&r,1);flushOutput();
 }
 void prepareSeams(){
   U count=U(pieces.size());size_t pairs=size_t(count)*count;
   auto columns=readArray<U>(pairs*3);seamOffsets.assign(pairs+1,0);positive.resize(pairs);sharedChart.resize(pairs);
   for(size_t i=0;i<pairs;i++){
     positive[i]=columns[i*3];sharedChart[i]=columns[i*3+2];require(positive[i]<=1&&sharedChart[i]<=3&&columns[i*3+1]<=UINT32_MAX-seamOffsets[i],"Invalid coupled seam count");
     seamOffsets[i+1]=seamOffsets[i]+columns[i*3+1];
   }
   require(seamOffsets.back()<=budget/sizeof(BoundaryJoin),"Coupled seam admission exceeded");
   auto rows=readArray<BoundaryJoin>(seamOffsets.back());
   for(U i=0;i<count;i++)for(U j=0;j<count;j++)for(U k=seamOffsets[size_t(i)*count+j];k<seamOffsets[size_t(i)*count+j+1];k++){
     const auto& row=rows[k];require(i!=j&&row.firstN>=1&&row.firstN<=2&&row.secondN>=1&&row.secondN<=2,"Invalid coupled seam");
     for(U t=0;t<row.firstN;t++)require(row.first[t]<pieces[i]->init.n,"Invalid first seam address");
     for(U t=0;t<row.secondN;t++)require(row.second[t]<pieces[j]->init.n,"Invalid second seam address");
   }
   if(seamRows.n!=rows.size())seamRows.allocate(rows.size());seamRows.upload(rows.data());
 }
 std::vector<Header> headers;
 void prepare(Header h){
   require(!pending&&h.n==pieces.size()&&h.dt>0&&isFinite(h.dt)&&h.passes>0,"Invalid coupled interval");
   headers.clear();U count=U(pieces.size());
   for(U i=0;i<count;i++){
     Header x=nextHeader();auto& w=*pieces[i];
     require(w.isIntegrated(x)&&!x.n&&!x.incidents&&x.dt==h.dt&&x.passes==h.passes,"Invalid coupled article interval");
     w.prepareConstraints(x);headers.push_back(x);
   }
   Header sharedHeader=nextHeader();require(sharedHeader.op==257||sharedHeader.op==260,"Missing shared attachment packet");
   HostScope cost(HostPhase::Prepare);shared.prepareLinks(sharedHeader);prepareSeams();
 }
 void gather(bool accepted){
   for(U i=0;i<pieces.size();i++)copyPart(joinedP.data+offsets[i],accepted?pieces[i]->acceptedP.data:pieces[i]->p.data,pieces[i]->init.n);
 }
 std::vector<Reply> stepPrepared(Header h,U prefix=0){HostScope cost(HostPhase::Solve);
   require(!pending,"Pending coupled candidate");
   auto started=std::chrono::steady_clock::now();std::vector<Scene> scenes;
#ifdef BIOME_METAL
   double metalStart=metalRuntime().elapsed;
#endif
   U count=U(pieces.size());
   for(auto& r:headers){r.dt=h.dt;r.passes=h.passes;}
#ifdef __CUDACC__
   if(!prefix){check(cudaMemsetAsync(ranks.data,255,ranks.n*sizeof(U),stream));check(cudaMemsetAsync(touched.data,0,touched.n*sizeof(U),stream));check(cudaMemsetAsync(clock.data,0,clock.n*sizeof(U),stream));}
   check(cudaEventRecord(intervalBegin,stream));
#else
   if(!prefix){std::fill_n(ranks.data,ranks.n,UINT32_MAX);std::fill_n(touched.data,touched.n,0);*clock.data=0;}
#endif
   for(U i=0;i<count;i++)scenes.push_back(pieces[i]->beginInterval(headers[i],prefix));
   Scene attachment{};attachment.n=n;attachment.p=joinedP.data;attachment.inv=joinedInv.data;attachment.dt=h.dt;
#ifdef BIOME_METAL
   bool full=std::all_of(pieces.begin(),pieces.end(),[](auto& w){return w->canBatchInterval();});std::unique_ptr<MetalRuntime::Batch> whole;
   if(full){if(!metalGate.n)metalGate.allocate(1);whole=std::make_unique<MetalRuntime::Batch>(metalRuntime(),true);metalRuntime().resetGate(metalGate.data);}
#endif
   for(U pass=prefix;pass<h.passes;pass++){
#ifdef BIOME_METAL
     std::unique_ptr<MetalRuntime::Batch> batch;
     if(full){metalRuntime().beginSweep();for(auto row:scenes)metalRuntime().checkSweep(row.control);metalRuntime().countSweep();}
     else{if(std::any_of(scenes.begin(),scenes.end(),[](auto s){return s.control->failure!=0;}))break;batch=std::make_unique<MetalRuntime::Batch>(metalRuntime());}
#elif !defined(__CUDACC__)
     if(std::any_of(scenes.begin(),scenes.end(),[](auto s){return s.control->failure!=0;}))break;
#endif
     for(U i=0;i<count;i++)pieces[i]->descend(scenes[i],pass);
     if(shared.links.n){
       // Device-to-device gather/scatter across article allocations.
       for(U i=0;i<count;i++)copyPart(joinedP.data+offsets[i],scenes[i].p,scenes[i].n);
       shared.projectAttachments(attachment);
       for(U i=0;i<count;i++)copyPart(scenes[i].p,joinedP.data+offsets[i],scenes[i].n);
     }
     for(U i=0;i<count;i++)pieces[i]->observeEnvelope(scenes[i]);
     // The coupled CPU path freezes every owner's bounds BEFORE any pair
     // correction, then processes owner pairs in exact nested order.
     bool deferredValid=true;
     if(std::any_of(pieces.begin(),pieces.end(),[](auto& w){return w->deferredFlags!=0;})){
       // Only a missing-order topology needs this one-time scalar
       // custody check across all owners, never established sweeps.
       for(auto& w:pieces){Control control{};w->ctl.download(&control);if(control.failure)deferredValid=false;}
       for(auto& w:pieces)w->deferredSuppressed=!deferredValid;
     }
     for(auto& w:pieces)if(!w->deferredFlags||deferredValid)w->refitContact(h.dt);
     for(U i=0;i<count;i++)for(U j=0;j<count;j++){
       if(i==j){pieces[i]->solveContact(h.dt,false);continue;}
       if(pieces[i]->deferredFlags||pieces[j]->deferredFlags)continue;
       size_t k=size_t(i)*count+j;
       GPU_PROFILE(CrossPairs);CrossContact c{pieces[i]->contactScene(h.dt),pieces[j]->contactScene(h.dt),
         seamRows.n?seamRows.data+seamOffsets[k]:nullptr,seamOffsets[k+1]-seamOffsets[k],
         ranks.data+size_t(j)*n+offsets[i],ranks.data+size_t(i)*n+offsets[j],clock.data,
         touched.data+k,bool(positive[k]),bool(sharedChart[k]&1),bool(sharedChart[k]&2)};
#ifdef __CUDACC__
       projectCross(c,i<=j);
#elif defined(BIOME_METAL)
       if(crossCapacity){
         CrossWorkspace w{c.a.n+(i<=j?c.a.edges:0),crossCapacity,crossCounts.data,crossOffsets.data,crossPairs.data,crossLast.data,crossLevelOffsets.data,crossLevelOrder.data,crossLevelCursor.data,crossPlan.data};
         metalRuntime().crossLayers(c,w,i<=j);
       }else metalRuntime().cross(c,i<=j);
#else
       CPU_PHASE(CrossContact);orderedCross(c,i<=j);
#endif
     }
     for(U i=0;i<count;i++)pieces[i]->projectExternal(scenes[i],headers[i],pass,false);
     for(U i=0;i<count;i++){auto& w=*pieces[i];if(w.skinProtocol&&(w.skinEvery||pass+1==h.passes)){w.solveSkin(h.dt);w.observeEnvelope(scenes[i]);}}
#ifdef BIOME_METAL
     if(batch)batch->finish();
#endif
   }
#ifdef BIOME_METAL
   if(whole){whole->finish();MetalGateState g{};metalGate.download(&g);for(auto& w:pieces)w->metalDescents=g.sweeps;}
#endif
   for(U i=0;i<count;i++)pieces[i]->finishInterval(scenes[i],true);
#ifdef __CUDACC__
   float ms=intervalElapsed();
#else
   #ifdef BIOME_METAL
   double ms=metalRuntime().elapsed-metalStart;
#else
   double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();
#endif
#endif
   double wall=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();
   std::vector<Reply> rows;bool failure=false;
   for(U i=0;i<count;i++){auto r=pieces[i]->receipt(headers[i],wall,ms);failure|=r.status!=0;rows.push_back(r);}
   pending=!failure;
   if(failure)for(auto& p:pieces)p->pending=false;
   return rows;
 }
 // Cross-clock projection has no gravity, membrane update, or history
 // advancement. All six possible ordered passes stay device resident.
 // Only the original scalar stopping condition is evaluated on device.
 void crossClock(Header h){HostScope cost(HostPhase::Solve);
   const U count=U(pieces.size()),left=h.f;
   require(!pending&&h.n==count&&left>0&&left<count&&h.dt>0&&isFinite(h.dt),"Invalid cross-clock partition");
   prepareSeams();
   auto& pass=crossPass;auto& total=crossTotal;pass.allocate(1);total.allocate(1);pass.zeroScalar();total.zeroScalar();
#ifdef __CUDACC__
   check(cudaMemsetAsync(ranks.data,255,ranks.n*sizeof(U),stream));check(cudaMemsetAsync(touched.data,0,touched.n*sizeof(U),stream));check(cudaMemsetAsync(clock.data,0,clock.n*sizeof(U),stream));
#else
   std::fill_n(ranks.data,ranks.n,UINT32_MAX);std::fill_n(touched.data,touched.n,0);*clock.data=0;
#endif
   for(auto& w:pieces){
     w->p.copy(w->acceptedP);w->prev.copy(w->acceptedPrev);w->q.copy(w->acceptedQ);w->ctl.zeroScalar();
     // The fresh material-order exchange precedes the device-only passes.
     if(w->deferredFlags)w->refitContact(h.dt);
   }
#ifdef BIOME_METAL
   MetalRuntime::Batch batch(metalRuntime(),true);
#endif
   CrossContact summary{pieces.front()->contactScene(h.dt),pieces.back()->contactScene(h.dt),nullptr,0,nullptr,nullptr,nullptr,nullptr,false,false,false,true};
   summary.a.report=pass.data;summary.b.report=total.data;
   for(U sweep=0;sweep<6;sweep++){
     for(auto& w:pieces)w->refitContact(h.dt);
     for(U i=0;i<count;i++)for(U j=0;j<count;j++){
       if((i<left)==(j<left))continue;
       size_t k=size_t(i)*count+j;
       GPU_PROFILE(CrossPairs);CrossContact c{pieces[i]->contactScene(h.dt),pieces[j]->contactScene(h.dt),
         seamRows.n?seamRows.data+seamOffsets[k]:nullptr,seamOffsets[k+1]-seamOffsets[k],
         ranks.data+size_t(j)*n+offsets[i],ranks.data+size_t(i)*n+offsets[j],clock.data,
         touched.data+k,bool(positive[k]),bool(sharedChart[k]&1),bool(sharedChart[k]&2),true};
       c.a.report=pass.data;
       // Only the diagnostic impulse fold needs the original left-to-right order.
#ifdef __CUDACC__
       projectCross(c,i<=j);
#elif defined(BIOME_METAL)
       metalRuntime().cross(c,i<=j);
#else
       CPU_PHASE(CrossContact);orderedCross(c,i<=j);
#endif
     }
#ifdef __CUDACC__
     {kCrossClockAdvance<<<1,1,0,stream>>>(summary);traceLaunch("kCrossClockAdvance");}
#elif defined(BIOME_METAL)
     metalRuntime().crossClockAdvance(summary);
#else
     crossClockAdvance(summary);
#endif
   }
#ifdef BIOME_METAL
   batch.finish();
#elif defined(__CUDACC__)
   check(cudaGetLastError());waitStream();
#endif
   ContactStats receipt{};total.download(&receipt);
   U head[]{0x31434354u,
#ifdef __CUDACC__
   2,
#elif defined(BIOME_METAL)
   1,
#else
   0,
#endif
   count,n};emit(head,4);emit(&receipt,1);
   for(auto& w:pieces){auto& a=staging.p;a.resize(w->init.n);w->p.download(a.data());emit(a.data(),a.size());}
   emitRanks();
   // Candidate lives in the real shared caller until its independent
   // wardrobe and room writeback succeeds. No native time is advanced.
 }
 void emitRanks(){
   auto& values=staging.ranks;
   for(const auto* src:{&ranks,&touched}){
     values.resize(src->n);src->download(values.data());emit(values.data(),values.size());
   }
   flushOutput();
 }
 void emitCandidate(const std::vector<Reply>& rows){
   for(U i=0;i<pieces.size();i++){pieces[i]->candidate(rows[i]);pieces[i]->emitConstraints();}
   auto& a=staging.links;a.resize(shared.links.n);shared.links.download(a.data());
   auto& lambda=staging.forces;lambda.clear();for(const auto& row:a)lambda.push_back(row.lambda);emit(lambda.data(),lambda.size());
   emitRanks();
 }
 void step(Header h){prepare(h);auto rows=stepPrepared(h);emitCandidate(rows);}
 void commit(bool accept){
   require(pending,"No coupled candidate");for(auto& p:pieces){if(accept)p->commit();else p->pending=false;}pending=false;
 }
 void reset(Header h){
   require(!pending&&h.n==pieces.size(),"Invalid coupled rewind");
   for(auto& p:pieces){Header x=nextHeader();require(x.op==262,"Missing numeric article checkpoint");p->resetAccepted(x);}
 }
};
