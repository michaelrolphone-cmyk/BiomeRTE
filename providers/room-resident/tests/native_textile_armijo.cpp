// Standalone CPU differential test for the same bounds used by kDescent.
// This checks numerical decisions only, not CUDA execution or throughput.
#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdio>
#include <limits>
#include <numeric>
#include <random>
#include <vector>
#define HD
constexpr double EPS=std::numeric_limits<double>::epsilon();
static bool isFinite(double x){return std::isfinite(x);}
#include "../native/textile_gpu/energy_parallel.hpp"

using Rows=std::vector<double>;
static double ordered(const Rows& a,double start=0){return std::accumulate(a.begin(),a.end(),start);}
static EnergySum tree(const Rows& a,unsigned lanes){
 std::vector<EnergySum> parts(lanes);
 for(size_t i=0;i<a.size();i++)parts[i%lanes].add(a[i]);
 for(unsigned d=lanes/2;d;d/=2)for(unsigned i=0;i<d;i++)parts[i].merge(parts[i+d]);
 return parts.front();
}
int main(){
 constexpr double inf=std::numeric_limits<double>::infinity();
 const SearchRange unit{{1,1},{1,1},true};
 const double boundary=1-.4*1e-4;
 for(double x:{boundary,std::nextafter(boundary,0.),std::nextafter(boundary,inf),inf,-inf,NAN+0.,0x1p+1020}){
   EnergyPair trial{};trial.a.add(x);
   assert(checkArmijo(unit,trial,1,0,1,.4)==Armijo::Ordered);
 }
 assert(checkArmijo(unit,{},0,0,1,.4)==Armijo::Accept);
 assert(checkArmijo(unit,{{2,2},{}},1,0,1,.4)==Armijo::Reject);
 assert(checkArmijo(unit,{{1,1},{}},1,0,inf,.4)==Armijo::Ordered);
 // A naive tree makes the opposite decision from the ordered fold.
 Rows tricky{0x1p+54,-0x1p+54,1,0};
 assert(ordered(tricky)==1&&tree(tricky,4).value==0);
 assert(checkArmijo(unit,{tree(tricky,4),{}},4,0,1,.4)==Armijo::Ordered);
 assert(!(SearchRange{{1,1},encloseSum(tree(tricky,4),4),false}).certainStart());
 assert((SearchRange{{1,1},encloseSum({},1000),false}).certainStart());
 // Preserve the residual when an inertial term hits a subnormal boundary.
 double tiny=std::numeric_limits<double>::denorm_min();
 assert(checkArmijo({{tiny,tiny},{tiny,tiny},true},{{tiny,tiny},{}},1,1,1,.4)==Armijo::Ordered);
 std::mt19937 rng(9843);
 size_t accept=0,reject=0,orderedFallback=0;
 for(int run=0;run<10000;run++){
   unsigned n=1+rng()%513,m=1+rng()%777,lanes=1u<<(rng()%9);
   auto sample=[&](){return std::ldexp((double(rng())/rng.max()-.5),int(rng()%70)-35);};
   Rows old(n+m),slope(n),elastic(m),inertia(n);
   for(double& x:old)x=sample();
   for(double& x:slope)x=std::abs(sample());
   for(double& x:elastic)x=sample();
   for(double& x:inertia)x=std::abs(sample());
   double dt=std::ldexp(.01,int(rng()%26)-12),dt2=dt*dt;
   double step=std::ldexp(.4,-int(rng()%50));
   double threshold=ordered(old)-step*ordered(slope)*1e-4;
   // Force cancellation in the last row on some trials to exercise
   // ambiguity after scaling the elastic objective and adding inertia.
   if(run%3==0)inertia.back()=threshold-ordered(inertia,ordered(elastic)*dt2);
   double cost=ordered(inertia,ordered(elastic)*dt2);
   auto a=tree(old,lanes),b=tree(slope,lanes);
   SearchRange range{encloseSum(a,n+m),encloseSum(b,n),false};
   assert(range.old.lo<=ordered(old)&&ordered(old)<=range.old.hi);
   assert(range.slope.lo<=ordered(slope)&&ordered(slope)<=range.slope.hi);
   if(!range.certainStart()){orderedFallback++;continue;}
   assert((b.value>0)==(ordered(slope)>0));
   EnergyPair trial{tree(elastic,lanes),tree(inertia,lanes)};
   Armijo decision=checkArmijo(range,trial,m,n,dt2,step);
   if(decision==Armijo::Ordered){orderedFallback++;continue;}
   bool fast=trial.a.value*dt2+trial.b.value<=a.value-step*b.value*1e-4;
   assert(fast==(decision==Armijo::Accept));
   assert(fast==(cost<=threshold));
   if(fast)accept++;else reject++;
 }
 assert(accept&&reject&&orderedFallback);
 std::printf("10,000 Armijo comparisons: %zu certified accepts, %zu certified rejects, %zu ordered fallbacks\n",accept,reject,orderedFallback);
}
