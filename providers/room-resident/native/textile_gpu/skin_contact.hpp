// Cross-owner CCD for an immutable, moving triangle surface. The exact
// original ordered hierarchy is supplied by the owning contact topology.
// Neither skin vertex translates in response to cloth, nor does this
// create a surrogate capsule, occupancy raster or visual-only collider.
#ifdef ROOM_PORTABLE_SKIN_LOD
struct SkinSweep;
// Witnesses are owned by one immutable start pose, material start sample,
// orientation and radius. End positions, impulses, work and ranks stay live.
struct SkinCounters {
 uint64_t queries=0,hits=0,visits=0,pairs=0,reverse=0,edges=0,contacts=0;
 uint64_t initial=0,reused=0,windings=0,iterations=0,refitNs=0,searchNs=0,projectNs=0;
 uint64_t fallbacks=0,rebuilds=0,separatedReuse=0,retained=0;
};
static void refineSkinBranch(SkinSweep& sweep,bool edge,U node,const U* faces,const EdgeIds* edges);
#endif
struct SkinContactScene {
 ContactScene cloth,skin;
 const U* faceOffset; const U* incidentFaces; const U* authoredFaces; U faceCount;
 bool signedSurface,positive;
 U* ranks; KinematicStats* result;
 Vec* normalVelocityCorrection=nullptr;
#ifdef ROOM_PORTABLE_SKIN_LOD
 SkinSweep* demand=nullptr;
 SkinWitness* witnesses=nullptr;
 SkinCounters* counts=nullptr;
#endif
};
HD static Vec at(const ContactScene& c,U i,double t){return c.prev[i]+(c.p[i]-c.prev[i])*t;}
HD static Vec skinNormal(SkinContactScene s,const U* ids,U count,double time){
 Vec sum{};
 if(count==3)return unit((at(s.skin,ids[1],time)-at(s.skin,ids[0],time)).cross(at(s.skin,ids[2],time)-at(s.skin,ids[0],time)));
 // Ordered incident list must follow the authored triangle list.
 for(U k=s.faceOffset[ids[0]];k<s.faceOffset[ids[0]+1];k++){
   const U* face=s.authoredFaces+3*s.incidentFaces[k];
   bool includes=true;
   for(U j=1;j<count;j++)if(ids[j]!=face[0]&&ids[j]!=face[1]&&ids[j]!=face[2])includes=false;
   if(includes)sum+=unit((at(s.skin,face[1],time)-at(s.skin,face[0],time)).cross(at(s.skin,face[2],time)-at(s.skin,face[0],time)));
 }
 return unit(sum);
}
// Identical oriented winding number to posedSkinWinding. Use only for a
// signed surface whose authored orientation is explicitly qualified.
HD static double skinAngle(SkinContactScene s,Vec point,double time,U f){
 const U* face=s.authoredFaces+3*f;
 Vec a=at(s.skin,face[0],time)-point,b=at(s.skin,face[1],time)-point,c=at(s.skin,face[2],time)-point;
 double A=sqrt(a.sq()),B=sqrt(b.sq()),C=sqrt(c.sq());
 if(!A||!B||!C)return 0;
 return 2*atan2(a.dot(b.cross(c)),A*B*C+a.dot(b)*C+b.dot(c)*A+c.dot(a)*B);
}
HD static double skinWindingSum(SkinContactScene s,Vec point,double time,bool warp){
 double sum=0;
#ifdef __CUDA_ARCH__
 if(warp){
   // Every lane follows this same signed query. Evaluate expensive
   // triangle angles concurrently, then read them in authored order.
   for(U base=0;base<s.faceCount;){
     U n=s.faceCount-base<32?s.faceCount-base:32,lane=threadIdx.x%32;
     double value=lane<n?skinAngle(s,point,time,base+lane):0;
     for(U j=0;j<n;j++)sum+=__shfl_sync(0xffffffffu,value,j);
     base+=n;
   }
   return sum;
 }
#endif
 for(U f=0;f<s.faceCount;f++)sum+=skinAngle(s,point,time,f);
 return sum;
}
HD static bool insideSkin(SkinContactScene s,Vec point,double time,bool warp=false){
#ifdef ROOM_PORTABLE_SKIN_LOD
 if(s.counts)++s.counts->windings;
#endif
 return skinWindingSum(s,point,time,warp)/(4*3.14159265358979323846)>.5;
}
HD static bool skinSweep(SkinContactScene s,const U* ids,U split,bool bodyFirst,const Vec* old,const Vec* travel,Vec& normal,double* w,double& toi,bool warp=false){
 if(!s.signedSurface)return swept(old,travel,split,0,0,s.cloth.radius,normal,w,toi,int(bodyFirst?!s.positive:s.positive)
#ifdef ROOM_PORTABLE_SKIN_LOD
   ,nullptr,s.witnesses
#endif
 );
 constexpr double tol=1e-8;double t=0;U iteration=0;
#ifdef ROOM_PORTABLE_SKIN_LOD
 if(s.witnesses&&s.witnesses->kind==SkinWitness::Separated){
   if(!s.witnesses->advance(travel,split,t))return false;
   iteration=1; // Keep the original limit, including the first sample.
 }
#endif
 for(;;iteration++){
#ifdef ROOM_PORTABLE_SKIN_LOD
   if(s.counts)++s.counts->iterations;
#endif
   Vec now[4];for(U i=0;i<4;i++)now[i]=old[i]+travel[i]*t;
   normal=split==1?closestFace(now,w):closestEdges(now,w);
   double gap=sqrt(normal.sq()),side=bodyFirst?-1:1;
   const U* body=ids+(bodyFirst?0:split);U count=bodyFirst?split:4-split;
   if(gap>1e-12)normal=normal*(1/gap);
   else {
     Vec outward=skinNormal(s,body,count,t);
     if(!outward.sq())return false;
     normal=outward*side;
   }
   if(gap<=s.cloth.radius+tol){
     Vec outward=skinNormal(s,body,count,t);
     if(outward.sq()&&normal.dot(outward)*side<0){
       Vec cloth{};for(U i=0;i<4;i++)if((i<split)!=bodyFirst)cloth+=now[i]*fabs(w[i]);
       if(insideSkin(s,cloth,t,warp))normal=outward*side;
     }
     toi=t;return true;
   }
#ifdef ROOM_PORTABLE_SKIN_LOD
   if(s.witnesses&&!iteration&&isFinite(gap))s.witnesses->remember(normal,gap-s.cloth.radius);
#endif
   double rate=closingRate(normal,travel,split);
   if(rate<=0||gap-s.cloth.radius>(1-t)*rate)return false;
   if(iteration>=47){toi=-1;return true;}
   t+=(gap-s.cloth.radius)/rate;
 }
}
HD static U skinProjection(SkinContactScene s,const U* ids,U split,bool bodyFirst,ContactStats& report,bool warp=false){
 Vec p[4],old[4],travel[4],normal{};double inv[4]={},w[4],toi=0;
 for(U i=0;i<4;i++){
   bool skin=(i<split)==bodyFirst;const ContactScene& c=skin?s.skin:s.cloth;
   p[i]=c.p[ids[i]];old[i]=c.prev[ids[i]];travel[i]=p[i]-old[i];if(!skin)inv[i]=c.inv[ids[i]];
 }
#ifdef ROOM_PORTABLE_SKIN_LOD
 if(s.witnesses&&s.witnesses->kind==SkinWitness::Separated&&s.counts)++s.counts->separatedReuse;
 if(s.witnesses&&s.witnesses->kind==SkinWitness::Contact){
   normal=s.witnesses->normal;
   for(U j=0;j<4;j++)w[j]=s.witnesses->weights[j];
   if(s.counts)++s.counts->reused;
 }else
#endif
 {
   if(!skinSweep(s,ids,split,bodyFirst,old,travel,normal,w,toi,warp))return 0;
#ifdef ROOM_PORTABLE_SKIN_LOD
   if(s.witnesses&&toi==0){
     s.witnesses->normal=normal;
     for(U j=0;j<4;j++)s.witnesses->weights[j]=w[j];
     s.witnesses->kind=SkinWitness::Contact;
     if(s.counts)++s.counts->initial;
   }
#endif
 }
 if(toi<0)report.uncertain++;
 Vec d{},q{};double effective=0,target=s.cloth.radius;
 for(U i=0;i<4;i++){effective+=w[i]*w[i]*inv[i];d+=p[i]*w[i];q+=travel[i]*w[i];}
 if(toi==0&&s.signedSurface){double initial=normal.dot(d)-normal.dot(q);if(initial>=0&&initial<target)target=initial;}
 double depth=target-normal.dot(d);if(depth<=0||!effective)return 0;
 double impulseDepth=depth;
#if !defined(__CUDACC__) && !defined(BIOME_METAL)
 // Experimental inelastic skin contact: separate numerical separation
 // displacement from actual normal velocity impulse. Keep CCD's old
 // coordinates unchanged until every geometric projection is finished.
 if(s.normalVelocityCorrection&&toi>=0){
   double vn=normal.dot(q);
   for(U i=0;i<4;i++)if(inv[i])vn-=w[i]*normal.dot(s.normalVelocityCorrection[ids[i]]);
   impulseDepth=maxd(0,-vn);
   const Vec correction=normal*(depth-impulseDepth);
   for(U i=0;i<4;i++)if(inv[i]&&w[i])s.normalVelocityCorrection[ids[i]]+=correction*(inv[i]*w[i]/effective);
 }
#endif
 q+=normal*(-normal.dot(q));double slide=sqrt(q.sq()),ms=sqrt(s.cloth.muS*s.cloth.muS),mk=sqrt(s.cloth.muK*s.cloth.muK);
 d=normal*depth+q*(slide<=ms*depth?-1:-mk*depth/slide);
 // Body work belongs to the actual normal momentum impulse and the
 // existing tangential Coulomb displacement, not numerical separation.
 const Vec accounted=impulseDepth==depth?d:d+normal*(impulseDepth-depth);
 double work=0,dt=s.cloth.dt;
 for(U i=0;i<4;i++)if((i<split)==bodyFirst)work-=w[i]*accounted.dot(travel[i])/(effective*dt*dt);
 report.signedWorkJ+=work;report.workBoundJ+=maxd(0,work);
 U mask=0;bool writer=true;
#ifdef __CUDA_ARCH__
 if(warp){__syncwarp();writer=threadIdx.x%32==0;}
#endif
 for(U i=0;i<4;i++)if(inv[i]&&w[i]){
   if(writer)s.cloth.p[ids[i]]+=d*(inv[i]*w[i]/effective);
   if(toi>=0)mask|=1u<<i;
 }
 if(toi<0)return 0;
 if(split==1)report.vertexFace++;else report.edgeEdge++;
 report.maxCorrectionM=maxd(report.maxCorrectionM,depth);report.normalImpulseNs+=impulseDepth/(effective*dt);
 return mask;
}
HD static void publishSkin(SkinContactScene s,const U* ids,U mask){
 for(U i=0;i<4;i++)if(mask&(1u<<i))if(s.ranks[ids[i]]==UINT32_MAX)s.ranks[ids[i]]=s.result->sequence++;
}
HD static void crossSkinPair(SkinContactScene s,const U* ids,U split,bool bodyFirst,ContactStats& report){publishSkin(s,ids,skinProjection(s,ids,split,bodyFirst,report));}
HD static void skinScan(SkinContactScene s,const ContactNode* nodes,const Bounds* bounds,U count,Bounds box,U a,U b,bool edge,bool bodyFirst,ContactStats& report){
 for(U i=0;i<count;){
#ifdef ROOM_PORTABLE_SKIN_LOD
   if(s.counts)++s.counts->visits;
#endif
   ContactNode node=nodes[i];
   if(overlap(box,bounds[i])){
     if(!node.leaf){
#ifdef ROOM_PORTABLE_SKIN_LOD
       // Only descend once both swept boxes overlap. Body vertices still
       // query every cloth tree in the unchanged reverse scan below.
       if(!bodyFirst&&s.demand)refineSkinBranch(*s.demand,edge,i,s.authoredFaces,s.skin.edge);
#endif
       i++;continue;
     }
     U ids[4];if(edge){ids[0]=a;ids[1]=b;ids[2]=node.ids[0];ids[3]=node.ids[1];}
     else{ids[0]=a;ids[1]=node.ids[0];ids[2]=node.ids[1];ids[3]=node.ids[2];}
#ifdef ROOM_PORTABLE_SKIN_LOD
     if(s.counts){++s.counts->pairs;s.counts->reverse+=bodyFirst;s.counts->edges+=edge;}
#endif
     crossSkinPair(s,ids,edge?2:1,bodyFirst,report);
   }
   i=node.next;
 }
}
HD static void orderedSkin(SkinContactScene s){
 ContactStats report{};auto a=s.cloth,b=s.skin;
 for(U i=0;i<a.n;i++)skinScan(s,b.triTree,b.triangles,b.triNodes,a.points[i],i,0,false,false,report);
 for(U i=0;i<a.edges;i++){EdgeIds e=a.edge[i];skinScan(s,b.edgeTree,b.edgeBounds,b.edgeNodes,joinBounds(a.points[e.a],a.points[e.b]),e.a,e.b,true,false,report);}
 for(U i=0;i<b.n;i++)skinScan(s,a.triTree,a.triangles,a.triNodes,b.points[i],i,0,false,true,report);
#ifdef ROOM_PORTABLE_SKIN_LOD
 if(s.counts){
   s.counts->queries+=size_t(a.n)+a.edges+b.n;
   s.counts->contacts+=report.vertexFace+report.edgeEdge;
 }
#endif
 s.result->force+=report.normalImpulseNs/a.dt;s.result->work+=report.workBoundJ;s.result->signedWork+=report.signedWorkJ;
}

