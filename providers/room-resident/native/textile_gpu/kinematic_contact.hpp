// Kinematic CCD uses the same conservative four-feature sweep and Coulomb
// projection as sewn self-contact. Only cloth DOFs receive a displacement.
struct KinematicStats {double force,work,signedWork;U sequence,reserved;};
struct CapsuleInput {Vec a,b,oldA,oldB;double radius;Bounds bounds;U group,positive;};
static_assert(sizeof(CapsuleInput)==160);
struct CapsuleScene {
 Vec*p;const Vec*prev;const double*inv;U n,faces,edges,groups,count;
 const Face* materialFaces;const EdgeIds* materialEdges;const CapsuleInput* bodies;
 Bounds* points;U* ranks;KinematicStats* result;double radius,muS,muK,dt;const U* admitted=nullptr;
};
HD static bool exactly(Vec a,Vec b){return a.x==b.x&&a.y==b.y&&a.z==b.z;}
HD static Bounds sweptBox(Vec a,Vec b,double r){
 return {{mind(a.x,b.x)-r,mind(a.y,b.y)-r,mind(a.z,b.z)-r},{maxd(a.x,b.x)+r,maxd(a.y,b.y)+r,maxd(a.z,b.z)+r}};
}
// Exact original room capsule interpolation, including its swept broad phase.
HD static CapsuleInput capsuleInterval(CapsuleInput c,double from,double to){
 if((from==0&&to==1)||(exactly(c.a,c.oldA)&&exactly(c.b,c.oldB)))return c;
 Vec a=c.a,b=c.b,oa=c.oldA,ob=c.oldB;
 c.a=oa+(a-oa)*to;c.b=ob+(b-ob)*to;
 c.oldA=oa+(a-oa)*from;c.oldB=ob+(b-ob)*from;
 const double r=(c.radius+.009)+.00003;
 c.bounds=joinBounds(sweptBox(c.a,c.oldA,r),sweptBox(c.b,c.oldB,r));
 return c;
}
#ifdef __CUDACC__
__global__ void kCapsuleInterval(const CapsuleInput* originals,CapsuleInput* current,U n,double from,double to){
 U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<n)current[i]=capsuleInterval(originals[i],from,to);
}
#endif
HD static Bounds primitiveBounds(CapsuleScene s,const U* ids,U n){
 Bounds b=s.points[ids[0]];for(U j=1;j<n;j++)b=joinBounds(b,s.points[ids[j]]);return b;
}
HD static bool endpointNear(CapsuleScene s,const U* ids,Vec p,Vec q,double r){
 Bounds b=sweptBox(s.p[ids[0]],s.prev[ids[0]],0);
 for(U j=1;j<3;j++)b=joinBounds(b,sweptBox(s.p[ids[j]],s.prev[ids[j]],0));
 return overlap(sweptBox(p,q,r),b);
}
HD static void touchKinematic(CapsuleScene s,U group,U i){
 U& rank=s.ranks[size_t(group)*s.n+i];
 if(rank==UINT32_MAX)rank=s.result->sequence++;
}
HD static U capsuleProjection(CapsuleScene s,const CapsuleInput& shape,const U* ids,U split,Vec a,Vec oldA,ContactStats& r){
 U touches=0;
 Vec p[4],old[4],travel[4],normal{};double inv[4]={},w[4],toi=0;
 p[0]=a;old[0]=oldA;
 if(split==2){p[1]=shape.b;old[1]=shape.oldB;}
 for(U i=split;i<4;i++){U n=ids[i-split];p[i]=s.p[n];old[i]=s.prev[n];inv[i]=s.inv[n];}
 for(U i=0;i<4;i++)travel[i]=p[i]-old[i];
 if(!swept(old,travel,split,0,0,s.radius+shape.radius,normal,w,toi,int(shape.positive)))return 0;
 if(toi<0)r.uncertain++;
 double effective=0;Vec d{},q{};
 for(U i=0;i<4;i++){effective+=w[i]*w[i]*inv[i];d+=p[i]*w[i];q+=travel[i]*w[i];}
 double depth=s.radius+shape.radius-normal.dot(d);if(depth<=0||!effective)return 0;
 q+=normal*(-normal.dot(q));double slide=sqrt(q.sq());
 double ms=sqrt(s.muS*s.muS),mk=sqrt(s.muK*s.muK);
 d=normal*depth+q*(slide<=ms*depth?-1:-mk*depth/slide);
 double kinematic=0;
 for(U i=0;i<split;i++)kinematic-=w[i]*d.dot(travel[i])/(effective*s.dt*s.dt);
 if(kinematic)r.signedWorkJ+=kinematic;
 for(U i=split;i<4;i++){
   if(!inv[i]||!w[i])continue;
   U n=ids[i-split];s.p[n]+=d*(inv[i]*w[i]/effective);
   if(toi>=0)touches|=1u<<(i-split);
 }
 if(toi<0)return 0;
 if(split==1)r.vertexFace++;else r.edgeEdge++;
 r.maxCorrectionM=maxd(r.maxCorrectionM,depth);r.normalImpulseNs+=depth/(effective*s.dt);
 return touches;
}

