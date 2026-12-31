// Binary64 narrow-phase and ordered swept BVH traversal for sewn shells.
// Uses the exact existing textile_contact.js equations. Initial scope is
// one variational sewn chart (faceCharts): no other material family is
// silently routed here, and this is not yet a production solver.
struct EdgeIds {U a,b;};
struct ContactNode {U ids[3],size,next,order,depth,leaf;};
struct Bounds {Vec lo,hi;};
struct ContactStats {U vertexFace,edgeEdge,uncertain,reserved;double normalImpulseNs,maxCorrectionM,workBoundJ,signedWorkJ;};
struct ContactScene {
 Vec* p;const Vec*prev;const double*inv;U n,edges,triNodes,edgeNodes;
 const EdgeIds* edge;const U* edgeOrder;const ContactNode* triTree;const ContactNode* edgeTree;
 Bounds* points;Bounds* triangles;Bounds* edgeBounds;double radius,muS,muK,dt;
 ContactStats* report;
 const Vec* reference=nullptr;const double* uv=nullptr;const U* neighborOffsets=nullptr;const U* neighbors=nullptr;
 bool faceCharts=true,initialForm=false;
};
HD static double clamp01(double x){return maxd(0,mind(1,x));}
HD static Vec unit(Vec a){double len=sqrt(a.sq());return len?a*(1/len):a;}
HD static Bounds joinBounds(Bounds a,Bounds b){
 return {{mind(a.lo.x,b.lo.x),mind(a.lo.y,b.lo.y),mind(a.lo.z,b.lo.z)},{maxd(a.hi.x,b.hi.x),maxd(a.hi.y,b.hi.y),maxd(a.hi.z,b.hi.z)}};
}
HD static bool overlap(Bounds a,Bounds b){return a.lo.x<=b.hi.x&&b.lo.x<=a.hi.x&&a.lo.y<=b.hi.y&&b.lo.y<=a.hi.y&&a.lo.z<=b.hi.z&&b.lo.z<=a.hi.z;}
HD static void pointBounds(ContactScene c,U i){
 Vec a=c.prev[i],b=c.p[i];double r=c.radius;
 c.points[i]={{mind(a.x,b.x)-r,mind(a.y,b.y)-r,mind(a.z,b.z)-r},{maxd(a.x,b.x)+r,maxd(a.y,b.y)+r,maxd(a.z,b.z)+r}};
}
HD static void treeBounds(ContactScene c,const ContactNode* nodes,Bounds* out,U i,U depth){
 ContactNode n=nodes[i];if(n.depth!=depth)return;
 if(n.leaf){Bounds b=c.points[n.ids[0]];for(U j=1;j<n.size;j++)b=joinBounds(b,c.points[n.ids[j]]);out[i]=b;}
 else out[i]=joinBounds(out[i+1],out[nodes[i+1].next]);
}
HD static Vec closestTriangle(Vec p,Vec a,Vec b,Vec c){
 Vec ab=b-a,ac=c-a,ap=p-a;double d1=ab.dot(ap),d2=ac.dot(ap);if(d1<=0&&d2<=0)return a;
 Vec bp=p-b;double d3=ab.dot(bp),d4=ac.dot(bp);if(d3>=0&&d4<=d3)return b;
 double vc=d1*d4-d3*d2;if(vc<=0&&d1>=0&&d3<=0){double v=d1/(d1-d3);return a+ab*v;}
 Vec cp=p-c;double d5=ab.dot(cp),d6=ac.dot(cp);if(d6>=0&&d5<=d6)return c;
 double vb=d5*d2-d1*d6;if(vb<=0&&d2>=0&&d6<=0){double w=d2/(d2-d6);return a+ac*w;}
 double va=d3*d6-d5*d4;if(va<=0&&(d4-d3)>=0&&(d5-d6)>=0){double w=(d4-d3)/((d4-d3)+(d5-d6));return b+(c-b)*w;}
 double denom=1/(va+vb+vc),v=vb*denom,w=vc*denom;
 return a+ab*v+ac*w;
}
HD static Vec closestFace(const Vec* x,double* w){
 Vec a=x[1],b=x[2],c=x[3],q=closestTriangle(x[0],a,b,c),v0=c-a,v1=b-a,v2=q-a;
 double d00=v0.dot(v0),d01=v0.dot(v1),d02=v0.dot(v2),d11=v1.dot(v1),d12=v1.dot(v2),den=d00*d11-d01*d01;
 if(den!=0){double iv=1/den,u=(d11*d02-d01*d12)*iv,v=(d00*d12-d01*d02)*iv,wa=1-u-v;
   if(isFinite(wa+v+u)){w[0]=1;w[1]=-wa;w[2]=-v;w[3]=-u;return x[0]-q;}}
 // Preserve the native degenerate moving triangle edge fallback.
 Vec n{};double best=INFINITY;
 for(U i=1;i<=3;i++){U j=i%3+1;Vec u=x[j]-x[i],d=x[0]-x[i];double D=u.sq(),s=clamp01(d.dot(u)/(D?D:1));d+=u*(-s);
   if(d.sq()<best){best=d.sq();n=d;w[0]=1;w[1]=w[2]=w[3]=0;w[i]=s-1;w[j]=-s;}}
 return n;
}
HD static Vec closestEdges(const Vec* x,double* w){
 Vec u=x[1]-x[0],v=x[3]-x[2],d=x[0]-x[2];double a=u.dot(u),b=u.dot(v),c=v.dot(v),du=u.dot(d),dv=v.dot(d),det=a*c-b*b;
 double s=0,t=0;
 if(c<1e-24)s=a>1e-24?clamp01(-du/a):0;
 else{if(det>1e-14*a*c)s=clamp01((b*dv-c*du)/det);t=(b*s+dv)/c;if(t<0){t=0;s=a>1e-24?clamp01(-du/a):0;}else if(t>1){t=1;s=a>1e-24?clamp01((b-du)/a):0;}}
 w[0]=1-s;w[1]=s;w[2]=t-1;w[3]=-t;return d+u*s+v*(-t);
}
HD static double closingRate(Vec n,const Vec* travel,U split){
 double a=n.dot(travel[0]),b=n.dot(travel[1]),c=n.dot(travel[2]),d=n.dot(travel[3]);
 return split==1?maxd(maxd(b,c),d)-a:maxd(c,d)-mind(a,b);
}
#ifdef ROOM_PORTABLE_SKIN_LOD
// A separating witness stores only the immutable first CCD sample. It
// replaces a closest-point evaluation, never the decision to reject a pair.
// The other variant stores the original weights for a time-zero contact.
struct SkinWitness {
 Vec normal;
 union {double weights[4];double clearance;};
 enum Kind : unsigned char {Unknown,Contact,Separated} kind;
 void remember(Vec n,double distance){
   normal=n;clearance=distance;kind=Separated;
 }
 bool advance(const Vec* travel,U split,double& t)const{
   double rate=closingRate(normal,travel,split);
   if(rate<=0||clearance>rate)return false;
   t=clearance/rate;
   return true;
 }
};
#endif
HD static bool swept(const Vec* old,const Vec* travel,U split,U first,U second,double skin,Vec& n,double*w,double&toi,int orientation=-1,const double* material=nullptr
#ifdef ROOM_PORTABLE_SKIN_LOD
 ,SkinWitness* witness=nullptr
#endif
){
 constexpr double tol=1e-8;double t=0;U iter=0;
#ifdef ROOM_PORTABLE_SKIN_LOD
 if(witness&&witness->kind==SkinWitness::Separated){
   if(!witness->advance(travel,split,t))return false;
   iter=1;
 }
#endif
 for(;;iter++){
   Vec now[4];for(U i=0;i<4;i++)now[i]=old[i]+travel[i]*t;
   n=split==1?closestFace(now,w):closestEdges(now,w);double gap=sqrt(n.sq());
   if(gap>1e-12)n=n*(1/gap);
   else{
     if(material){double x=0,y=0;for(U i=0;i<4;i++){x+=w[i]*material[2*i];y+=w[i]*material[2*i+1];}if(x*x+y*y<=tol*tol)return false;}
     n=split==1?unit((now[3]-now[2]).cross(now[1]-now[2])):unit((now[1]-now[0]).cross(now[3]-now[2]));
     if(!n.sq())return false;
     double sign=n.y?n.y:(n.x?n.x:n.z);
     if((orientation<0?first>second:orientation!=0)!=(sign>0))n=n*(-1);
   }
   if(gap<=skin+tol){toi=t;return true;}
#ifdef ROOM_PORTABLE_SKIN_LOD
   if(witness&&!iter&&isFinite(gap))witness->remember(n,gap-skin);
#endif
   double rate=closingRate(n,travel,split);
   if(rate<=0||gap-skin>(1-t)*rate)return false;
   if(iter>=47){toi=-1;return true;}
   t+=(gap-skin)/rate;
 }
}
HD static bool neighboring(ContactScene c,const U* ids,U split){
 if(!c.neighborOffsets)return false;
 for(U i=0;i<split;i++)for(U k=c.neighborOffsets[ids[i]];k<c.neighborOffsets[ids[i]+1];k++)
   for(U j=split;j<4;j++)if(c.neighbors[k]==ids[j])return true;
 return false;
}
HD static double materialDistance(ContactScene c,const U* ids,const double* w){
 if(!c.uv)return INFINITY;
 double x=0,y=0;for(U i=0;i<4;i++){x+=w[i]*c.uv[2*ids[i]];y+=w[i]*c.uv[2*ids[i]+1];}
 return x*x+y*y;
}
HD static double referenceClearance(ContactScene c,const U* ids,U split){
 if(!c.reference)return INFINITY;
 Vec ref[4],q{};double w[4];
 for(U i=0;i<4;i++)ref[i]=c.reference[ids[i]];
 Vec n=split==1?closestFace(ref,w):closestEdges(ref,w);
 for(U i=0;i<4;i++)q+=ref[i]*w[i];
 return maxd(0,q.dot(unit(n)));
}
HD static U narrowContact(ContactScene c,const U* ids,U split
#ifdef ROOM_PORTABLE_SKIN_LOD
 ,SkinWitness* witness=nullptr
#endif
){
 Vec points[4],previous[4],travel[4],n{};double inverses[4],w[4],toi=0;
 for(U i=0;i<4;i++){points[i]=c.p[ids[i]];previous[i]=c.prev[ids[i]];travel[i]=points[i]-previous[i];inverses[i]=c.inv[ids[i]];}
 double material[8];const double* chart=nullptr;
 if(!c.faceCharts&&c.uv){for(U i=0;i<4;i++){material[2*i]=c.uv[2*ids[i]];material[2*i+1]=c.uv[2*ids[i]+1];}chart=material;}
 if(!swept(previous,travel,split,ids[0],ids[split],2*c.radius,n,w,toi,-1,chart
#ifdef ROOM_PORTABLE_SKIN_LOD
    ,witness
#endif
 ))return 0;
 if(!c.faceCharts&&!c.reference&&materialDistance(c,ids,w)<=4*c.radius*c.radius&&(c.initialForm||neighboring(c,ids,split)))return 0;
 if(toi<0)c.report->uncertain++;
 Vec d{},q{};double effective=0;
 for(U i=0;i<4;i++){effective+=w[i]*w[i]*inverses[i];d+=points[i]*w[i];q+=travel[i]*w[i];}
 // Nonflat bedding and cut charts retain their actual authored
 // rest clearance and local topological adjacency. Never convert the
 // reference geometry into an artificial full-thickness barrier.
 double target=2*c.radius,clearance=referenceClearance(c,ids,split);bool preloaded=clearance<target;
 if(preloaded&&clearance>1e-8&&neighboring(c,ids,split)){target=clearance;preloaded=false;}
 if(preloaded)target=mind(target,maxd(0,n.dot(d)-n.dot(q)));
 double depth=target-n.dot(d);if(depth<=0||!effective)return 0;
 q+=n*(-n.dot(q));double slide=sqrt(q.sq()),ms=sqrt(c.muS*c.muS),mk=sqrt(c.muK*c.muK);
 d=n*depth+q*(slide<=ms*depth?-1:-mk*depth/slide);
 U changed=0;for(U i=0;i<4;i++)if(inverses[i]&&w[i]){c.p[ids[i]]+=d*(inverses[i]*w[i]/effective);changed|=1u<<i;}
 if(toi<0)return changed;
 if(split==1)c.report->vertexFace++;else c.report->edgeEdge++;
 c.report->maxCorrectionM=maxd(c.report->maxCorrectionM,depth);c.report->normalImpulseNs+=depth/(effective*c.dt);
 return changed;
}
// Native Gauss-Seidel ordering: candidate geometry is frozen for this
// sweep, and each subsequent narrow phase sees actual preceding changes.
// This serial device traversal is the reference for conflict-layer GPU
// scheduling; it does not copy candidates back to the CPU.
HD static void scanTree(ContactScene c,const ContactNode* tree,const Bounds* boxes,U count,Bounds q,U a,U b,bool edge,U minOrder){
 for(U i=0;i<count;){
   ContactNode n=tree[i];
   if((!edge||n.order>minOrder)&&overlap(q,boxes[i])){
     if(!n.leaf){i++;continue;}
     U x=n.ids[0],y=n.ids[1],z=n.ids[2];
     if(a!=x&&a!=y&&(!edge?a!=z:b!=x&&b!=y)){
       U ids[4];if(edge){ids[0]=a;ids[1]=b;ids[2]=x;ids[3]=y;narrowContact(c,ids,2);}
       else{ids[0]=a;ids[1]=x;ids[2]=y;ids[3]=z;narrowContact(c,ids,1);}
     }
   }
   i=n.next;
 }
}
HD static void orderedSelf(ContactScene c){
 for(U i=0;i<c.n;i++)scanTree(c,c.triTree,c.triangles,c.triNodes,c.points[i],i,0,false,0);
 for(U i=0;i<c.edges;i++){EdgeIds e=c.edge[i];scanTree(c,c.edgeTree,c.edgeBounds,c.edgeNodes,joinBounds(c.points[e.a],c.points[e.b]),e.a,e.b,true,c.edgeOrder[i]);}
}

