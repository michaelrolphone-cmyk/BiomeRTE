// The reported physical energy still uses the ordered binary64 sum. During
// backtracking only the Armijo predicate is observable. Enclose the *original*
// left fold, and use a parallel decision only if it is provably the same.
// Ordinary round-to-nearest IEEE addition, no fast math or reassociation.
struct EnergySum {
 double value,absolute;
 HD void add(double x){value+=x;absolute+=fabs(x);}
 HD void merge(EnergySum x){value+=x.value;absolute+=x.absolute;}
};
struct EnergyPair {
 EnergySum a,b;
 HD void merge(EnergyPair x){a.merge(x.a);b.merge(x.b);}
};
struct EnergyRange {
 double lo,hi;
 HD bool valid()const{return isFinite(lo)&&isFinite(hi)&&lo<=hi;}
};
HD static EnergyRange encloseSum(EnergySum sum,double count,double start=0){
 // At most n-1 nontrivial additions on any path in either tree. With
 // n <= 3*UINT32_MAX+1, gamma_n = n*u/(1-n*u) < 2*n*u, u=EPS/2.
 // Allow both trees, rounding of the absolute sum and the endpoints,
 // plus a full normal-minimum margin for subnormal results. The cap
 // rules out overflow even for the worst ordering of mixed signs.
 sum.add(start);
 if(!isFinite(sum.value)||!(sum.absolute<0x1p+1020))return {1,-1};
 if(!sum.absolute)return {0,0};
 const double err=(8*EPS*(count+2))*sum.absolute+0x1p-1022;
 return {sum.value-err,sum.value+err};
}
struct SearchRange {
 EnergyRange old,slope;
 bool ordered;
 HD bool certainStart()const{return old.valid()&&slope.valid()&&(slope.lo>0||slope.hi<=0);}
};
enum class Armijo {Ordered,Accept,Reject};
HD static Armijo checkArmijo(SearchRange prior,EnergyPair trial,double elements,double nodes,double dt2,double step){
 // The reference multiplies the ordered face/hinge sum by rounded
 // dt^2 *before* folding in the inertial terms. Compare endpoint images
 // through the same monotone operations, never rescale each term.
 const auto elastic=encloseSum(trial.a,elements);
 if(!elastic.valid()||!prior.certainStart()||!(dt2>=0)||!(step>0))return Armijo::Ordered;
 const auto lower=encloseSum(trial.b,nodes,elastic.lo*dt2);
 const auto upper=encloseSum(trial.b,nodes,elastic.hi*dt2);
 const double lo=prior.old.lo-step*prior.slope.hi*1e-4;
 const double hi=prior.old.hi-step*prior.slope.lo*1e-4;
 if(!lower.valid()||!upper.valid()||!isFinite(lo)||!isFinite(hi))return Armijo::Ordered;
 if(upper.hi<=lo)return Armijo::Accept;
 if(lower.lo>hi)return Armijo::Reject;
 return Armijo::Ordered;
}

#ifdef __CUDACC__
// Four complete warps per descent block, and one shared row per warp.
// Every thread participates, even when there are fewer rows than lanes.
__device__ static EnergyPair warpEnergies(EnergyPair v){
 for(U d=16;d;d/=2){
   v.a.value+=__shfl_down_sync(0xffffffffu,v.a.value,d);
   v.a.absolute+=__shfl_down_sync(0xffffffffu,v.a.absolute,d);
   v.b.value+=__shfl_down_sync(0xffffffffu,v.b.value,d);
   v.b.absolute+=__shfl_down_sync(0xffffffffu,v.b.absolute,d);
 }
 return v;
}
__device__ static EnergyPair blockEnergies(EnergyPair v){
 __shared__ EnergyPair parts[4];
 U lane=threadIdx.x;
 v=warpEnergies(v);
 if(!(lane%32))parts[lane/32]=v;
 __syncthreads();
 if(lane<32)v=warpEnergies(lane<4?parts[lane]:EnergyPair{});
 return v;
}
__device__ static void publishEnergies(Scene s,EnergyPair v){
 v=blockEnergies(v);
 if(!threadIdx.x){
   // The node gather has consumed all gradients. Reuse their dead
   // storage until the next gradient pass. Launch is capped at f blocks.
   Vec* row=s.fw[blockIdx.x].first;
   row[0]={v.a.value,v.a.absolute,v.b.value};row[1].x=v.b.absolute;
 }
}
__device__ static EnergyPair collectEnergies(Scene s){
 EnergyPair v{};
 for(U i=threadIdx.x;i<gridDim.x;i+=blockDim.x){
   const Vec* row=s.fw[i].first;
   v.merge({{row[0].x,row[0].y},{row[0].z,row[1].x}});
 }
 return blockEnergies(v);
}
__device__ static SearchRange beginParallel(Scene s){
 const auto v=collectEnergies(s);
 SearchRange prior{};
 if(!threadIdx.x)prior={encloseSum(v.a,double(s.n)+s.f+s.h),encloseSum(v.b,s.n),false};
 if(__syncthreads_or(!threadIdx.x&&!prior.certainStart())){
   if(!threadIdx.x&&measureOrdered)orderedCounters[12]++;
   startBlock(s);
   if(!threadIdx.x){
     const auto& c=*s.control;
     prior={{c.oldEnergy,c.oldEnergy},{c.slope,c.slope},true};
   }
 }else if(!threadIdx.x)startSearch(*s.control,v.a.value,v.b.value);
 return prior;
}
__device__ static void acceptParallel(Scene s,SearchRange& prior){
 const auto v=collectEnergies(s);Control& c=*s.control;
 Armijo decision=Armijo::Ordered;
 if(!threadIdx.x)decision=checkArmijo(prior,v,double(s.f)+s.h,s.n,s.dt*s.dt,c.step);
 if(__syncthreads_or(!threadIdx.x&&decision==Armijo::Ordered)){
   if(!threadIdx.x&&measureOrdered)orderedCounters[13]++;
   // Trial evaluation has overwritten the energies. Its gradient-free
   // path leaves the original values saved in the dead diagonal slots.
   if(__syncthreads_or(!threadIdx.x&&!prior.ordered)){
     double e=orderedTerms<Term::Inertia>(s,s.n,0);
     e=orderedTerms<Term::SavedFace>(s,s.f,e);
     e=orderedTerms<Term::SavedHinge>(s,s.h,e);
     double slope=orderedTerms<Term::Slope>(s,s.n,0);
     if(!threadIdx.x){c.oldEnergy=e;c.slope=slope;prior={{e,e},{slope,slope},true};}
   }
   acceptBlock(s);
 }else{
   // Scratch objective only. kFinal recomputes the exact ordered value
   // before any outer work test, checkpoint, or accepted-state receipt.
   decideBlock(s,v.a.value*(s.dt*s.dt)+v.b.value);
 }
}
#endif
