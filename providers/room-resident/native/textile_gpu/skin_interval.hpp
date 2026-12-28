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
// The JS comparator is (a.lo+a.hi)-b.lo-b.hi, not a subtraction
// of two rounded sums. Prove the sorted keys have exactly the same
// ordering, including ties: for every b, the original expression is
// monotone in a's key. Testing nearest distinct neighbours and equal
// keys therefore certifies every possible comparison, not just the
// comparisons encountered by this merge. Ambiguity keeps the original
// caller's topology construction; it cannot publish altered ordering.
HD static void skinProveOrder(const SkinBranch* branches,U branchCount,const Bounds* bounds,const U* order,U n,U i,U* fault){
 if(i>=n)return;
 U lo=0,hi=branchCount;
 while(lo+1<hi){U mid=(lo+hi)/2;if(branches[mid].start<=i)lo=mid;else hi=mid;}
 const auto g=branches[lo];const U b=order[i];const double centre=skinCentre(bounds,b,g.axis);
 const double low=skinAxisMin(bounds[b],g.axis),high=skinAxisMax(bounds[b],g.axis);
 if(!isFinite(centre)){skinTreeFault(fault);return;}
 if(g.end-g.start==1)return;
 const bool tied=(i>g.start&&skinCentre(bounds,order[i-1],g.axis)==centre)||(i+1<g.end&&skinCentre(bounds,order[i+1],g.axis)==centre);
 if(tied&&centre-low-high!=0){skinTreeFault(fault);return;}
 U a=g.start,z=i;
 while(a<z){U m=a+(z-a)/2;if(skinCentre(bounds,order[m],g.axis)<centre)a=m+1;else z=m;}
 if(a>g.start&&!(skinCentre(bounds,order[a-1],g.axis)-low-high<0))skinTreeFault(fault);
 a=i+1;z=g.end;
 while(a<z){U m=a+(z-a)/2;if(skinCentre(bounds,order[m],g.axis)<=centre)a=m+1;else z=m;}
 if(a<g.end&&!(skinCentre(bounds,order[a],g.axis)-low-high>0))skinTreeFault(fault);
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
 Buffer<Bounds> primitive;Buffer<U> first,second,fault;Buffer<SkinBranch> branches;Buffer<ContactNode> nodes;
 struct Level {U offset,count,width;};std::vector<Level> levels;U depth=0;
 void configure(U n){
   if(first.n==n)return;
   require(n&&n<=UINT32_MAX/2,"Invalid native skin tree size");
   primitive.allocate(n);first.allocate(n);second.allocate(n);nodes.allocate(2*n-1);if(!fault.n)fault.allocate(1);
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
 bool build(const Vec* p,const Vec* prev,const U* faces,const EdgeIds* edges,bool face,U n){
   configure(n);U* order=first.data,*scratch=second.data;U result=0;fault.upload(&result);
#ifdef __CUDACC__
   kSkinPrimitives<<<(n+127)/128,128,0,stream>>>(p,prev,faces,edges,face,primitive.data,order,n);
#else
   for(U i=0;i<n;i++){primitive.data[i]=skinPrimitive(p,prev,faces,edges,face,i);order[i]=i;}
#endif
   for(auto l:levels){
     auto* g=branches.data+l.offset;
#ifdef __CUDACC__
     kSkinAxes<<<(l.count+127)/128,128,0,stream>>>(g,l.count,order,primitive.data);
#else
     for(U i=0;i<l.count;i++)skinBranchAxis(g[i],order,primitive.data);
#endif
     for(U width=1;width<l.width;width*=2){
#ifdef __CUDACC__
       kSkinMerge<<<(n+127)/128,128,0,stream>>>(g,l.count,primitive.data,order,scratch,n,width);
#else
       for(U i=0;i<n;i++)skinMergeRank(g,l.count,primitive.data,order,scratch,n,width,i);
#endif
       std::swap(order,scratch);
     }
#ifdef __CUDACC__
     kSkinProve<<<(n+127)/128,128,0,stream>>>(g,l.count,primitive.data,order,n,fault.data);
#else
     for(U i=0;i<n;i++)skinProveOrder(g,l.count,primitive.data,order,n,i,fault.data);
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
 }
};
