// Exact cross-owner sewn-chart contact. Each article retains its own
// membrane law, inverse mass, thickness, friction and ordered hierarchy.
// Only a real boundary seam excludes a pair; interior stitches collide.
struct BoundaryJoin {U first[2],second[2],firstN,secondN;};
struct CrossContact {
 ContactScene a,b;
 const BoundaryJoin* joins; U joinCount;
 U* rankA,*rankB,*clock,*touched;
 bool positive,sameRoot,sameChart;
 bool measure=false;
};
HD static bool includes(const U* feature,U count,U node){for(U i=0;i<count;i++)if(feature[i]==node)return true;return false;}
HD static bool joined(CrossContact c,const U* ids,U split){
 for(U i=0;i<c.joinCount;i++){
   const auto& row=c.joins[i];bool match=true;
   for(U j=0;j<row.firstN;j++)if(!includes(ids,split,row.first[j]))match=false;
   for(U j=0;j<row.secondN;j++)if(!includes(ids+split,4-split,row.second[j]))match=false;
   if(match)return true;
 }
 return false;
}
HD static double crossReference(CrossContact c,const U* ids,U split){
 if(!c.sameRoot||!c.a.reference||!c.b.reference)return INFINITY;
 Vec points[4],q{};double weights[4];
 for(U i=0;i<4;i++){const auto& o=i<split?c.a:c.b;points[i]=o.reference[ids[i]];}
 Vec normal=split==1?closestFace(points,weights):closestEdges(points,weights);
 for(U i=0;i<4;i++)q+=points[i]*weights[i];return maxd(0,q.dot(unit(normal)));
}
HD static double crossUV(const double* material,const double* weights){
 if(!material)return INFINITY;double x=0,y=0;
 for(U i=0;i<4;i++){x+=weights[i]*material[2*i];y+=weights[i]*material[2*i+1];}
 return x*x+y*y;
}
HD static U crossProjection(CrossContact c,const U* ids,U split){
 if(c.measure&&c.a.report->reserved)return 0;
 if(joined(c,ids,split))return 0;
 Vec p[4],old[4],travel[4],normal{};double inv[4],w[4],toi=0,skin=c.a.radius+c.b.radius;
 for(U i=0;i<4;i++){
   const ContactScene& owner=i<split?c.a:c.b;U n=ids[i];p[i]=owner.p[n];old[i]=owner.prev[n];travel[i]=p[i]-old[i];inv[i]=owner.inv[n];
 }
 double material[8];const double* chart=nullptr;
 if(c.sameRoot&&c.sameChart&&!c.a.faceCharts&&!c.b.faceCharts&&c.a.uv&&c.b.uv){
   for(U i=0;i<4;i++){const auto& o=i<split?c.a:c.b;material[2*i]=o.uv[2*ids[i]];material[2*i+1]=o.uv[2*ids[i]+1];}
   chart=material;
 }
 if(!swept(old,travel,split,0,0,skin,normal,w,toi,int(c.positive),chart))return 0;
 if(c.measure&&toi<0)c.a.report->uncertain++;
 Vec d{},q{};double effective=0;
 for(U i=0;i<4;i++){effective+=w[i]*w[i]*inv[i];d+=p[i]*w[i];q+=travel[i]*w[i];}
 double target=skin,clearance=crossReference(c,ids,split);
 if(clearance<target||crossUV(chart,w)<=target*target)target=mind(target,maxd(0,normal.dot(d)-normal.dot(q)));
 double depth=target-normal.dot(d);if(depth<=0||!effective)return 0;
 q+=normal*(-normal.dot(q));double slide=sqrt(q.sq()),ms=sqrt(c.a.muS*c.b.muS),mk=sqrt(c.a.muK*c.b.muK);
 d=normal*depth+q*(slide<=ms*depth?-1:-mk*depth/slide);
 U mask=0;
 for(U i=0;i<4;i++)if(inv[i]&&w[i]){
   ContactScene& owner=i<split?c.a:c.b;
   owner.p[ids[i]]+=d*(inv[i]*w[i]/effective);
   if(toi>=0)mask|=1u<<i;
 }
 if(c.measure&&toi>=0){
   if(split==1)c.a.report->vertexFace++;else c.a.report->edgeEdge++;
   c.a.report->maxCorrectionM=maxd(c.a.report->maxCorrectionM,depth);
   c.a.report->normalImpulseNs+=depth/(effective*c.a.dt);
 }
 return mask;
}
HD static void publishCross(CrossContact c,const U* ids,U split,U mask){
 if(!mask)return;
 for(U i=0;i<4;i++)if(mask&(1u<<i)){U& rank=(i<split?c.rankA:c.rankB)[ids[i]];if(rank==UINT32_MAX)rank=(*c.clock)++;}
 *c.touched=1;
}
HD static void crossContact(CrossContact c,const U* ids,U split){publishCross(c,ids,split,crossProjection(c,ids,split));}
HD static void crossScan(CrossContact c,const ContactNode* nodes,const Bounds* bounds,U count,Bounds box,U a,U b,bool edge){
 for(U i=0;i<count;){
   auto n=nodes[i];
   if(overlap(box,bounds[i])){
     if(!n.leaf){i++;continue;}
     U ids[4];if(edge){ids[0]=a;ids[1]=b;ids[2]=n.ids[0];ids[3]=n.ids[1];}
     else{ids[0]=a;ids[1]=n.ids[0];ids[2]=n.ids[1];ids[3]=n.ids[2];}
     crossContact(c,ids,edge?2:1);
   }
   i=n.next;
 }
}
HD static void orderedCross(CrossContact c,bool edges){
 auto a=c.a,b=c.b;
 for(U i=0;i<a.n;i++)crossScan(c,b.triTree,b.triangles,b.triNodes,a.points[i],i,0,false);
 if(edges)for(U i=0;i<a.edges;i++){EdgeIds e=a.edge[i];crossScan(c,b.edgeTree,b.edgeBounds,b.edgeNodes,joinBounds(a.points[e.a],a.points[e.b]),e.a,e.b,true);}
}

