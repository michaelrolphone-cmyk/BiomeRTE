// Explicit benchmark-only Metal host for the same native Worker. Shared
// buffers retain the original binary64 bytes. Shell kernels use actual
// GPU addresses, not host pointer values. CPU contact remaining in this
// partial qualification shares memory but is not claimed as GPU work.
#include <map>
#include <string>
#include <cstddef>
struct MetalLinkArguments {Attachment* links;SampleTable samples;U count;};
struct MetalSupportArguments {Support* support;double radius,muS,muK;U continuous;};
struct MetalBoxArguments {const RigidBox* boxes;double* reactions;const U* admitted;U count,first;double muS,muK;};
struct MetalRigidFrame {Vec p,old;U node,next,remaining,hit;};
struct MetalRigidScene {const RigidNode* nodes;const U* roots;const RigidPlane* planes;const SurfaceCell* cells;U count;MetalRigidFrame* stack;U depth;};
struct MetalRigidArguments {MetalRigidScene shapes;double* reactions;const U* admitted;double muS,muK;U first;};
struct MetalLegacyArguments {Vec* faces;double* hinges;U reverse;};
struct MetalSkinEndpoints {const Vec* start;const Vec* end;Vec* p;Vec* prev;U n;double from,to;};
struct MetalCapsuleEndpoints {const CapsuleInput* originals;CapsuleInput* current;U n;double from,to;};
struct MetalEnvelopeArgs {Bounds* bounds;const Bounds* step;const Attachment* links;const U* ids;U n,initial;};
struct MetalAdmissionArgs {const Bounds* bounds;const RigidBox* boxes;const CapsuleInput* caps;const RigidNode* nodes;const U* roots;U* boxMask;U* capsuleMask;U* rigidMask;U boxesN,capsulesN,rigidN;};
struct MetalFloorProofArgs {const Vec* p;const Vec* prev;U* result;U n;double radius;};
struct MetalGateState {U allowed,sweeps;};
struct MetalGateArgs {MetalGateState* state;};
struct MetalGateCheck {MetalGateState* state;const Control* control;};
struct MetalDrivenArguments {Attachment* links;const DrivenInput* rows;SampleTable samples;DrivenWork* result;U n;double from,to;};
struct MetalPotentialArguments {const Attachment* links;SampleTable samples;double* result;U n;};
struct MetalLegacySchedule {const U* faceOrder;const U* faceOffsets;const U* hingeOrder;const U* hingeOffsets;U faceLevels,hingeLevels;};
struct MetalLegacyLayerArguments {Vec* faces;double* hinges;MetalLegacySchedule plan;};
struct MetalCrossLayerArgs {CrossWorkspace w;U edges;};
struct MetalRuntime {
 id<MTLDevice> device;
 id<MTLCommandQueue> queue;
 id<MTLLibrary> library;
 std::map<uintptr_t,id<MTLBuffer>> buffers;
 std::map<std::string,id<MTLComputePipelineState>> pipelines;
 double elapsed=0;U commandBatches=0,wholeTrialBatches=0,sweepBatches=0,receiptBatches=0;
 bool batching=false,wholeBatch=false,receiptBatch=false;MetalGateState* gate=nullptr;
 id<MTLCommandBuffer> batchCommand=nil;
 id<MTLComputeCommandEncoder> batchEncoder=nil;
 std::vector<id<MTLBuffer>> descriptors;
 MetalRuntime(){
   @autoreleasepool{
     device=MTLCreateSystemDefaultDevice();if(!device)throw std::runtime_error("No Metal device");
     fprintf(stderr,"%s\n",device.name.UTF8String);
     queue=[device newCommandQueue];if(!queue)throw std::runtime_error("No Metal queue");
     MTLCompileOptions* opts=[MTLCompileOptions new];opts.fastMathEnabled=NO;NSError* error=nil;
     library=[device newLibraryWithSource:[NSString stringWithUTF8String:biomeMetalSource] options:opts error:&error];
     if(!library)throw std::runtime_error(error.localizedDescription.UTF8String);
     id<MTLBuffer> out=[device newBufferWithLength:44*sizeof(uint64_t) options:MTLResourceStorageModeShared];
     id<MTLCommandBuffer> cmd=[queue commandBuffer];id<MTLComputeCommandEncoder> enc=[cmd computeCommandEncoder];
     auto p=pipeline("shellLayout");[enc setComputePipelineState:p];[enc setBuffer:out offset:0 atIndex:0];
     [enc dispatchThreads:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(1,1,1)];[enc endEncoding];finish(cmd);
     const uint64_t want[]={sizeof(Scene),sizeof(Vec),sizeof(Material),sizeof(Face),sizeof(Hinge),sizeof(FaceWork),sizeof(HingeWork),sizeof(Control),sizeof(ContactScene),sizeof(ContactNode),sizeof(Bounds),sizeof(ContactStats),sizeof(CapsuleScene),sizeof(SkinContactScene),sizeof(CrossContact),sizeof(KinematicStats),sizeof(Attachment),sizeof(SampleTable),sizeof(Support),sizeof(RigidBox),sizeof(MetalLinkArguments),sizeof(MetalSupportArguments),sizeof(MetalBoxArguments),sizeof(OccupancyGrid),sizeof(OccupancyArm),sizeof(OccupancyTrial),sizeof(MetalRigidFrame),sizeof(MetalRigidScene),sizeof(MetalRigidArguments),sizeof(RigidNode),sizeof(MetalLegacyArguments),sizeof(MetalLegacyLayerArguments),sizeof(ContactWorkspace),sizeof(ContactPair),sizeof(ContactPlan),sizeof(CrossWorkspace),sizeof(MetalCrossLayerArgs),sizeof(CrossPair),sizeof(SkinWorkspace),sizeof(SkinPair),sizeof(SkinPlan),sizeof(OuterTrialWork),sizeof(OuterWorkOwner),sizeof(OuterWorkFinish)};
     const auto* got=static_cast<const uint64_t*>(out.contents);
     for(int i=0;i<44;i++)if(got[i]!=want[i])throw std::runtime_error("Metal native shared ABI differs");
   }
 }
 ~MetalRuntime(){fprintf(stderr,"Metal runtime batches=%u wholeTrials=%u sweeps=%u receipts=%u\n",commandBatches,wholeTrialBatches,sweepBatches,receiptBatches);}
 id<MTLComputePipelineState> pipeline(const char* name){
   auto it=pipelines.find(name);if(it!=pipelines.end())return it->second;
   NSError* error=nil;id<MTLFunction> fn=[library newFunctionWithName:[NSString stringWithUTF8String:name]];
   if(!fn)throw std::runtime_error("Missing generated Metal kernel");
   id<MTLComputePipelineState> p=[device newComputePipelineStateWithFunction:fn error:&error];
   if(!p)throw std::runtime_error(error.localizedDescription.UTF8String);pipelines.emplace(name,p);return p;
 }
 void finish(id<MTLCommandBuffer> cmd){
   auto start=std::chrono::steady_clock::now();[cmd commit];[cmd waitUntilCompleted];
   if(cmd.status!=MTLCommandBufferStatusCompleted)throw std::runtime_error(cmd.error.localizedDescription.UTF8String);
   elapsed+=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
 }
 void endEncoder(){if(batchEncoder){[batchEncoder endEncoding];batchEncoder=nil;}}
 void flush(){
   endEncoder();
   if(batchCommand){auto cmd=batchCommand;batchCommand=nil;try{finish(cmd);commandBatches++;}catch(...){descriptors.clear();throw;}descriptors.clear();}
 }
 void beginBatch(bool whole=false,bool receipt=false){if(batching||whole&&receipt)throw std::runtime_error("Invalid Metal work batch");batching=true;wholeBatch=whole;receiptBatch=receipt;}
 void endBatch(){batching=false;gate=nullptr;flush();if(wholeBatch)wholeTrialBatches++;else if(receiptBatch)receiptBatches++;else sweepBatches++;wholeBatch=receiptBatch=false;}
 struct Batch {
   MetalRuntime& r;bool active=true;
   explicit Batch(MetalRuntime& x,bool whole=false,bool receipt=false):r(x){r.beginBatch(whole,receipt);}
   void finish(){if(!active)return;active=false;r.endBatch();}
   ~Batch(){if(active){try{r.endBatch();}catch(...){/* primary numerical exception is already propagating */}}}
 };
 template<class Run> void encode(Run run){
   @autoreleasepool{
     if(batching){
       if(!batchCommand)batchCommand=[queue commandBuffer];
       if(!batchEncoder)batchEncoder=[batchCommand computeCommandEncoder];
       if(!batchCommand||!batchEncoder)throw std::runtime_error("Metal device batch unavailable");
       run(batchEncoder);return;
     }
     id<MTLCommandBuffer> cmd=[queue commandBuffer];id<MTLComputeCommandEncoder> enc=[cmd computeCommandEncoder];
     if(!cmd||!enc)throw std::runtime_error("Metal numerical command unavailable");
     run(enc);[enc endEncoding];finish(cmd);descriptors.clear();
   }
 }
 std::pair<id<MTLBuffer>,NSUInteger> locate(const void* p,size_t bytes){
   uintptr_t address=reinterpret_cast<uintptr_t>(p);auto it=buffers.upper_bound(address);
   if(it==buffers.begin())throw std::runtime_error("Unregistered Metal copy pointer");
   --it;id<MTLBuffer> b=it->second;auto offset=address-it->first;
   if(offset>b.length||bytes>b.length-offset)throw std::runtime_error("Metal copy outside owned resource");
   return {b,offset};
 }
 void copy(void* dst,const void* src,size_t bytes){
   if(!bytes||dst==src)return;
   @autoreleasepool{
     auto a=locate(src,bytes),b=locate(dst,bytes);
     id<MTLCommandBuffer> cmd;
     if(batching){endEncoder();if(!batchCommand)batchCommand=[queue commandBuffer];cmd=batchCommand;}
     else cmd=[queue commandBuffer];
     id<MTLBlitCommandEncoder> enc=[cmd blitCommandEncoder];if(!cmd||!enc)throw std::runtime_error("Metal device copy unavailable");
     [enc copyFromBuffer:a.first sourceOffset:a.second toBuffer:b.first destinationOffset:b.second size:bytes];[enc endEncoding];
     if(!batching)finish(cmd);
   }
 }
 void* allocate(size_t size){
   flush();
   @autoreleasepool{
     id<MTLBuffer> b=[device newBufferWithLength:size options:MTLResourceStorageModeShared];
     if(!b||!b.contents)throw std::runtime_error("Metal shared buffer allocation failed");
     void* p=b.contents;buffers.emplace(reinterpret_cast<uintptr_t>(p),b);return p;
   }
 }
 void release(void* p){flush();auto it=buffers.find(reinterpret_cast<uintptr_t>(p));if(it==buffers.end())throw std::runtime_error("Unknown Metal native buffer");buffers.erase(it);}
 template<class T> void translate(T*& p,id<MTLComputeCommandEncoder> enc){
   if(!p)return;
   uintptr_t address=reinterpret_cast<uintptr_t>(p);auto it=buffers.upper_bound(address);
   if(it==buffers.begin())throw std::runtime_error("Unregistered Metal pointer");
   --it;id<MTLBuffer> b=it->second;auto offset=address-it->first;
   if(offset>=b.length)throw std::runtime_error("Metal pointer outside owned resource");
   [enc useResource:b usage:MTLResourceUsageRead|MTLResourceUsageWrite];
   p=reinterpret_cast<T*>(b.gpuAddress+offset);
 }
 Scene scene(Scene s,id<MTLComputeCommandEncoder> enc){
#define TRANSLATE(field) translate(s.field,enc)
   TRANSLATE(faces);TRANSLATE(hinges);TRANSLATE(materials);TRANSLATE(offsets);TRANSLATE(incident);TRANSLATE(inv);
   TRANSLATE(p);TRANSLATE(prev);TRANSLATE(predicted);TRANSLATE(old);TRANSLATE(direction);TRANSLATE(q);TRANSLATE(nodeDiag);
   TRANSLATE(nodeEnergy);TRANSLATE(fw);TRANSLATE(hw);TRANSLATE(control);
   TRANSLATE(occupancyRoots);TRANSLATE(occupancyTrial);TRANSLATE(occupancyAccepted);TRANSLATE(occupancyReactions);
   TRANSLATE(occupancyRanks);TRANSLATE(occupancySequence);TRANSLATE(occupancyTouched);
   if(s.occupancyCount){
     size_t bytes=size_t(s.occupancyCount)*sizeof(OccupancyGrid);
     id<MTLBuffer> grid=[device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
     if(!grid)throw std::runtime_error("Metal occupancy descriptor allocation failed");
     auto* rows=static_cast<OccupancyGrid*>(grid.contents);memcpy(rows,s.occupancy,bytes);
     for(U i=0;i<s.occupancyCount;i++){translate(rows[i].field,enc);translate(rows[i].arms,enc);}
     [enc useResource:grid usage:MTLResourceUsageRead];s.occupancy=reinterpret_cast<const OccupancyGrid*>(grid.gpuAddress);
     descriptors.push_back(grid);
   }
#undef TRANSLATE
   return s;
 }
 ContactScene contact(ContactScene c,id<MTLComputeCommandEncoder> enc){
#define TRANSLATE(field) translate(c.field,enc)
   TRANSLATE(p);TRANSLATE(prev);TRANSLATE(inv);TRANSLATE(edge);TRANSLATE(edgeOrder);TRANSLATE(triTree);TRANSLATE(edgeTree);
   TRANSLATE(points);TRANSLATE(triangles);TRANSLATE(edgeBounds);TRANSLATE(report);TRANSLATE(reference);TRANSLATE(uv);TRANSLATE(neighborOffsets);TRANSLATE(neighbors);
#undef TRANSLATE
   return c;
 }
 template<class Run> void contactCommand(ContactScene c,Run run){
   encode([&](id<MTLComputeCommandEncoder> enc){auto gpu=contact(c,enc);[enc setBytes:&gpu length:sizeof(gpu) atIndex:0];run(enc);});
 }
 void refit(ContactScene c,U depth){contactCommand(c,[&](id<MTLComputeCommandEncoder> enc){
   launch(enc,"contactPoints",c.n);
   for(int d=int(depth);d>=0;d--){U row=U(d);[enc setBytes:&row length:sizeof(row) atIndex:1];launch(enc,"contactRefit",std::max(c.triNodes,c.edgeNodes));}
 });}
 void self(ContactScene c,ContactWorkspace w){
   contactCommand(c,[&](id<MTLComputeCommandEncoder> enc){
     if(!w.capacity){launch(enc,"contactSelf",1);return;}
     translate(w.counts,enc);translate(w.offsets,enc);translate(w.pairs,enc);translate(w.rows,enc);translate(w.last,enc);translate(w.levelOffsets,enc);translate(w.levelOrder,enc);translate(w.levelCursor,enc);translate(w.plan,enc);
     [enc setBytes:&w length:sizeof(w) atIndex:1];launch(enc,"contactPlanInit",1);launch(enc,"contactCountPairs",w.queries);launch(enc,"contactPrefix",1);launch(enc,"contactEmitPairs",w.queries);launch(enc,"contactLayers",1);
     auto p=pipeline("contactApplyLayers");[enc setComputePipelineState:p];bindGate(enc);
     NSUInteger lanes=p.threadExecutionWidth,group=std::min(p.maxTotalThreadsPerThreadgroup,lanes*4);
     [enc dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(group,1,1)];[enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
   });
 }
 template<class Payload,class Translate,class Run> void numericalCommand(Payload value,Translate addresses,Run run){
   encode([&](id<MTLComputeCommandEncoder> enc){addresses(value,enc);[enc setBytes:&value length:sizeof(value) atIndex:0];run(enc);});
 }
 void capsules(CapsuleScene c){numericalCommand(c,[&](CapsuleScene& r,id<MTLComputeCommandEncoder> enc){
#define T(field) translate(r.field,enc)
   T(p);T(prev);T(inv);T(materialFaces);T(materialEdges);T(bodies);T(points);T(ranks);T(result);T(admitted);
#undef T
 },[&](id<MTLComputeCommandEncoder> enc){launch(enc,"capsulePoints",c.n);launch(enc,"capsuleContact",1);});}
 void skin(SkinContactScene c){numericalCommand(c,[&](SkinContactScene& r,id<MTLComputeCommandEncoder> enc){
   r.cloth=contact(r.cloth,enc);r.skin=contact(r.skin,enc);translate(r.faceOffset,enc);translate(r.incidentFaces,enc);translate(r.authoredFaces,enc);translate(r.ranks,enc);translate(r.result,enc);
 },[&](id<MTLComputeCommandEncoder> enc){launch(enc,"skinContact",1);});}
 void skinLayers(SkinContactScene c,SkinWorkspace w){
   numericalCommand(c,[&](SkinContactScene& r,id<MTLComputeCommandEncoder> enc){
     r.cloth=contact(r.cloth,enc);r.skin=contact(r.skin,enc);translate(r.faceOffset,enc);translate(r.incidentFaces,enc);translate(r.authoredFaces,enc);translate(r.ranks,enc);translate(r.result,enc);
   },[&](id<MTLComputeCommandEncoder> enc){
     auto a=w;translate(a.counts,enc);translate(a.offsets,enc);translate(a.pairs,enc);translate(a.rows,enc);translate(a.last,enc);translate(a.levelOffsets,enc);translate(a.levelOrder,enc);translate(a.levelCursor,enc);translate(a.plan,enc);
     [enc setBytes:&a length:sizeof(a) atIndex:1];launch(enc,"skinCountKernel",w.queries);launch(enc,"skinPrefixKernel",1);launch(enc,"skinEmitKernel",w.queries);launch(enc,"skinLayersKernel",1);
     auto p=pipeline("skinApplyKernel");[enc setComputePipelineState:p];bindGate(enc);NSUInteger lanes=p.threadExecutionWidth,group=std::min(p.maxTotalThreadsPerThreadgroup,lanes*4);
     [enc dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(group,1,1)];[enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
   });
 }
 void cross(CrossContact c,bool edges){numericalCommand(c,[&](CrossContact& r,id<MTLComputeCommandEncoder> enc){
   r.a=contact(r.a,enc);r.b=contact(r.b,enc);
   translate(r.joins,enc);translate(r.rankA,enc);translate(r.rankB,enc);translate(r.clock,enc);translate(r.touched,enc);
 },[&](id<MTLComputeCommandEncoder> enc){U row=edges;[enc setBytes:&row length:sizeof(row) atIndex:1];launch(enc,"crossContactKernel",1);});}
 void crossClockAdvance(CrossContact c){numericalCommand(c,[&](CrossContact& r,id<MTLComputeCommandEncoder> enc){r.a=contact(r.a,enc);r.b=contact(r.b,enc);translate(r.joins,enc);translate(r.rankA,enc);translate(r.rankB,enc);translate(r.clock,enc);translate(r.touched,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"crossClockAdvanceKernel",1);});}
 void bindGate(id<MTLComputeCommandEncoder> enc){
   MetalGateArgs a{gate};translate(a.state,enc);[enc setBytes:&a length:sizeof(a) atIndex:7];
 }
 void resetGate(MetalGateState* state){gate=state;MetalGateArgs a{gate};numericalCommand(a,[&](MetalGateArgs& r,id<MTLComputeCommandEncoder> enc){translate(r.state,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"gateReset",1);});}
 void beginSweep(){MetalGateArgs a{gate};numericalCommand(a,[&](MetalGateArgs& r,id<MTLComputeCommandEncoder> enc){translate(r.state,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"gatePass",1);});}
 void checkSweep(const Control* c){MetalGateCheck a{gate,c};numericalCommand(a,[&](MetalGateCheck& r,id<MTLComputeCommandEncoder> enc){translate(r.state,enc);translate(r.control,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"gateCheck",1);});}
 void countSweep(){MetalGateArgs a{gate};numericalCommand(a,[&](MetalGateArgs& r,id<MTLComputeCommandEncoder> enc){translate(r.state,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"gateCount",1);});}
 void crossLayers(CrossContact c,CrossWorkspace w,bool edges){
   numericalCommand(c,[&](CrossContact& r,id<MTLComputeCommandEncoder> enc){
     r.a=contact(r.a,enc);r.b=contact(r.b,enc);translate(r.joins,enc);translate(r.rankA,enc);translate(r.rankB,enc);translate(r.clock,enc);translate(r.touched,enc);
   },[&](id<MTLComputeCommandEncoder> enc){
     MetalCrossLayerArgs a{w,U(edges)};translate(a.w.counts,enc);translate(a.w.offsets,enc);translate(a.w.pairs,enc);translate(a.w.last,enc);translate(a.w.levelOffsets,enc);translate(a.w.levelOrder,enc);translate(a.w.levelCursor,enc);translate(a.w.plan,enc);
     [enc setBytes:&a length:sizeof(a) atIndex:1];launch(enc,"crossCountKernel",w.queries);launch(enc,"crossPrefixKernel",1);launch(enc,"crossEmitKernel",w.queries);launch(enc,"crossLayersKernel",1);
     auto p=pipeline("crossApplyKernel");[enc setComputePipelineState:p];bindGate(enc);NSUInteger lanes=p.threadExecutionWidth,group=std::min(p.maxTotalThreadsPerThreadgroup,lanes*4);
     [enc dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(group,1,1)];[enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
   });
 }
 void launch(id<MTLComputeCommandEncoder> enc,const char* name,U n){
   if(!n)return;auto p=pipeline(name);[enc setComputePipelineState:p];bindGate(enc);
   NSUInteger group=std::min<NSUInteger>(p.threadExecutionWidth,n);
   [enc dispatchThreads:MTLSizeMake(n,1,1) threadsPerThreadgroup:MTLSizeMake(group,1,1)];
   [enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
 }
 template<class Run> void command(Scene s,Run run){
   encode([&](id<MTLComputeCommandEncoder> enc){auto gpu=scene(s,enc);[enc setBytes:&gpu length:sizeof(Scene) atIndex:0];run(enc);});
 }
 void predict(Scene s){command(s,[&](id<MTLComputeCommandEncoder> enc){launch(enc,"shellPredict",s.n);launch(enc,"shellInitialFace",s.f);launch(enc,"shellInitialHinge",s.h);if(s.occupancyCount)launch(enc,"shellOccupancyInit",s.n);});}
 void descend(Scene s){command(s,[&](id<MTLComputeCommandEncoder> enc){
   if(s.occupancyCount)launch(enc,"shellOccupancySweep",s.n);
   auto p=pipeline("shellDescentGroup");[enc setComputePipelineState:p];bindGate(enc);
   NSUInteger width=p.threadExecutionWidth,work=std::max(s.n,std::max(s.f,s.h));
   NSUInteger group=std::min(p.maxTotalThreadsPerThreadgroup,std::max(width,((work+width-1)/width)*width));
   [enc dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(group,1,1)];[enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
 });}
 void occupancyFinish(Scene s){command(s,[&](id<MTLComputeCommandEncoder> enc){launch(enc,"shellOccupancyFinish",1);});}
 void links(Scene s,Attachment* links,U count,SampleTable t){
   if(!count)return;command(s,[&](id<MTLComputeCommandEncoder> enc){
     MetalLinkArguments a{links,t,count};translate(a.links,enc);translate(a.samples.rows,enc);translate(a.samples.nodes,enc);translate(a.samples.grad,enc);
     [enc setBytes:&a length:sizeof(a) atIndex:1];launch(enc,"projectLinksKernel",1);
   });
 }
 void floor(Scene s,Support* support,double r,double ms,double mk,bool continuous){command(s,[&](id<MTLComputeCommandEncoder> enc){
   MetalSupportArguments a{support,r,ms,mk,U(continuous)};translate(a.support,enc);[enc setBytes:&a length:sizeof(a) atIndex:1];launch(enc,"floorContactKernel",s.n);
 });}
 void supportFinish(Scene s,Support* support){command(s,[&](id<MTLComputeCommandEncoder> enc){
   MetalSupportArguments a{support,0,0,0,0};translate(a.support,enc);[enc setBytes:&a length:sizeof(a) atIndex:1];launch(enc,"finishSupportKernel",s.n);
 });}
 void boxes(Scene s,const RigidBox* boxes,U count,double* reactions,double ms,double mk,bool first,const U* admitted){
   if(!count)return;command(s,[&](id<MTLComputeCommandEncoder> enc){
     MetalBoxArguments a{boxes,reactions,admitted,count,U(first),ms,mk};translate(a.boxes,enc);translate(a.reactions,enc);translate(a.admitted,enc);
     [enc setBytes:&a length:sizeof(a) atIndex:1];launch(enc,"projectBoxesKernel",s.n);
   });
 }
 void rigid(Scene s,RigidScene shapes,MetalRigidFrame* stack,U depth,double* reactions,double ms,double mk,bool first,const U* admitted){
   if(!shapes.count)return;command(s,[&](id<MTLComputeCommandEncoder> enc){
     MetalRigidArguments a{{shapes.nodes,shapes.roots,shapes.planes,shapes.cells,shapes.count,stack,depth},reactions,admitted,ms,mk,U(first)};
     translate(a.shapes.nodes,enc);translate(a.shapes.roots,enc);translate(a.shapes.planes,enc);translate(a.shapes.cells,enc);translate(a.shapes.stack,enc);
     translate(a.reactions,enc);translate(a.admitted,enc);[enc setBytes:&a length:sizeof(a) atIndex:1];launch(enc,"projectRigidKernel",s.n);
   });
 }
 void capsuleEndpoints(const CapsuleInput* source,CapsuleInput* current,U n,double from,double to){
   MetalCapsuleEndpoints a{source,current,n,from,to};
   numericalCommand(a,[&](MetalCapsuleEndpoints& r,id<MTLComputeCommandEncoder> enc){translate(r.originals,enc);translate(r.current,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"capsuleEndpoints",n);});
 }
 void observe(Scene s,Bounds* b,bool initial){
   command(s,[&](id<MTLComputeCommandEncoder> enc){
     MetalEnvelopeArgs a{b,nullptr,nullptr,nullptr,0,U(initial)};translate(a.bounds,enc);[enc setBytes:&a length:sizeof(a) atIndex:1];
     auto p=pipeline("observeEnvelope");[enc setComputePipelineState:p];bindGate(enc);
     if(p.maxTotalThreadsPerThreadgroup<128)throw std::runtime_error("Metal envelope threadgroup unsupported");
     [enc dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(128,1,1)];[enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
   });
 }
 void envelope(Bounds* b,const Bounds* step,const Attachment* links,U n,const U* ids,bool expand){
   MetalEnvelopeArgs a{b,step,links,ids,n,0};
   numericalCommand(a,[&](MetalEnvelopeArgs& r,id<MTLComputeCommandEncoder> enc){translate(r.bounds,enc);translate(r.step,enc);translate(r.links,enc);translate(r.ids,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,expand?"expandEnvelope":"accumulateEnvelope",1);});
 }
 void admission(const Bounds* b,const RigidBox* boxes,U boxesN,const CapsuleInput* caps,U capsulesN,RigidScene rigid,U* boxMask,U* capsuleMask,U* rigidMask){
   MetalAdmissionArgs a{b,boxes,caps,rigid.nodes,rigid.roots,boxMask,capsuleMask,rigidMask,boxesN,capsulesN,rigid.count};
   numericalCommand(a,[&](MetalAdmissionArgs& r,id<MTLComputeCommandEncoder> enc){translate(r.bounds,enc);translate(r.boxes,enc);translate(r.caps,enc);translate(r.nodes,enc);translate(r.roots,enc);translate(r.boxMask,enc);translate(r.capsuleMask,enc);translate(r.rigidMask,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"admissionMask",std::max(boxesN,std::max(capsulesN,rigid.count)));});
 }
 void floorProof(const Vec* p,const Vec* prev,U n,double radius,U* result){
   MetalFloorProofArgs a{p,prev,result,n,radius};
   numericalCommand(a,[&](MetalFloorProofArgs& r,id<MTLComputeCommandEncoder> enc){translate(r.p,enc);translate(r.prev,enc);translate(r.result,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"floorProofKernel",1);});
 }
 void skinEndpoints(const Vec* start,const Vec* end,Vec* p,Vec* prev,U n,double from,double to){
   MetalSkinEndpoints a{start,end,p,prev,n,from,to};
   numericalCommand(a,[&](MetalSkinEndpoints& r,id<MTLComputeCommandEncoder> enc){translate(r.start,enc);translate(r.end,enc);translate(r.p,enc);translate(r.prev,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"skinEndpoints",n);});
 }
 template<class Branch,class Levels> void skinTree(const Vec* p,const Vec* prev,const U* faces,const EdgeIds* edges,bool face,U n,Bounds* bounds,U* order,U* scratch,Branch* groups,ContactNode* nodes,U nodeCount,U* fault,const Levels& levels){
   struct Args {const Vec* p;const Vec* prev;const U* faces;const EdgeIds* edges;Bounds* bounds;U* order;U* scratch;Branch* groups;ContactNode* nodes;U* fault;U n,face,nodeCount;};
   struct Level {U offset,count,width;};
   @autoreleasepool{
     id<MTLCommandBuffer> cmd=[queue commandBuffer];id<MTLComputeCommandEncoder> enc=[cmd computeCommandEncoder];
     if(!cmd||!enc)throw std::runtime_error("Metal skin tree command unavailable");
     Args a{p,prev,faces,edges,bounds,order,scratch,groups,nodes,fault,n,U(face),nodeCount};
     translate(a.p,enc);translate(a.prev,enc);translate(a.faces,enc);translate(a.edges,enc);translate(a.bounds,enc);translate(a.order,enc);translate(a.scratch,enc);translate(a.groups,enc);translate(a.nodes,enc);translate(a.fault,enc);
     auto set=[&](){[enc setBytes:&a length:sizeof(a) atIndex:0];};
     set();launch(enc,"skinPrimitiveKernel",n);
     for(auto l:levels){
       Level row{l.offset,l.count,l.width};[enc setBytes:&row length:sizeof(row) atIndex:1];launch(enc,"skinAxisKernel",l.count);
       for(U width=1;width<l.width;width*=2){
         row.width=width;[enc setBytes:&row length:sizeof(row) atIndex:1];set();launch(enc,"skinMergeKernel",n);std::swap(a.order,a.scratch);
       }
       set();launch(enc,"skinProveKernel",n);
     }
     set();launch(enc,"skinLeafKernel",nodeCount);[enc endEncoding];finish(cmd);
   }
 }
 void legacy(Scene s,Vec* faces,double* hinges,bool reverse){
   command(s,[&](id<MTLComputeCommandEncoder> enc){
     MetalLegacyArguments a{faces,hinges,U(reverse)};translate(a.faces,enc);translate(a.hinges,enc);[enc setBytes:&a length:sizeof(a) atIndex:1];launch(enc,"legacyShellKernel",1);
   });
 }
 template<class Fine> void fine(Fine s){
   numericalCommand(s,[&](Fine& a,id<MTLComputeCommandEncoder> enc){
     translate(a.coarse,enc);translate(a.draw,enc);translate(a.p,enc);translate(a.bindings,enc);translate(a.first,enc);translate(a.faces,enc);translate(a.laws,enc);translate(a.q,enc);translate(a.invalid,enc);
   },[&](id<MTLComputeCommandEncoder> enc){launch(enc,"fineInit",1);launch(enc,"fineDraw",s.bindingsN);launch(enc,"fineGather",s.n);launch(enc,"fineCheck",1);launch(enc,"fineRelax",s.f);});
 }
 void deferredOrder(DeferredOrderScene s){
   numericalCommand(s,[&](DeferredOrderScene& r,id<MTLComputeCommandEncoder> enc){
     translate(r.tri,enc);translate(r.edge,enc);translate(r.triLeaves,enc);translate(r.edgeLeaves,enc);translate(r.out,enc);
   },[&](id<MTLComputeCommandEncoder> enc){launch(enc,"deferredOrderKernel",s.nf+s.ne);});
 }
 void collectOuter(OuterContactScene s){
   numericalCommand(s,[&](OuterContactScene& a,id<MTLComputeCommandEncoder> enc){
     translate(a.rigid,enc);translate(a.support,enc);translate(a.occupancyRoots,enc);translate(a.occupancyRanks,enc);translate(a.capsuleRanks,enc);translate(a.capsule,enc);translate(a.skinRanks,enc);translate(a.skin,enc);translate(a.crossRanks,enc);translate(a.touched,enc);translate(a.hits,enc);translate(a.receipt,enc);
   },[&](id<MTLComputeCommandEncoder> enc){launch(enc,"outerContactKernel",1);});
 }
 void outerWorkOwner(OuterWorkOwner a){
   numericalCommand(a,[&](OuterWorkOwner& r,id<MTLComputeCommandEncoder> enc){translate(r.control,enc);translate(r.capsule,enc);translate(r.skin,enc);translate(r.out,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"outerWorkOwnerKernel",1);});
 }
 void outerWorkFinish(OuterWorkFinish a){
   numericalCommand(a,[&](OuterWorkFinish& r,id<MTLComputeCommandEncoder> enc){translate(r.driven,enc);translate(r.potential,enc);translate(r.out,enc);},[&](id<MTLComputeCommandEncoder> enc){launch(enc,"outerWorkFinishKernel",1);});
 }
 void driven(Scene s,Attachment* links,const DrivenInput* rows,U n,SampleTable t,double from,double to,DrivenWork* result){
   command(s,[&](id<MTLComputeCommandEncoder> enc){
     MetalDrivenArguments a{links,rows,t,result,n,from,to};translate(a.links,enc);translate(a.rows,enc);translate(a.samples.rows,enc);translate(a.samples.nodes,enc);translate(a.samples.grad,enc);translate(a.result,enc);[enc setBytes:&a length:sizeof(a) atIndex:1];launch(enc,"drivenWorkKernel",1);
   });
 }
 void potential(Scene s,const Attachment* links,U n,SampleTable t,double* result){
   command(s,[&](id<MTLComputeCommandEncoder> enc){
     MetalPotentialArguments a{links,t,result,n};translate(a.links,enc);translate(a.samples.rows,enc);translate(a.samples.nodes,enc);translate(a.samples.grad,enc);translate(a.result,enc);[enc setBytes:&a length:sizeof(a) atIndex:1];launch(enc,"linkPotentialKernel",1);
   });
 }
 void legacyLayers(Scene s,Vec* faces,double* hinges,const U* fo,const U* fs,const U* ho,const U* hs,U faceLevels,U hingeLevels,U width){
   command(s,[&](id<MTLComputeCommandEncoder> enc){
     MetalLegacyLayerArguments a{faces,hinges,{fo,fs,ho,hs,faceLevels,hingeLevels}};
     translate(a.faces,enc);translate(a.hinges,enc);translate(a.plan.faceOrder,enc);translate(a.plan.faceOffsets,enc);translate(a.plan.hingeOrder,enc);translate(a.plan.hingeOffsets,enc);[enc setBytes:&a length:sizeof(a) atIndex:1];
     auto p=pipeline("legacyLayerKernel");[enc setComputePipelineState:p];bindGate(enc);
     NSUInteger lanes=p.threadExecutionWidth,group=std::min(p.maxTotalThreadsPerThreadgroup,std::max(lanes,((NSUInteger(width)+lanes-1)/lanes)*lanes));
     [enc dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(group,1,1)];[enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
   });
 }
 void history(Scene s){command(s,[&](id<MTLComputeCommandEncoder> enc){
   launch(enc,"shellHistory",s.f);launch(enc,"shellFinalHinge",s.h);
   auto p=pipeline("shellFinalGroup");[enc setComputePipelineState:p];bindGate(enc);
   NSUInteger lanes=p.threadExecutionWidth,work=std::max(s.n,std::max(s.f,s.h));
   NSUInteger group=std::min(p.maxTotalThreadsPerThreadgroup,std::max(lanes,((work+lanes-1)/lanes)*lanes));
   [enc dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(group,1,1)];[enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
 });}
};
static MetalRuntime& metalRuntime(){static MetalRuntime runtime;return runtime;}
