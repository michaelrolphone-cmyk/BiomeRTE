// Exact cross-owner sewn-chart contact. Each article retains its own
// membrane law, inverse mass, thickness, friction and ordered hierarchy.
// Only a real boundary seam excludes a pair; interior stitches collide.
struct BoundaryJoin {U first[2],second[2],firstN,secondN;};
struct CrossContact {
 ContactScene a,b;
 const BoundaryJoin* joins; U joinCount;
 U* rankA,*rankB,*clock,*touched;
 bool positive,sameRoot,sameChart;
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
HD static void crossContact(CrossContact c,const U* ids,U split){
 if(joined(c,ids,split))return;
 Vec p[4],old[4],travel[4],normal{};double inv[4],w[4],toi=0,skin=c.a.radius+c.b.radius;
 for(U i=0;i<4;i++){
   const ContactScene& owner=i<split?c.a:c.b;U n=ids[i];p[i]=owner.p[n];old[i]=owner.prev[n];travel[i]=p[i]-old[i];inv[i]=owner.inv[n];
 }
 double material[8];const double* chart=nullptr;
 if(c.sameRoot&&c.sameChart&&!c.a.faceCharts&&!c.b.faceCharts&&c.a.uv&&c.b.uv){
   for(U i=0;i<4;i++){const auto& o=i<split?c.a:c.b;material[2*i]=o.uv[2*ids[i]];material[2*i+1]=o.uv[2*ids[i]+1];}
   chart=material;
 }
 if(!swept(old,travel,split,0,0,skin,normal,w,toi,int(c.positive),chart))return;
 Vec d{},q{};double effective=0;
 for(U i=0;i<4;i++){effective+=w[i]*w[i]*inv[i];d+=p[i]*w[i];q+=travel[i]*w[i];}
 double target=skin,clearance=crossReference(c,ids,split);
 if(clearance<target||crossUV(chart,w)<=target*target)target=mind(target,maxd(0,normal.dot(d)-normal.dot(q)));
 double depth=target-normal.dot(d);if(depth<=0||!effective)return;
 q+=normal*(-normal.dot(q));double slide=sqrt(q.sq()),ms=sqrt(c.a.muS*c.b.muS),mk=sqrt(c.a.muK*c.b.muK);
 d=normal*depth+q*(slide<=ms*depth?-1:-mk*depth/slide);
 for(U i=0;i<4;i++)if(inv[i]&&w[i]){
   ContactScene& owner=i<split?c.a:c.b;
   owner.p[ids[i]]+=d*(inv[i]*w[i]/effective);
   if(toi>=0){U& rank=(i<split?c.rankA:c.rankB)[ids[i]];if(rank==UINT32_MAX)rank=(*c.clock)++;}
 }
 if(toi>=0)*c.touched=1;
}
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