// Candidate storage is a device workspace, not a contact limit. If actual
// complete ordered candidates exceed the admitted memory, run the exact
// ordered device traversal instead; never truncate contacts.
struct ContactPair {U ids[4],split,level;};
struct ContactPlan {U count,levels,overflow,potential;};
struct ContactWorkspace {
 U queries,capacity;U* counts;U* offsets;ContactPair* pairs;ContactStats* rows;
 U *last,*levelOffsets,*levelOrder,*levelCursor;ContactPlan* plan;
};
// A sweep can be elided only if every conservative candidate fails
// the full continuous test on the unchanged geometry. By induction the
// first mutating contact would have this same input. A single possible
// hit (including uncertainty) therefore schedules ALL pairs, since a
// neighbor may become active after that hit.
HD static bool possibleImpact(ContactScene c,const ContactPair& pair){
 Vec previous[4],travel[4],normal{};double w[4],toi=0;
 for(U i=0;i<4;i++){
   U id=pair.ids[i];previous[i]=c.prev[id];travel[i]=c.p[id]-previous[i];
 }
 return swept(previous,travel,pair.split,pair.ids[0],pair.ids[pair.split],
              2*c.radius,normal,w,toi);
}
HD static U queryPairs(ContactScene c,U query,ContactPair* out,bool* potential=nullptr){
 bool edge=query>=c.n;U a=query,b=0,minOrder=0,count=0;
 const ContactNode* tree=c.triTree;const Bounds* boxes=c.triangles;U size=c.triNodes;Bounds q{};
 if(edge){U k=query-c.n;EdgeIds e=c.edge[k];a=e.a;b=e.b;minOrder=c.edgeOrder[k];q=joinBounds(c.points[a],c.points[b]);tree=c.edgeTree;boxes=c.edgeBounds;size=c.edgeNodes;}
 else q=c.points[a];
 for(U i=0;i<size;){
   ContactNode n=tree[i];
   if((!edge||n.order>minOrder)&&overlap(q,boxes[i])){
     if(!n.leaf){i++;continue;}
     U x=n.ids[0],y=n.ids[1],z=n.ids[2];
     if(a!=x&&a!=y&&(!edge?a!=z:b!=x&&b!=y)){
       const ContactPair pair=edge?ContactPair{{a,b,x,y},2,0}:ContactPair{{a,x,y,z},1,0};
       if(out)out[count]=pair;
       if(potential&&!*potential)*potential=possibleImpact(c,pair);
       count++;
     }
   }
   i=n.next;
 }
 return count;
}
HD static void prefix(ContactWorkspace w){
 uint64_t sum=0;w.offsets[0]=0;w.plan->overflow=0;w.plan->levels=0;
 for(U i=0;i<w.queries;i++){
   sum+=w.counts[i];
   if(sum>w.capacity){w.plan->overflow=1;w.plan->count=0;return;}
   w.offsets[i+1]=U(sum);
 }
 w.plan->count=U(sum);
}
HD static void dependencyLayers(ContactScene c,ContactWorkspace w){
 if(w.plan->overflow)return;
 U count=w.plan->count,levels=0;
 for(U i=0;i<c.n;i++)w.last[i]=0;
 for(U i=0;i<=count+1;i++)w.levelOffsets[i]=0;
 for(U i=0;i<count;i++){
   ContactPair&q=w.pairs[i];U level=1;
   // Dependency on any earlier mutating vertex. Preserving the partial
   // order makes disjoint contact projections safely parallel. Read-only
   // kinematic vertices need no false conflict; pinned cloth is unchanged.
   for(U j=0;j<4;j++)if(c.inv[q.ids[j]])level=level>w.last[q.ids[j]]?level:w.last[q.ids[j]]+1;
   for(U j=0;j<4;j++)if(c.inv[q.ids[j]])w.last[q.ids[j]]=level;
   q.level=level;levels=levels>level?levels:level;w.levelOffsets[level+1]++;
 }
 for(U i=1;i<=levels+1;i++)w.levelOffsets[i]+=w.levelOffsets[i-1];
 for(U i=0;i<=levels;i++)w.levelCursor[i]=w.levelOffsets[i];
 for(U i=0;i<count;i++){U l=w.pairs[i].level;w.levelOrder[w.levelCursor[l]++]=i;}
 w.plan->levels=levels;
}
HD static void applyOneContact(ContactScene c,ContactWorkspace w,U i){
 ContactStats row{};c.report=&row;ContactPair q=w.pairs[i];narrowContact(c,q.ids,q.split);w.rows[i]=row;
}
HD static void reduceOrdered(ContactScene c,ContactWorkspace w){
 for(U i=0;i<w.plan->count;i++){
   ContactStats r=w.rows[i],&d=*c.report;
   d.vertexFace+=r.vertexFace;d.edgeEdge+=r.edgeEdge;d.uncertain+=r.uncertain;
   d.normalImpulseNs+=r.normalImpulseNs;d.maxCorrectionM=maxd(d.maxCorrectionM,r.maxCorrectionM);d.workBoundJ+=r.workBoundJ;d.signedWorkJ+=r.signedWorkJ;
 }
}
