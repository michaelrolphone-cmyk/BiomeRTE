// Native immutable authored skin, subdivided by the exact source BVH policy.
// Sorting each contiguous branch is stable in its preceding branch order.
// CUDA uses a deterministic device merge: each input writes its unique rank,
// never returns tentative geometry or candidate lists to the caller.
struct SkinBranch {U start,end,axis,reserved;};
HD static double skinAxisMin(Bounds a,U axis){return axis==0?a.lo.x:axis==1?a.lo.y:a.lo.z;}
HD static double skinAxisMax(Bounds a,U axis){return axis==0?a.hi.x:axis==1?a.hi.y:a.hi.z;}
HD static double skinCentre(const Bounds* b,U i,U axis){return skinAxisMin(b[i],axis)+skinAxisMax(b[i],axis);}
HD static bool skinLess(const Bounds* b,U a,U c,U axis){return skinCentre(b,a,axis)<skinCentre(b,c,axis);}
HD static void skinTreeFault(U* out){
#ifdef __CUDA_ARCH__
 atomicExch(out,1);
#else
 *out=1;
#endif
}
// The common CPU and device use the same finite rounded centre keys.
// Verify each sorted branch is nondecreasing; stable merge ranks
// preserve the preceding branch order of every equal key.
HD static void skinProveOrder(const SkinBranch* branches,U branchCount,const Bounds* bounds,const U* order,U n,U i,U* fault){
 if(i>=n)return;
 U lo=0,hi=branchCount;
 while(lo+1<hi){U mid=(lo+hi)/2;if(branches[mid].start<=i)lo=mid;else hi=mid;}
 const auto g=branches[lo];const double centre=skinCentre(bounds,order[i],g.axis);
 if(!isFinite(centre)||(i>g.start&&skinCentre(bounds,order[i-1],g.axis)>centre))skinTreeFault(fault);
}
HD static void skinBranchAxis(SkinBranch& g,const U* order,const Bounds* b){
 Bounds box=b[order[g.start]];
 for(U j=g.start+1;j<g.end;j++)box=joinBounds(box,b[order[j]]);
 Vec d=box.hi-box.lo;g.axis=d.x>=d.y&&d.x>=d.z?0:d.y>=d.z?1:2;
}
HD static void skinMergeRank(const SkinBranch* branches,U branchCount,const Bounds* bounds,const U* src,U* dst,U n,U width,U i){
 if(i>=n)return;
 // Find exact branch in the complete balanced level, including singletons.
 U lo=0,hi=branchCount;
 while(lo+1<hi){U mid=(lo+hi)/2;if(branches[mid].start<=i)lo=mid;else hi=mid;}
 const auto g=branches[lo];
 const U first=g.start+((i-g.start)/(2*width))*(2*width),
   middle=first+width<g.end?first+width:g.end,
   end=middle+width<g.end?middle+width:g.end;
 const bool left=i<middle;U a=left?middle:first,b=left?end:middle;
 // Left precedes right on ties, preserving original branch order.
 while(a<b){U m=a+(b-a)/2;bool precedes=left?skinLess(bounds,src[m],src[i],g.axis):!skinLess(bounds,src[i],src[m],g.axis);
   if(precedes)a=m+1;else b=m;}
 U rank=left?i-first+a-middle:i-middle+a-first;
 dst[first+rank]=src[i];
}
HD static Bounds skinPrimitive(const Vec* p,const Vec* prev,const U* faces,const EdgeIds* edges,bool face,U i){
 U a=face?faces[3*i]:edges[i].a,b=face?faces[3*i+1]:edges[i].b;
 Bounds box=joinBounds(sweptBox(p[a],prev[a],0),sweptBox(p[b],prev[b],0));
 if(face){U c=faces[3*i+2];box=joinBounds(box,sweptBox(p[c],prev[c],0));}
 return box;
}
HD static void skinLeaf(ContactNode& node,const U* order,const U* faces,const EdgeIds* edges,bool face){
 if(!node.leaf)return;
 U i=order[node.order];node.ids[0]=face?faces[3*i]:edges[i].a;node.ids[1]=face?faces[3*i+1]:edges[i].b;
 node.ids[2]=face?faces[3*i+2]:0;node.size=face?3:2;
}
#ifdef __CUDACC__
__global__ void kSkinEndpoints(const Vec* start,const Vec* end,Vec* p,Vec* prev,U n,double from,double to){
 U i=blockIdx.x*blockDim.x+threadIdx.x;if(i>=n)return;
 p[i]=to==1?end[i]:start[i]+(end[i]-start[i])*to;
 prev[i]=from==0?start[i]:start[i]+(end[i]-start[i])*from;
}
__global__ void kSkinPrimitives(const Vec* p,const Vec* prev,const U* faces,const EdgeIds* edges,bool face,Bounds* b,U* order,U n){
 U i=blockIdx.x*blockDim.x+threadIdx.x;if(i>=n)return;b[i]=skinPrimitive(p,prev,faces,edges,face,i);order[i]=i;
}
__global__ void kSkinAxes(SkinBranch* rows,U n,const U* order,const Bounds* bounds){
 U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<n)skinBranchAxis(rows[i],order,bounds);
}
// Upper branches span the entire authored surface. Use one CTA per
// branch for extrema; ties still select X, Y, Z in source order. Small
// branches use the per-branch thread to avoid mostly empty blocks.
__global__ void kSkinWideAxes(SkinBranch* rows,const U* order,const Bounds* bounds){
 __shared__ Bounds boxes[128];U lane=threadIdx.x;
 auto g=rows[blockIdx.x];
 Bounds local=bounds[order[g.start]];
 for(U j=g.start+1+lane;j<g.end;j+=128)local=joinBounds(local,bounds[order[j]]);
 boxes[lane]=local;__syncthreads();
 for(U d=64;d;d/=2){
   if(lane<d)boxes[lane]=joinBounds(boxes[lane],boxes[lane+d]);
   __syncthreads();
 }
 if(!lane){
   Vec e=boxes[0].hi-boxes[0].lo;
   rows[blockIdx.x].axis=e.x>=e.y&&e.x>=e.z?0:e.y>=e.z?1:2;
 }
}
__global__ void kSkinMerge(const SkinBranch* branches,U count,const Bounds* b,const U* src,U* dst,U n,U width){
 skinMergeRank(branches,count,b,src,dst,n,width,blockIdx.x*blockDim.x+threadIdx.x);
}
__global__ void kSkinProve(const SkinBranch* groups,U count,const Bounds* b,const U* order,U n,U* fault){
 skinProveOrder(groups,count,b,order,n,blockIdx.x*blockDim.x+threadIdx.x,fault);
}
__global__ void kSkinLeaves(ContactNode* nodes,U n,const U* order,const U* faces,const EdgeIds* edges,bool face){
 U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<n)skinLeaf(nodes[i],order,faces,edges,face);
}
#endif
struct SkinTreeBuild {
 Buffer<Bounds> primitive;Buffer<U> first,second,fault;
#if !defined(__CUDACC__) && !defined(BIOME_METAL)
 Buffer<Vec> centreKeys;
#endif
Buffer<SkinBranch> branches;Buffer<ContactNode> nodes;
 struct Level {U offset,count,width;};std::vector<Level> levels;U depth=0;
 void configure(U n){
   if(first.n==n)return;
   require(n&&n<=UINT32_MAX/2,"Invalid native skin tree size");
   primitive.allocate(n);first.allocate(n);second.allocate(n);nodes.allocate(2*n-1);if(!fault.n)fault.allocate(1);
#if !defined(__CUDACC__) && !defined(BIOME_METAL)
   centreKeys.allocate(n);
#endif

   std::vector<ContactNode> tree;
   auto make=[&](auto&& self,U start,U end,U level)->void{
     U at=U(tree.size());tree.push_back({});depth=std::max(depth,level);
     if(end-start==1)tree[at]={{0,0,0},0,at+1,start,level,1};
     else{U mid=(start+end)/2;self(self,start,mid,level+1);self(self,mid,end,level+1);tree[at]={{0,0,0},0,U(tree.size()),end-1,level,0};}
   };
   depth=0;make(make,0,n,0);nodes.upload(tree.data());
   levels.clear();std::vector<SkinBranch> level{{0,n,0,0}},all;
   for(;;){
     U maxWidth=0;for(auto g:level)maxWidth=std::max(maxWidth,g.end-g.start);
     if(maxWidth==1)break;
     levels.push_back({U(all.size()),U(level.size()),maxWidth});all.insert(all.end(),level.begin(),level.end());
     std::vector<SkinBranch> next;
     for(auto g:level){U middle=(g.start+g.end)/2;
       if(g.end-g.start==1)next.push_back(g);else{next.push_back({g.start,middle,0,0});next.push_back({middle,g.end,0,0});}}
     level=std::move(next);
   }
   branches.allocate(all.size());branches.upload(all.data());
 }
#if !defined(__CUDACC__) && !defined(BIOME_METAL)
 // Both eager and demand-driven traversal use the same exact stable
 // median and tie proof. Each child's key inherits its ancestor axes.
 bool partitionCPU(SkinBranch branch,unsigned char previousAxes,unsigned char& descriptor){
   U* order=first.data;
   auto key=[&](U id,U axis){auto v=centreKeys.data[id];return axis==0?v.x:axis==1?v.y:v.z;};
   const U axis=branch.axis;
   for(U j=branch.start;j<branch.end;j++)if(!isFinite(key(order[j],axis)))return false;
   descriptor=axis;U shift=2;
   for(U slot=0;slot<6;slot+=2){
     U previous=(previousAxes>>slot)&3u;
     if(previous==3||previous==axis)continue;
     descriptor|=previous<<shift;shift+=2;
   }
   while(shift<6){descriptor|=3u<<shift;shift+=2;}
   auto less=[&](U a,U b){
     for(U slot=0;slot<6;slot+=2){
       U priority=(descriptor>>slot)&3u;if(priority==3)break;
       double x=key(a,priority),y=key(b,priority);
       if(x<y)return true;if(y<x)return false;
     }
     return a<b;
   };
   if(branch.end-branch.start>1){
     U middle=(branch.start+branch.end)/2;
     std::nth_element(order+branch.start,order+middle,order+branch.end,less);
     // Exact proof of the two unique total-order halves. Membership,
     // not an arbitrary partial order, is all descendants consume.
     const U high=*std::max_element(order+branch.start,order+middle,less);
     const U low=*std::min_element(order+middle,order+branch.end,less);
     if(less(low,high))return false;
   }
   return true;
 }
 // Frozen subinterval. Only the root is opened initially. A branch's
 // median index uniquely identifies a gap in its order, so the unused
 // CPU merge scratch can hold pending priorities without new allocations.
 // A child's state is always initialized before its parent is traversable.
 void prepareBranch(U at,U begin,unsigned char previousAxes,Bounds* boxes,
                    const U* faces,const EdgeIds* edges,bool face){
   const auto& node=nodes.data[at];
   const U end=node.order+1;
   Bounds box=primitive.data[first.data[begin]];
   if(node.leaf){
     skinLeaf(nodes.data[at],first.data,faces,edges,face);
     ++publishedLeaves;
   }else{
     for(U j=begin+1;j<end;j++)box=joinBounds(box,primitive.data[first.data[j]]);
     second.data[(begin+end)/2]=U(previousAxes)+1;
   }
   boxes[at]=box;
 }
 uint64_t publishedLeaves=0,partitions=0;
 bool beginDemand(const Vec* p,const Vec* prev,const U* faces,const EdgeIds* edges,bool face,U n,Bounds* boxes){
   configure(n);publishedLeaves=partitions=0;
   for(U i=0;i<n;i++){
     primitive.data[i]=skinPrimitive(p,prev,faces,edges,face,i);first.data[i]=i;
     const Vec v{skinCentre(primitive.data,i,0),skinCentre(primitive.data,i,1),skinCentre(primitive.data,i,2)};
     if(!isFinite(v.x)||!isFinite(v.y)||!isFinite(v.z))return false;
     centreKeys.data[i]=v;
   }
   prepareBranch(0,0,63,boxes,faces,edges,face);
   return true;
 }
 void refine(U at,Bounds* boxes,const U* faces,const EdgeIds* edges,bool face){
   const auto& node=nodes.data[at];
   // A full binary subtree with k leaves has exactly 2*k - 1 nodes.
   const U end=node.order+1,begin=end-(node.next-at+1)/2,mid=(begin+end)/2;
   auto& pending=second.data[mid];
   if(!pending)return;
   const Vec d=boxes[at].hi-boxes[at].lo;
   const U axis=d.x>=d.y&&d.x>=d.z?0:d.y>=d.z?1:2;
   unsigned char descriptor;
   require(partitionCPU({begin,end,axis,0},pending-1,descriptor),"Invalid deferred skin order");
   prepareBranch(at+1,begin,descriptor,boxes,faces,edges,face);
   prepareBranch(nodes.data[at+1].next,mid,descriptor,boxes,faces,edges,face);
   ++partitions;pending=0;
 }
#endif
 bool build(const Vec* p,const Vec* prev,const U* faces,const EdgeIds* edges,bool face,U n){
   configure(n);U* order=first.data,*scratch=second.data;U result=0;
#ifdef __CUDACC__
   check(cudaMemsetAsync(fault.data,0,sizeof(U),stream));
#else
   fault.upload(&result);
#endif
#ifdef BIOME_METAL
   metalRuntime().skinTree(p,prev,faces,edges,face,n,primitive.data,order,scratch,branches.data,nodes.data,U(nodes.n),fault.data,levels);
   fault.download(&result);return !result;
#else
#ifdef __CUDACC__
   kSkinPrimitives<<<(n+127)/128,128,0,stream>>>(p,prev,faces,edges,face,primitive.data,order,n);
#else
   for(U i=0;i<n;i++){
     primitive.data[i]=skinPrimitive(p,prev,faces,edges,face,i);order[i]=i;
     centreKeys.data[i]={skinCentre(primitive.data,i,0),skinCentre(primitive.data,i,1),skinCentre(primitive.data,i,2)};
   }
   // Each branch's complete stable sort matters only through its median
   // membership and its tie ordering in descendants. Encode a total key:
   // newest axis first, remaining distinct ancestor axes, then authored id.
   // Three 2-bit fields with 3 as the missing-axis sentinel.
   std::vector<unsigned char> priorities(1,63),nextPriority;
#endif
   for(auto l:levels){
     auto* g=branches.data+l.offset;
#ifdef __CUDACC__
     if(l.width>=32)kSkinWideAxes<<<l.count,128,0,stream>>>(g,order,primitive.data);
     else kSkinAxes<<<(l.count+127)/128,128,0,stream>>>(g,l.count,order,primitive.data);
#else
     if(priorities.size()!=l.count)return false;
     nextPriority.clear();nextPriority.reserve(2*l.count);
     for(U i=0;i<l.count;i++){
       auto& branch=g[i];skinBranchAxis(branch,order,primitive.data);
       unsigned char descriptor;
       if(!partitionCPU(branch,priorities[i],descriptor))return false;
       if(branch.end-branch.start>1){
         nextPriority.push_back(descriptor);
       }
       nextPriority.push_back(descriptor);
     }
     priorities.swap(nextPriority);
#endif
#ifdef __CUDACC__
     for(U width=1;width<l.width;width*=2){
       kSkinMerge<<<(n+127)/128,128,0,stream>>>(g,l.count,primitive.data,order,scratch,n,width);
       std::swap(order,scratch);
     }
     kSkinProve<<<(n+127)/128,128,0,stream>>>(g,l.count,primitive.data,order,n,fault.data);
#endif
   }
   fault.download(&result);if(result)return false;
#ifdef __CUDACC__
   kSkinLeaves<<<(nodes.n+127)/128,128,0,stream>>>(nodes.data,U(nodes.n),order,faces,edges,face);
#else
   for(U i=0;i<nodes.n;i++)skinLeaf(nodes.data[i],order,faces,edges,face);
#endif
   // Leaf size belongs to the authored primitive, not the transient order.
   return true;
#endif
 }
};
