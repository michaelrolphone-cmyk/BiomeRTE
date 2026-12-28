// Other original room collider closures: authored disk planes, compound
// transforms with actual child order, and unilateral sampled surfaces.
// They have the same outer node reaction/friction as an ordinary box.
struct RigidPlane {Vec n;double k;};
struct SurfaceCell {double key;Vec p;};
struct RigidNode {U type,start,count,next;Bounds bounds;RigidBox box;double matrix[16],inverse[16];};
static_assert(sizeof(RigidNode)==432&&sizeof(RigidPlane)==32&&sizeof(SurfaceCell)==32);
struct RigidScene {const RigidNode* nodes;const U* roots;const RigidPlane* planes;const SurfaceCell* cells;U count;};
HD static bool spans(Bounds b,Vec p,Vec q){return overlap(b,{{mind(p.x,q.x),mind(p.y,q.y),mind(p.z,q.z)},{maxd(p.x,q.x),maxd(p.y,q.y),maxd(p.z,q.z)}});}
HD static Vec transform(Vec p,const double* e){
 double w=1/(e[3]*p.x+e[7]*p.y+e[11]*p.z+e[15]);
 return {(e[0]*p.x+e[4]*p.y+e[8]*p.z+e[12])*w,(e[1]*p.x+e[5]*p.y+e[9]*p.z+e[13])*w,(e[2]*p.x+e[6]*p.y+e[10]*p.z+e[14])*w};
}
HD static bool projectDisk(Vec& p,Vec old,const RigidPlane* rows,U count){
 double start=-INFINITY,end=INFINITY,nearest=-INFINITY;RigidPlane hit{},side{};bool hasHit=false,inside=true;
 for(U i=0;i<count;i++){
   auto plane=rows[i];double from=plane.n.dot(old)-plane.k,to=plane.n.dot(p)-plane.k;
   if(from>=0)inside=false;
   if(to>nearest){nearest=to;side=plane;}
   if(from>=0&&to>=0)return false;
   if(from<0&&to<0)continue;
   double t=from/(from-to);
   if(from>=0){
     if(hasHit&&fabs(t-start)<1e-12){
       Vec sum=hit.n+plane.n;double length=sqrt(sum.sq());
       if(length>1e-12)hit={sum*(1/length),(hit.k+plane.k)/length};
     }else if(t>start){hit=plane;hasHit=true;start=t;}
   }else end=mind(end,t);
   if(start>=end)return false;
 }
 if(inside){if(nearest>=0)return false;hit=side;hasHit=true;}
 if(!hasHit)return false;p+=hit.n*(hit.k-hit.n.dot(p));return true;
}
HD static const SurfaceCell* findCell(const SurfaceCell* rows,U count,double key){
 U lo=0,hi=count;while(lo<hi){U mid=lo+(hi-lo)/2;if(rows[mid].key<key)lo=mid+1;else hi=mid;}
 return lo<count&&rows[lo].key==key?rows+lo:nullptr;
}
HD static bool projectSurface(Vec& p,Vec old,const SurfaceCell* rows,U count){
 constexpr double pitch=.035,safe=9007199254740991.;double i=floor(p.x/pitch),j=floor(p.z/pitch),best=-INFINITY;
 if(!isFinite(i)||!isFinite(j)||fabs(i)>safe||fabs(j)>safe)return false;
 for(int a=-1;a<=1;a++)for(int b=-1;b<=1;b++){
   auto cell=findCell(rows,count,(i+a)*32768+(j+b));if(!cell)continue;
   double x=cell->p.x-p.x,z=cell->p.z-p.z,d=x*x+z*z;
   if(d>pitch*pitch*.67)continue;
   double top=cell->p.y+.007-d/pitch*.12;
   if(top>p.y&&top<=old.y+.020&&top>best)best=top;
 }
 if(best==-INFINITY)return false;p.y=best;return true;
}
HD static bool projectRigid(RigidScene s,U index,Vec& p,Vec old){
 const auto& r=s.nodes[index];
 if(!spans(r.bounds,p,old))return false;
 if(r.type==0)return projectBox(p,old,r.box);
 if(r.type==1)return projectDisk(p,old,s.planes+r.start,r.count);
 if(r.type==2)return projectSurface(p,old,r.count?s.cells+r.start:nullptr,r.count);
 // Authored compounds can include boxes, disks and deeper compounds.
 // The transformed prior stays fixed as each current child correction
 // is applied in precisely the original component order.
 Vec a=transform(p,r.inverse),b=transform(old,r.inverse);bool hit=false;
 for(U j=r.start,k=0;k<r.count;k++){if(projectRigid(s,j,a,b))hit=true;j=s.nodes[j].next;}
 if(hit)p=transform(a,r.matrix);return hit;
}
HD static void projectRigidNode(Scene s,U i,RigidScene shapes,double* reactions,double ms,double mk,bool first,const U* admitted=nullptr){
 Vec& p=s.p[i];const Vec old=s.prev[i];
 for(U j=0;j<shapes.count;j++){
   double& force=reactions[size_t(j)*s.n+i];const auto& root=shapes.nodes[shapes.roots[j]];
   if(root.type==4){
     U g=root.start;size_t at=size_t(g)*s.n+i;Vec before=p;
     bool projected=occupancyProject(s.occupancy[g],p,old,true,&s.control->failure);
     const auto& trial=s.occupancyAccepted[at];if(!projected&&!trial.depth)continue;
     s.occupancyTouched[at]=1;if(force<0)force=0;
     Vec normal=p-before;double depth=sqrt(normal.sq());
     if(depth>=1e-12)force+=depth/(s.inv[i]*s.dt*s.dt);
     normal+=trial.normal;double total=depth+trial.depth;
     if(total>=1e-12&&normal.sq()>1e-24){
       normal=normal*(1/sqrt(normal.sq()));Vec slide=p-old;slide+=normal*(-slide.dot(normal));double length=sqrt(slide.sq());
       if(length>0)p+=slide*(length<=ms*total?-1:-mk*total/length);
     }
     continue;
   }
   if(first)force=-1;if(admitted&&!admitted[j])continue;
   Vec before=p;if(!projectRigid(shapes,shapes.roots[j],p,old))continue;
   Vec n=p-before;double depth=sqrt(n.sq());if(force<0)force=0;
   if(depth>=1e-12){force+=depth/(s.inv[i]*s.dt*s.dt);if(n.sq()>1e-24){
      n=n*(1/depth);Vec slide=p-old;slide+=n*(-slide.dot(n));double length=sqrt(slide.sq());
      if(length>0)p+=slide*(length<=ms*depth?-1:-mk*depth/length);
   }}
 }
}
#ifdef __CUDACC__
__global__ void kRigidNodes(Scene s,RigidScene shapes,double* reactions,double ms,double mk,bool first,const U* admitted=nullptr){
 U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<s.n)projectRigidNode(s,i,shapes,reactions,ms,mk,first,admitted);
}
#endif