// Frozen swept traversal; immutable skin can be read concurrently. Each
// constraint depends on all potentially writable cloth nodes, even if
// narrow phase later rejects. No contact ordering or constitutive change.
struct SkinPair {U ids[4],split,bodyFirst,level,mask;};
#ifdef ROOM_PORTABLE_SKIN_LOD
static U portableSkinProjection(SkinContactScene s,const SkinPair& q,size_t,ContactStats& row){
 if(s.witnesses)s.witnesses+=q.level;
 return skinProjection(s,q.ids,q.split,bool(q.bodyFirst),row);
}
#endif
struct SkinPlan {U count,levels,overflow,reserved;};
struct SkinWorkspace {
 U queries,capacity;U* counts;U* offsets;SkinPair* pairs;ContactStats* rows;
 U* last;U* levelOffsets;U* levelOrder;U* levelCursor;SkinPlan* plan;
};
HD static U skinQuery(SkinContactScene s,U query,SkinPair* out,U* first=nullptr,U begin=0,U limit=UINT32_MAX,U skip=0){
 auto a=s.cloth,b=s.skin;bool bodyFirst=query>=a.n+a.edges,edge=!bodyFirst&&query>=a.n;
 U x=query,y=0,count=0;const ContactNode* tree=b.triTree;const Bounds* bounds=b.triangles;U size=b.triNodes;Bounds box{};
 if(bodyFirst){x=query-a.n-a.edges;box=b.points[x];tree=a.triTree;bounds=a.triangles;size=a.triNodes;}
 else if(edge){auto e=a.edge[query-a.n];x=e.a;y=e.b;box=joinBounds(a.points[x],a.points[y]);tree=b.edgeTree;bounds=b.edgeBounds;size=b.edgeNodes;}
 else box=a.points[x];
 for(U i=begin;i<size;){
   auto n=tree[i];if(overlap(box,bounds[i])){
     if(!n.leaf){i++;continue;}
     if(!count&&first)*first=i;
     if(out&&count>=skip)out[count-skip]=edge?SkinPair{{x,y,n.ids[0],n.ids[1]},2,0,0,0}:SkinPair{{x,n.ids[0],n.ids[1],n.ids[2]},1,U(bodyFirst),0,0};
     if(++count==limit)break;
   }i=n.next;
 }
 return count;
}
HD static void skinPrefix(SkinWorkspace w){
 uint64_t count=0;w.offsets[0]=0;*w.plan={};
 for(U i=0;i<w.queries;i++){count+=w.counts[i];if(count>w.capacity){w.plan->overflow=1;return;}w.offsets[i+1]=U(count);}
 w.plan->count=U(count);
}
HD static void skinLayers(SkinContactScene s,SkinWorkspace w){
 if(w.plan->overflow)return;
 U count=w.plan->count,levels=0;
 for(U i=0;i<s.cloth.n;i++)w.last[i]=0;
 for(U i=0;i<=count+1;i++)w.levelOffsets[i]=0;
 for(U i=0;i<count;i++){
   auto q=w.pairs[i];U level=1;
   for(U j=0;j<4;j++)if((j<q.split)!=bool(q.bodyFirst)&&s.cloth.inv[q.ids[j]]){U k=q.ids[j];level=level>w.last[k]?level:w.last[k]+1;}
   for(U j=0;j<4;j++)if((j<q.split)!=bool(q.bodyFirst)&&s.cloth.inv[q.ids[j]])w.last[q.ids[j]]=level;
   w.pairs[i].level=level;levels=levels>level?levels:level;w.levelOffsets[level+1]++;
 }
 for(U i=1;i<=levels+1;i++)w.levelOffsets[i]+=w.levelOffsets[i-1];
 for(U i=0;i<=levels;i++)w.levelCursor[i]=w.levelOffsets[i];
 for(U i=0;i<count;i++){U l=w.pairs[i].level;w.levelOrder[w.levelCursor[l]++]=i;}
 w.plan->levels=levels;
}
HD static void applySkin(SkinContactScene s,SkinWorkspace w,U i){
 auto q=w.pairs[i];ContactStats row{};w.pairs[i].mask=skinProjection(s,q.ids,q.split,bool(q.bodyFirst),row);w.rows[i]=row;
}
HD static void orderedSkinRanks(SkinContactScene s,SkinWorkspace w){
 ContactStats report{};
 for(U i=0;i<w.plan->count;i++){
   auto q=w.pairs[i];auto row=w.rows[i];publishSkin(s,q.ids,q.mask);
   report.normalImpulseNs+=row.normalImpulseNs;report.workBoundJ+=row.workBoundJ;report.signedWorkJ+=row.signedWorkJ;
 }
 s.result->force+=report.normalImpulseNs/s.cloth.dt;s.result->work+=report.workBoundJ;s.result->signedWork+=report.signedWorkJ;
}