HD static void crossClockAdvance(CrossContact c){
 if(c.a.report->reserved)return;
 auto pass=*c.a.report;
 c.b.report->vertexFace+=pass.vertexFace;c.b.report->edgeEdge+=pass.edgeEdge;
 c.b.report->uncertain+=pass.uncertain;c.b.report->normalImpulseNs+=pass.normalImpulseNs;
 c.b.report->maxCorrectionM=maxd(c.b.report->maxCorrectionM,pass.maxCorrectionM);
 c.b.report->reserved++;
 *c.a.report={};
 c.a.report->reserved=pass.maxCorrectionM<1e-8&&!pass.uncertain;
}

// The exact frozen cross-owner candidate traversal can also be layered.
// Contact ranks are observational, never an input to the projection;
// publish them in original pair and node order after independent updates.
struct CrossPair {U ids[4],split,level,mask;};
struct CrossPlan {U count,levels,overflow,reserved;};
struct CrossWorkspace {
 U queries,capacity;U* counts;U* offsets;CrossPair* pairs;
 U* last;U* levelOffsets;U* levelOrder;U* levelCursor;CrossPlan* plan;
};
HD static U crossQuery(CrossContact c,U query,CrossPair* out){
 auto a=c.a,b=c.b;bool edge=query>=a.n;U x=query,y=0,count=0;
 const ContactNode* tree=b.triTree;const Bounds* bounds=b.triangles;U size=b.triNodes;Bounds box{};
 if(edge){auto e=a.edge[query-a.n];x=e.a;y=e.b;box=joinBounds(a.points[x],a.points[y]);tree=b.edgeTree;bounds=b.edgeBounds;size=b.edgeNodes;}
 else box=a.points[x];
 for(U i=0;i<size;){
   auto n=tree[i];if(overlap(box,bounds[i])){
     if(!n.leaf){i++;continue;}
     if(out)out[count]=edge?CrossPair{{x,y,n.ids[0],n.ids[1]},2,0,0}:CrossPair{{x,n.ids[0],n.ids[1],n.ids[2]},1,0,0};
     count++;
   }i=n.next;
 }
 return count;
}
HD static void crossPrefix(CrossWorkspace w){
 uint64_t count=0;w.offsets[0]=0;*w.plan={};
 for(U i=0;i<w.queries;i++){count+=w.counts[i];if(count>w.capacity){w.plan->overflow=1;return;}w.offsets[i+1]=U(count);}
 w.plan->count=U(count);
}
HD static void crossLayers(CrossContact c,CrossWorkspace w){
 if(w.plan->overflow)return;
 U count=w.plan->count,levels=0;
 for(U i=0;i<c.a.n+c.b.n;i++)w.last[i]=0;
 for(U i=0;i<=count+1;i++)w.levelOffsets[i]=0;
 for(U i=0;i<count;i++){
   auto q=w.pairs[i];U level=1;
   for(U j=0;j<4;j++){bool a=j<q.split;U id=q.ids[j];if((a?c.a.inv:c.b.inv)[id]){U k=id+(a?0:c.a.n);level=level>w.last[k]?level:w.last[k]+1;}}
   for(U j=0;j<4;j++){bool a=j<q.split;U id=q.ids[j];if((a?c.a.inv:c.b.inv)[id])w.last[id+(a?0:c.a.n)]=level;}
   w.pairs[i].level=level;levels=levels>level?levels:level;w.levelOffsets[level+1]++;
 }
 for(U i=1;i<=levels+1;i++)w.levelOffsets[i]+=w.levelOffsets[i-1];
 for(U i=0;i<=levels;i++)w.levelCursor[i]=w.levelOffsets[i];
 for(U i=0;i<count;i++){U l=w.pairs[i].level;w.levelOrder[w.levelCursor[l]++]=i;}
 w.plan->levels=levels;
}
HD static void applyCross(CrossContact c,CrossWorkspace w,U i){
 auto q=w.pairs[i];w.pairs[i].mask=crossProjection(c,q.ids,q.split);
}
HD static void orderedCrossRanks(CrossContact c,CrossWorkspace w){
 for(U i=0;i<w.plan->count;i++){auto q=w.pairs[i];publishCross(c,q.ids,q.split,q.mask);}
}
#ifdef __CUDACC__
__global__ void kCrossCount(CrossContact c,CrossWorkspace w){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<w.queries)w.counts[i]=crossQuery(c,i,nullptr);}
__global__ void kCrossPrefix(CrossWorkspace w){crossPrefix(w);}
__global__ void kCrossEmit(CrossContact c,CrossWorkspace w){U i=blockIdx.x*blockDim.x+threadIdx.x;if(w.plan->count&&i<w.queries)crossQuery(c,i,w.pairs+w.offsets[i]);}
__global__ void kCrossLayers(CrossContact c,CrossWorkspace w){if(w.plan->count)crossLayers(c,w);}
__global__ void kCrossApply(CrossContact c,CrossWorkspace w,bool edges){
 U lane=threadIdx.x;if(w.plan->overflow){if(!lane)orderedCross(c,edges);return;}
 for(U l=1;l<=w.plan->levels;l++){for(U i=w.levelOffsets[l]+lane;i<w.levelOffsets[l+1];i+=blockDim.x)applyCross(c,w,w.levelOrder[i]);__syncthreads();}
 if(!lane)orderedCrossRanks(c,w);
}
#endif
