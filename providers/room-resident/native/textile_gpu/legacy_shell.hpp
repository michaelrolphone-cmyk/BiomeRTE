// Ordered XPBD shell used by existing quilt/workshop material. This is
// not a substitution of the variational objective or its trajectory:
// exactly the original block membrane and signed hinge updates.
HD static void legacyMembrane(Scene s,U index,Vec* lambdas){
 const Face& t=s.faces[index];const Material& r=s.materials[t.mat];FaceWork q{};
 if(!frame(t,s.p,q))return;
 const double* C=r.C;double rate=r.viscosity/s.dt,scale=t.area*s.dt*s.dt,stress[3],diagonal[3];
 response(r,q.e,s.q+3*index,stress,diagonal);
 const Vec Uv=q.Uv,W=q.W;double aa=0,bb=0,cc=0,ab=0,ac=0,bc=0,rhs[3];
 const Vec lambda=lambdas[index];double lm[]={lambda.x,lambda.y,lambda.z};
 for(U i=0;i<3;i++){
   double mass=s.inv[t.idx[i]],ui=t.u[i],vi=t.v[i],du=ui*q.iu,dv=vi*q.iv;
   Vec a=Uv*du,b=W*dv,c=Uv*vi+W*ui;
   aa+=mass*a.sq();bb+=mass*b.sq();cc+=mass*c.sq();ab+=mass*a.dot(b);ac+=mass*a.dot(c);bc+=mass*b.dot(c);
   const double* row=C+3*i,*start=s.fw[index].start;
   double viscous=0+row[0]*(q.e[0]-start[0])+row[1]*(q.e[1]-start[1])+row[2]*(q.e[2]-start[2]);
   rhs[i]=-lm[i]-scale*(stress[i]+rate*viscous);
 }
 double k00=scale*(diagonal[0]+rate*C[0]),k01=scale*(C[1]+rate*C[1]),k02=scale*(C[2]+rate*C[2]);
 double k11=scale*(diagonal[1]+rate*C[4]),k12=scale*(C[5]+rate*C[5]),k22=scale*(diagonal[2]+rate*C[8]);
 double A=k11*k22-k12*k12,B=k02*k12-k01*k22,C02=k01*k12-k02*k11,mult=1/(k00*A+k01*B+k02*C02);
 double a=A*mult,b=B*mult,c=C02*mult,d=(k00*k22-k02*k02)*mult,g=(k01*k02-k00*k12)*mult,l=(k00*k11-k01*k01)*mult;
 double h0=sqrt(aa+a),h10=(ab+b)/h0,h20=(ac+c)/h0,h1=sqrt(bb+d-h10*h10),h21=(bc+g-h10*h20)/h1,h2=sqrt(cc+l-h20*h20-h21*h21);
 if(!(h2>0&&isFinite(h2)))return;
 double r0=(a*rhs[0]+b*rhs[1]+c*rhs[2])/h0,r1=(b*rhs[0]+d*rhs[1]+g*rhs[2]-h10*r0)/h1;
 double z=(c*rhs[0]+g*rhs[1]+l*rhs[2]-h20*r0-h21*r1)/(h2*h2),y=(r1-h21*z)/h1,x=(r0-h10*y-h20*z)/h0;
 Vec grad[3],u{},v{};
 for(U i=0;i<3;i++){
   double ui=t.u[i],vi=t.v[i],a=ui*q.iu,b=vi*q.iv,w=s.inv[t.idx[i]];
   Vec g{(Uv.x*a*x+W.x*b*y+(Uv.x*vi+W.x*ui)*z)*w,
     (Uv.y*a*x+W.y*b*y+(Uv.y*vi+W.y*ui)*z)*w,
     (Uv.z*a*x+W.z*b*y+(Uv.z*vi+W.z*ui)*z)*w};
   grad[i]=g;u+=g*ui;v+=g*vi;
 }
 double size=maxd(u.sq(),v.sq()),radius=.5*maxd(1,maxd(q.e[0]+1,q.e[1]+1));
 double fraction=size>radius*radius?radius/sqrt(size):1;
 lambdas[index]+=Vec{x*fraction,y*fraction,z*fraction};
 for(U i=0;i<3;i++)s.p[t.idx[i]]+=grad[i]*fraction;
}
HD static void legacyHinge(Scene s,U i,double* lambdas){
 const Hinge& h=s.hinges[i];HingeWork q{};
 if(!hingeFrame(h,s.p,q))return;
 double w=0;for(U j=0;j<4;j++)w+=s.inv[h.idx[j]]*q.grad[j].sq();
 double scale=s.dt*s.dt*h.k,rate=s.hingeViscosity/s.dt;
 double dl=-(lambdas[i]+scale*(wrap(q.theta-h.rest)+rate*wrap(q.theta-s.hw[i].start)))/(1+scale*(1+rate)*w);
 lambdas[i]+=dl;
 for(U j=0;j<4;j++)s.p[h.idx[j]]+=q.grad[j]*(dl*s.inv[h.idx[j]]);
}
HD static void legacySweep(Scene s,Vec* faces,double* hinges,bool reverse){
 for(U i=0;i<s.f;i++)legacyMembrane(s,reverse?s.f-1-i:i,faces);
 for(U i=0;i<s.h;i++)legacyHinge(s,reverse?s.h-1-i:i,hinges);
}
struct LegacySchedule {const U* faceOrder;const U* faceOffsets;const U* hingeOrder;const U* hingeOffsets;U faceLevels,hingeLevels;};
#ifdef __CUDACC__
// Each precomputed level has disjoint writable vertices. Wider levels
// may span multiple fully resident blocks. Both launch paths execute a
// barrier after every level, including the membrane/hinge boundary.
template<class Group> __device__ void legacyLevels(Group group,Scene s,Vec* faces,double* hinges,LegacySchedule plan){
 U lane=group.thread_rank(),stride=group.size();
 for(U level=0;level<plan.faceLevels;level++){
   for(U j=plan.faceOffsets[level]+lane;j<plan.faceOffsets[level+1];j+=stride)legacyMembrane(s,plan.faceOrder[j],faces);
   group.sync();
 }
 for(U level=0;level<plan.hingeLevels;level++){
   for(U j=plan.hingeOffsets[level]+lane;j<plan.hingeOffsets[level+1];j+=stride)legacyHinge(s,plan.hingeOrder[j],hinges);
   group.sync();
 }
}
__global__ void kLegacyLayerSweep(Scene s,Vec* faces,double* hinges,LegacySchedule plan){
 legacyLevels(cooperative_groups::this_thread_block(),s,faces,hinges,plan);
}
__global__ void kLegacyGrid(Scene s,Vec* faces,double* hinges,LegacySchedule plan){
 legacyLevels(cooperative_groups::this_grid(),s,faces,hinges,plan);
}
__global__ void kLegacySweep(Scene s,Vec* faces,double* hinges,bool reverse){legacySweep(s,faces,hinges,reverse);}
#endif

