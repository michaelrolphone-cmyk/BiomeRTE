// The actual posed sampled skin barrier from garmentBarrier. Coordinates
// are converted to the original Silk lattice for projection and back to
// metres; no signed triangle surrogate or new collision approximation.
struct OccupancyArm {Vec displacement,centre;double r2;Bounds bounds;};
static_assert(sizeof(OccupancyArm)==104);
struct OccupancyGrid {
 const unsigned char* field;const OccupancyArm* arms;U nx,ny,nz,armCount;
 double unit,scale,ox,oy,oz;
};
struct OccupancyTrial {Vec normal;double depth;};
HD static double occupancySample(OccupancyGrid g,double x,double y,double z){
 double I=floor(x),J=floor(y),K=floor(z);
 if(!(I>=0&&I<g.nx-1&&J>=0&&J<g.ny-1&&K>=0&&K<g.nz-1))return 0;
 U i=U(I),j=U(J),k=U(K);size_t slab=size_t(g.nx)*g.ny;
 size_t a=i+size_t(j)*g.nx+size_t(k)*slab,b=a+g.nx,c=a+slab,d=b+slab;
 double u=x-I,v=y-J,w=z-K;const auto* f=g.field;
 return (1-w)*((1-v)*((1-u)*f[a]+u*f[a+1])+v*((1-u)*f[b]+u*f[b+1]))+
        w*((1-v)*((1-u)*f[c]+u*f[c+1])+v*((1-u)*f[d]+u*f[d+1]));
}
HD static double occupancyDepth(OccupancyGrid g,Vec p){double s=g.scale*g.unit;return occupancySample(g,p.x*s+g.ox,p.y*s+g.oy,p.z*s+g.oz);}
HD static bool occupancyRelative(OccupancyGrid g,Vec& from,Vec to){
 double score=INFINITY;const OccupancyArm* best=nullptr;
 for(U i=0;i<g.armCount;i++){
   const auto& a=g.arms[i];
   if((from.x<a.bounds.lo.x&&to.x<a.bounds.lo.x)||(from.x>a.bounds.hi.x&&to.x>a.bounds.hi.x)||
      (from.y<a.bounds.lo.y&&to.y<a.bounds.lo.y)||(from.y>a.bounds.hi.y&&to.y>a.bounds.hi.y)||
      (from.z<a.bounds.lo.z&&to.z<a.bounds.lo.z)||(from.z>a.bounds.hi.z&&to.z>a.bounds.hi.z))continue;
   Vec x=from-a.centre,u=a.displacement+from-to;double approach=x.dot(u);
   if(approach<=0)continue;
   double t=mind(1,approach/u.sq()),d=(x-u*t).sq();
   if(d<a.r2&&d<score){best=&a;score=d;}
 }
 if(!best)return false;from+=best->displacement;return true;
}
HD static double component(Vec p,U axis){return axis==0?p.x:axis==1?p.y:p.z;}
HD static bool occupancyLimit(OccupancyGrid g,Vec from,Vec& to){
 double s=g.scale*g.unit,n=ceil(2*s*sqrt((from-to).sq()));
 if(!isFinite(n)||n>9007199254740991.)return false;
 double first=1,last=n;
 if(n>2*(double(g.nx)+g.ny+g.nz)){
   for(U axis=0;axis<3;axis++){
     double offset=axis==0?g.ox:axis==1?g.oy:g.oz,extent=(axis==0?g.nx:axis==1?g.ny:g.nz)-1;
     double p=component(from,axis)*s+offset,d=(component(to,axis)-component(from,axis))*s;
     if(!d){if(p<0||p>=extent)return true;continue;}
     double a=(-p/d)*n,b=((extent-p)/d)*n;
     first=maxd(first,floor(mind(a,b))-1);last=mind(last,ceil(maxd(a,b))+1);
     if(first>last)return true;
   }
 }
 for(double i=first;i<=last;i++){
   Vec p=from+(to-from)*(i/n);
   if(occupancyDepth(g,p)<=.38)continue;
   to=from+(to-from)*((i-1)/n);break;
 }
 return true;
}
HD static bool occupancyProject(OccupancyGrid g,Vec& p,Vec old,bool relative,U* fault){
 double s=g.scale*g.unit;Vec original{p.x/g.unit,p.y/g.unit,p.z/g.unit},candidate=original,intended=candidate,from{old.x/g.unit,old.y/g.unit,old.z/g.unit},normal{};
 bool arm=false;
 if(relative&&g.armCount){
   from=from*g.unit;candidate=candidate*g.unit;arm=occupancyRelative(g,from,candidate);
   from=from*(1/g.unit);candidate=intended;
 }
 double entry=occupancyDepth(g,from);
 if(arm&&entry>=.24&&entry<1.5)candidate=from;
 else if(entry<.24&&(from-candidate).sq()>1e-6){
   if(!occupancyLimit(g,from,candidate)){
#ifdef __CUDA_ARCH__
     atomicExch(fault,1);
#else
     *fault=1;
#endif
     return false;
   }
 }
 bool touched=(candidate-intended).sq()>1e-8;
 for(U j=0;j<16;j++){
   double d=occupancyDepth(g,candidate);if(d<=.20)break;
   double x=candidate.x*s+g.ox,y=candidate.y*s+g.oy,z=candidate.z*s+g.oz,h=d>1?mind(d,3):.92;
   normal={occupancySample(g,x-h,y,z)-occupancySample(g,x+h,y,z),
     occupancySample(g,x,y-h,z)-occupancySample(g,x,y+h,z),
     occupancySample(g,x,y,z-h)-occupancySample(g,x,y,z+h)};
   if(normal.sq()<1e-8)break;
   normal=normal*(1/sqrt(normal.sq()));
   candidate+=normal*(mind(2,(d-.12)*1.05)/s);touched=true;
 }
 Vec delta=candidate-original;
 if(!touched||!delta.sq())return false;
 p+=delta*g.unit;return true;
}