// Keep the exact serial reaction identity/order; candidate workers defer
// only the receipt write, never change the shared narrow-phase formula.
HD static void capsulePair(CapsuleScene s,const CapsuleInput& shape,const U* ids,U split,Vec a,Vec oldA,ContactStats& r){
 U touches=capsuleProjection(s,shape,ids,split,a,oldA,r);
 for(U i=0;i<4-split;i++)if(touches&(1u<<i))touchKinematic(s,shape.group,ids[i]);
}
HD static void capsulePointBounds(CapsuleScene s,U i){s.points[i]=sweptBox(s.p[i],s.prev[i],s.radius);}
#ifdef ROOM_PORTABLE_SKIN_LOD
// Capsule projection consumes the frozen primitive bounds in authored
// order. Borrow the spent cloth BVH boxes after the self/cross sweep.
// The next skin or self pass always refits them from its own endpoints.
struct CapsuleTiles {
 static constexpr U width=32;
 Bounds* boxes=nullptr;
 Bounds* tiles=nullptr;
 template<class Query> void freeze(Bounds* scratch,size_t capacity,U count,Query bounds){
   if(count<2||capacity<size_t(count)+(count+width-1)/width)return;
   boxes=scratch;tiles=boxes+count;
   for(U i=0;i<count;i++){
     boxes[i]=bounds(i);
     auto& tile=tiles[i/width];tile=i%width?joinBounds(tile,boxes[i]):boxes[i];
   }
 }
 bool intersects(U& i,Bounds shape)const{
   if(i%width==0&&!overlap(tiles[i/width],shape)){
     i+=width-1;return false;
   }
   return overlap(boxes[i],shape);
 }
};
#endif
HD static void projectKinematicCapsules(CapsuleScene s
#ifdef ROOM_PORTABLE_SKIN_LOD
 ,CapsuleTiles faces={},CapsuleTiles edges={}
#endif
){
 ContactStats report{};
 for(U j=0;j<s.count;j++){
   if(s.admitted&&!s.admitted[j])continue;
   const CapsuleInput& shape=s.bodies[j];double before=report.normalImpulseNs;
   const bool sphere=exactly(shape.a,shape.b)&&exactly(shape.oldA,shape.oldB);
   for(U k=0;k<s.faces;k++){
     const U* f=s.materialFaces[k].idx;
#ifdef ROOM_PORTABLE_SKIN_LOD
     if(faces.boxes){if(!faces.intersects(k,shape.bounds))continue;}
     else
#endif
     if(!overlap(primitiveBounds(s,f,3),shape.bounds))continue;
     if(sphere||endpointNear(s,f,shape.a,shape.oldA,shape.radius+s.radius+1e-8))capsulePair(s,shape,f,1,shape.a,shape.oldA,report);
     if(!sphere&&endpointNear(s,f,shape.b,shape.oldB,shape.radius+s.radius+1e-8))capsulePair(s,shape,f,1,shape.b,shape.oldB,report);
   }
   if(!sphere)for(U k=0;k<s.edges;k++){
     U e[]={s.materialEdges[k].a,s.materialEdges[k].b};
#ifdef ROOM_PORTABLE_SKIN_LOD
     if(edges.boxes){if(!edges.intersects(k,shape.bounds))continue;}
     else if(!overlap(primitiveBounds(s,e,2),shape.bounds))continue;
     capsulePair(s,shape,e,2,shape.a,shape.oldA,report);
#else
     if(overlap(primitiveBounds(s,e,2),shape.bounds))capsulePair(s,shape,e,2,shape.a,shape.oldA,report);
#endif
   }
   double speed=maxd(sqrt((shape.a-shape.oldA).sq()),sqrt((shape.b-shape.oldB).sq()))/s.dt;
   // Use the binary64 device overload; an integer literal selects the
   // host-only mixed-type std::hypot overload under nvcc.
   report.workBoundJ+=(report.normalImpulseNs-before)*hypot(1.0,s.muS)*speed;
 }
 s.result->force+=report.normalImpulseNs/s.dt;
 s.result->work+=report.workBoundJ;s.result->signedWork+=report.signedWorkJ;
}