// Conflict layers are a stable partial order of the ORIGINAL iteration:
// every pair sharing a mutable node keeps the original forward/reverse
// ordering. Only disjoint rows commute (each multiplier is row-private).
struct LegacyPlan {
 struct Direction {Buffer<U> faces,faceOffsets,hinges,hingeOffsets;U width=0;};
 Direction directions[2];bool ready=false;
 template<class Row> static void layer(const std::vector<Row>& rows,U n,U slots,bool reverse,std::vector<U>& order,std::vector<U>& offsets,U& width){
   std::vector<U> last(n,0),levels(rows.size());U count=0;
   for(U k=0;k<rows.size();k++){
     U i=reverse?U(rows.size()-1-k):k,level=1;
     for(U j=0;j<slots;j++)level=std::max(level,last[rows[i].idx[j]]+1);
     for(U j=0;j<slots;j++)last[rows[i].idx[j]]=level;
     levels[i]=level-1;count=std::max(count,level);
   }
   offsets.assign(size_t(count)+1,0);order.resize(rows.size());
   for(U l:levels)offsets[l+1]++;
   for(U i=0;i<count;i++){width=std::max(width,offsets[i+1]);offsets[i+1]+=offsets[i];}
   auto cursor=offsets;
   for(U k=0;k<rows.size();k++){U i=reverse?U(rows.size()-1-k):k;order[cursor[levels[i]]++]=i;}
   std::fill(last.begin(),last.end(),0);
   for(U k=0;k<rows.size();k++){
     U i=reverse?U(rows.size()-1-k):k,l=levels[i]+1;
     for(U j=0;j<slots;j++)require(last[rows[i].idx[j]]<l,"Legacy dependency order changed");
     for(U j=0;j<slots;j++)last[rows[i].idx[j]]=l;
   }
   // Independently verify exactly the dependency condition of every row;
   // no layer contains a shared mutable node.
   std::fill(last.begin(),last.end(),0);
   for(U l=0;l<count;l++)for(U k=offsets[l];k<offsets[l+1];k++){
     U i=order[k];for(U j=0;j<slots;j++)require(last[rows[i].idx[j]]<l+1,"Legacy conflict layer overlap");
     for(U j=0;j<slots;j++)last[rows[i].idx[j]]=l+1;
   }
 }
 void clear(){for(auto& d:directions){d.faces.release();d.faceOffsets.release();d.hinges.release();d.hingeOffsets.release();d.width=0;}ready=false;}
 void prepare(const std::vector<Face>& faces,const std::vector<Hinge>& hinges,U n){
   clear();
   try{
     auto put=[](auto& b,const auto& v){b.allocate(v.size());b.upload(v.data());};
     for(U r=0;r<2;r++){
       std::vector<U> f,fo,h,ho;auto& d=directions[r];
       layer(faces,n,3,bool(r),f,fo,d.width);layer(hinges,n,4,bool(r),h,ho,d.width);
       size_t bytes=(f.size()+fo.size()+h.size()+ho.size())*sizeof(U);if(bytes>budget-usedBytes){clear();return;}
       try{put(d.faces,f);put(d.faceOffsets,fo);put(d.hinges,h);put(d.hingeOffsets,ho);}catch(const std::exception&){clear();return;}
     }
     ready=true;
   }catch(const std::bad_alloc&){clear();}catch(const std::exception&){clear();throw;}
 }
 LegacySchedule schedule(bool reverse)const{
   const auto& d=directions[U(reverse)];return {d.faces.data,d.faceOffsets.data,d.hinges.data,d.hingeOffsets.data,U(d.faceOffsets.n-1),U(d.hingeOffsets.n-1)};
 }
};
