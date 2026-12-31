// Dense visible material is not a second free physical mesh. Its exact
// source-chart interpolation (including tangent-frame detail and welded
// duplicate witnesses) drives the original per-face relaxation law.
struct FineBind {U coarse[3],dense;double weight[3],detail[3];};
static_assert(sizeof(FineBind)==64);
struct FineLaw {double fraction,time;U softening,reserved;};
static_assert(sizeof(FineLaw)==24);
struct FineScene {
 const Vec* coarse;Vec* draw,*p;const FineBind* bindings;const U* first;
 const Face* faces;const FineLaw* laws;double* q;
 U bindingsN,n,f;double seconds;U* invalid;
};
HD static void drawFine(FineScene s,U i){
 const FineBind& r=s.bindings[i];Vec a=s.coarse[r.coarse[0]],b=s.coarse[r.coarse[1]],c=s.coarse[r.coarse[2]],e=b-a,v=c-a;
 Vec point=a*r.weight[0]+b*r.weight[1]+c*r.weight[2];
 point+=e*r.detail[0];point+=v*r.detail[1];point+=unit(e.cross(v))*r.detail[2];s.draw[i]=point;
}
HD static void gatherFine(FineScene s,U i){s.p[i]=s.draw[s.first[i]];}
HD static bool invalidFineBinding(FineScene s,U i){
 return (s.draw[i]-s.p[s.bindings[i].dense]).sq()>1e-20;
}
HD static void checkFine(FineScene s){
 for(U i=0;i<s.bindingsN;i++)if(invalidFineBinding(s,i)){*s.invalid=1;return;}
}
HD static void relaxFine(FineScene s,U i){
 const Face& face=s.faces[i];const FineLaw& law=s.laws[face.mat];FaceWork work{};
 if(!frame(face,s.p,work)){
#ifdef __CUDA_ARCH__
   atomicExch(s.invalid,1);
#else
   *s.invalid=1;
#endif
   return;
 }
 double alpha=law.fraction?-expm1(-s.seconds/law.time):0,*q=s.q+3*i;
 for(U j=0;j<3;j++)if(alpha)q[j]+=alpha*(work.e[j]-q[j]);
 if(law.softening)for(U j=0;j<2;j++)q[j]=work.e[j]<=1e-12?0:maxd(q[j],work.e[j]);
}
#ifdef __CUDACC__
__global__ void kFineDraw(FineScene s){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<s.bindingsN)drawFine(s,i);}
__global__ void kFineGather(FineScene s){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<s.n)gatherFine(s,i);}
__global__ void kFineCheck(FineScene s){
 U i=blockIdx.x*blockDim.x+threadIdx.x;
 if(i<s.bindingsN&&invalidFineBinding(s,i))atomicExch(s.invalid,1u);
}
__global__ void kFineRelax(FineScene s){U i=blockIdx.x*blockDim.x+threadIdx.x;if(i<s.f)relaxFine(s,i);}
#endif
struct FineHistory {
 Buffer<FineBind> bindings;Buffer<U> first;Buffer<Vec> positions,draw;
 Buffer<Face> faces;Buffer<FineLaw> laws;Buffer<double> initial,candidate,outerAccepted;
 Buffer<U> invalid;
 std::unordered_map<U,std::unique_ptr<Buffer<double>>> snapshots;
 // Keep at most one already-admitted, retired allocation for the next
 // commit. A live base or retained history token is never a spare.
 std::unique_ptr<Buffer<double>> spare;
 void retire(std::unique_ptr<Buffer<double>>& row,size_t count){
   if(!spare&&row->n==count)spare=std::move(row);
 }
 U token=0,base=0;bool active=false,valid=false,outerActive=false;
 void prepare(Header h,U coarseCount){
   active=h.passes!=0;valid=false;outerActive=false;token=0;if(!active)return;
   U mode=h.passes;require(mode<=3,"Invalid fine history mode");
   auto row=readArray<U>(3);token=row[0];base=row[1];require(row[2]<=budget/sizeof(U),"Invalid fine checkpoint retention");auto keep=readArray<U>(row[2]);
   require(token>0&&h.f&&h.h&&h.materials&&h.incidents&&h.f<=UINT32_MAX/3&&size_t(h.f)<=budget/(3*sizeof(double))&&
     size_t(h.h)<=budget/sizeof(Vec)&&size_t(h.incidents)<=budget/sizeof(FineBind)&&size_t(h.materials)<=budget/sizeof(FineLaw),"Invalid fine history geometry");
   if(mode!=1)require(faces.n==h.f&&positions.n==h.h&&bindings.n==h.incidents&&laws.n==h.materials,"Fine history topology differs");
   auto put=[](auto& b,const auto& v){if(b.n!=v.size())b.allocate(v.size());b.upload(v.data());};
   if(mode==1||mode==3){
     require(!base,"Fine initial checkpoint requires original history");
     if(spare&&spare->n!=size_t(h.f)*3)spare.reset();
     for(auto& entry:snapshots)retire(entry.second,size_t(h.f)*3);
     snapshots.clear();
     auto q=readArray<double>(size_t(h.f)*3);for(double v:q)require(isFinite(v),"Nonfinite fine history");
     put(initial,q);if(candidate.n!=q.size())candidate.allocate(q.size());
   }
   if(mode==1){
     auto bind=readArray<FineBind>(h.incidents);auto f=readArray<Face>(h.f);auto law=readArray<FineLaw>(h.materials);
     std::vector<U> source(h.h,UINT32_MAX);
     for(U i=0;i<h.incidents;i++){
       const auto& r=bind[i];require(r.dense<h.h,"Invalid dense material address");
       if(source[r.dense]==UINT32_MAX)source[r.dense]=i;
       for(U j=0;j<3;j++)require(r.coarse[j]<coarseCount&&isFinite(r.weight[j])&&isFinite(r.detail[j]),"Invalid dense binding");
     }
     for(U i:source)require(i!=UINT32_MAX,"Incomplete dense material binding");
     for(const auto& t:f){require(t.mat<h.materials&&isFinite(t.area)&&t.area>0,"Invalid fine face");for(U j=0;j<3;j++)require(t.idx[j]<h.h&&isFinite(t.u[j])&&isFinite(t.v[j]),"Invalid fine face address");}
     for(const auto& l:law)require(l.softening<=1&&l.fraction>=0&&l.fraction<=1&&isFinite(l.time)&&l.time>0,"Invalid fine material law");
     put(bindings,bind);put(faces,f);put(laws,law);put(first,source);
     positions.allocate(h.h);draw.allocate(h.incidents);if(!invalid.n)invalid.allocate(1);
   }
   // Only checkpoints owned by still-retained accepted substeps may
   // survive. This never erases a checkpoint still named by the caller.
   for(auto it=snapshots.begin();it!=snapshots.end();){
     if(it->first!=base&&std::find(keep.begin(),keep.end(),it->first)==keep.end()){
       retire(it->second,candidate.n);it=snapshots.erase(it);
     }else ++it;
   }
   if(!base){candidate.copy(initial);valid=true;}
   else if(auto it=snapshots.find(base);it!=snapshots.end()){candidate.copy(*it->second);valid=true;}
   // If an exact checkpoint was unavailable, report no fine proof. The
   // existing host accepted-substep reconstruction remains authoritative.
 }
 bool beginOuter(){
   outerActive=active&&valid;
   if(!active)return true;
   if(!outerActive)return false;
   if(outerAccepted.n!=candidate.n){
     if(candidate.n>(budget-usedBytes)/sizeof(double)){outerActive=false;return false;}
     try{outerAccepted.allocate(candidate.n);}catch(const std::exception&){outerActive=false;return false;}
   }
   outerAccepted.copy(candidate);return true;
 }
 void trialOuter(){if(outerActive){candidate.copy(outerAccepted);valid=true;}}
 bool acceptOuter(){return !outerActive||receipt()!=0;}
 void candidateOuter(){if(outerActive){candidate.exchange(outerAccepted);valid=true;}}
 void finishOuter(bool accepted){if(outerActive&&!accepted)valid=false;outerActive=false;}
 void evolve(Scene coarse){
   if(!active||!valid)return;
   FineScene s{coarse.p,draw.data,positions.data,bindings.data,first.data,faces.data,laws.data,candidate.data,
     U(bindings.n),U(positions.n),U(faces.n),coarse.dt,invalid.data};
#ifdef __CUDACC__
   check(cudaMemsetAsync(invalid.data,0,sizeof(U),stream));
   kFineDraw<<<(s.bindingsN+127)/128,128,0,stream>>>(s);kFineGather<<<(s.n+127)/128,128,0,stream>>>(s);
   kFineCheck<<<(s.bindingsN-1)/128+1,128,0,stream>>>(s);kFineRelax<<<(s.f+127)/128,128,0,stream>>>(s);
#elif defined(BIOME_METAL)
   metalRuntime().fine(s);
#else
   *invalid.data=0;
   for(U i=0;i<s.bindingsN;i++)drawFine(s,i);for(U i=0;i<s.n;i++)gatherFine(s,i);
   checkFine(s);for(U i=0;i<s.f;i++)relaxFine(s,i);
#endif
 }
 U receipt(){
   if(!active||!valid)return 0;
   U bad=0;invalid.download(&bad);valid=bad==0;return valid?token:0;
 }
 void commit(){
   if(!active||!valid)return;
   if(outerActive){outerAccepted.exchange(candidate);return;}
   // A physical trial remains usable if the additional fine checkpoint
   // cannot be retained inside the actual allocated-memory admission.
   if(!spare&&candidate.n>(budget-usedBytes)/sizeof(double))return;
   try{
     auto q=spare?std::move(spare):std::make_unique<Buffer<double>>();
     q->allocate(candidate.n);q->exchange(candidate);snapshots[token]=std::move(q);
   }catch(const std::exception&){/* no false proof on next base */}
 }
 void read(U requested,bool pending){
   Buffer<double>* q=nullptr;
   if(pending&&active&&valid&&token==requested)q=&candidate;
   else if(auto it=snapshots.find(requested);it!=snapshots.end())q=it->second.get();
   U len=q?U(q->n):0;emit(&len,1);
   if(q){auto& out=staging.q;out.resize(q->n);q->download(out.data());emit(out.data(),out.size());}
   flushOutput();
 }
};
