// Differential constraint order test. Compile with nvcc -x cu --fmad=false
// to run the real CUDA kernels, or C++17 for the portable ordering proof.
#define BIOME_LINK_LAYER_REFERENCE
#define main solverMain
#include "../native/textile_gpu/solver.cpp"
#undef main
#include <cassert>

#ifndef __CUDACC__
static void layered(Scene scene,std::vector<Attachment>& rows,SampleTable samples){
 bool parallel=false;
 for(size_t base=0;base<rows.size();base+=32){
   U count=U(std::min(size_t(32),rows.size()-base)),owners[256]{},pending=0;
   for(U j=0;j<count;j++){
     pending|=1u<<j;
     linkDependencies<true>(rows[base+j],samples,1u<<j,owners);
   }
   for(U j=0;j<count;j++){
     auto& a=rows[base+j];
     setLinkDeps(a,linkDependencies<false>(a,samples,1u<<j,owners));
   }
   while(pending){
     U done=0;
     // Deliberately reverse the original order inside every wave.
     for(U j=count;j--;){
       auto& a=rows[base+j];
       if((pending&(1u<<j))&&!(getLinkDeps(a)&pending)){
         projectLinks(scene,&a,1,samples);done|=1u<<j;
       }
     }
     assert(done);parallel|=(done&(done-1))!=0;
     pending&=~done;
   }
 }
 assert(parallel);
}
#endif

int main(){
 constexpr U n=553,count=139;
 std::vector<Vec> points(n),grad,otherGrad;
 std::vector<double> inv(n);
 for(U i=0;i<n;i++){
   points[i]={.012*double(i%7),.011*double((i/7)%3),.0025*double(i%11)};
   inv[i]=(i%17)?10.:0.;
 }
 std::vector<Attachment> rows(count);
 std::vector<MaterialSample> samples;
 std::vector<DrivenInput> drives;
 std::vector<U> nodes;
 for(U i=0;i<count;i++){
   auto& a=rows[i];a.stiffness=71.;a.capacity=50.;a.slack=.0001;
   a.goal={.04,.02,.01};a.first=2;a.weight[0]=.25;a.weight[1]=.75;
   U v=i%29;
   a.index[0]=v;a.index[1]=v+1;
   if(i%4){
     a.second=1;a.index[4]=v+256;a.weight[4]=1.;
   }else drives.push_back({i,0,a.goal,{.04,.03,.012}});
   if(i%5==1||i%5==3){
     // Each sampled endpoint reuses three gradient slots across two
     // faces. Distinct endpoints share physical vertices, not slots.
     U offset=i%5==1?4:0;
     (offset?a.second:a.first)=5;
     U k=U(samples.size()),j=U(nodes.size());
     U corners[]={v,v+8,v+3};
     nodes.insert(nodes.end(),corners,corners+3);
     for(int m=0;m<2;m++)samples.push_back({{v,v+8,v+3},{j,j+1,j+2},{.2,.3,.5},{.01,.02,.0003},.5});
     a.index[offset]=k;a.index[offset+1]=k+2;a.index[offset+2]=j;a.index[offset+3]=j+3;
     if(offset&&drives.size()&&drives.back().index==i)drives.pop_back();
   }
 }
 grad.resize(nodes.size());otherGrad.resize(nodes.size());
 auto expected=points;auto reference=rows;
 SampleTable t{samples.data(),nodes.data(),grad.data()};
 Scene s{};s.p=expected.data();s.inv=inv.data();s.n=n;s.dt=1./240;
 auto work=updateDriven(s,reference.data(),drives.data(),U(drives.size()),t,0.,.5);
 for(U i=0;i<4;i++)projectLinks(s,reference.data(),count,t);
 double energy=linkPotential(s,reference.data(),count,t);
 assert(energy>0&&isFinite(energy)&&std::memcmp(expected.data(),points.data(),n*sizeof(Vec)));
 double actualEnergy=0;DrivenWork actualWork{};
#ifdef __CUDACC__
 BackgroundStream background;
 Buffer<Vec> p,g;Buffer<double> mass,out;Buffer<Attachment> a;Buffer<MaterialSample> m;
 Buffer<DrivenInput> drive;Buffer<DrivenWork> result;Buffer<U> ids;
 auto put=[](auto& b,auto& source){b.allocate(source.size());b.upload(source.data());return b.data;};
 s.p=put(p,points);s.inv=put(mass,inv);put(a,rows);put(drive,drives);
 t={put(m,samples),put(ids,nodes),put(g,otherGrad)};
 result.allocate(1);out.allocate(1);
 kLinkPlan<<<(count+31)/32,32,0,stream>>>(a.data,count,t);
 kDriven<<<1,128,0,stream>>>(s,a.data,drive.data,U(drives.size()),t,0.,.5,result.data);
 for(U i=0;i<4;i++)kLinks<<<1,32,0,stream>>>(s,a.data,count,t);
 kLinkPotential<<<1,128,0,stream>>>(s,a.data,count,t,out.data);
 check(cudaGetLastError());p.download(points.data());a.download(rows.data());
 result.download(&actualWork);out.download(&actualEnergy);
#else
 t.grad=otherGrad.data();s.p=points.data();
 actualWork=updateDriven(s,rows.data(),drives.data(),U(drives.size()),t,0.,.5);
 for(U i=0;i<4;i++)layered(s,rows,t);
 actualEnergy=linkPotential(s,rows.data(),count,t);
#endif
 assert(actualEnergy==energy&&actualWork.positive==work.positive&&actualWork.signedWork==work.signedWork);
 assert(!std::memcmp(expected.data(),points.data(),n*sizeof(Vec)));
 for(U i=0;i<count;i++)assert(rows[i].lambda==reference[i].lambda);
}
