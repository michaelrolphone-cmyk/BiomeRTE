
// Portable proof of the exact ordered candidate no-effect filter used by CUDA.
#define main room_native_solver_main
#include "../native/textile_gpu/solver.cpp"
#undef main
#include <random>
#include <cassert>
#include <cstring>
int main(){
 std::mt19937_64 rng(912884);std::uniform_real_distribution<double> rand(-1,1);
 U skipped=0,reprobed=0,hits=0;
 for(U run=0;run<120;run++){
   constexpr U n=48,count=240;
   Vec x[n],y[n],prev[n];double inv[n];
   ContactPair pairs[count];ContactStats rows[count]{};U dirty[n]{};
   for(U i=0;i<n;i++){
     // Separated islands plus densely overlapping local material.
     double z=(i/12)*3.;x[i]={rand(rng)*.08,rand(rng)*.08,z+rand(rng)*.08};prev[i]=x[i]+Vec{rand(rng)*.035,rand(rng)*.035,rand(rng)*.035};y[i]=x[i];inv[i]=i%7?1.:0.;
   }
   ContactStats serial{};ContactScene c{};c.p=x;c.prev=prev;c.inv=inv;c.n=n;c.radius=.025;c.muS=.3;c.muK=.2;c.dt=1./240;c.report=&serial;
   OrderedBatch w{};w.a=c;w.selfPairs=pairs;w.rows=rows;w.last=dirty;
   for(U i=0;i<count;i++){
     U group=rng()%4;auto& q=pairs[i];q.split=(i%2)+1;
     for(U j=0;j<4;j++){bool duplicate;do{q.ids[j]=(i%3?group*12+rng()%12:rng()%n);duplicate=false;for(U k=0;k<j;k++)duplicate|=q.ids[k]==q.ids[j];}while(duplicate);}
     rows[i].edgeEdge=possibleImpact(c,q);hits+=rows[i].edgeEdge;
   }
   ContactStats oracle[count];std::memcpy(oracle,rows,sizeof(rows));
   w.rows=oracle;selfReachability(w,count);
   w.rows=rows;std::fill(dirty,dirty+n,UINT32_MAX);
   U order[count];for(U i=0;i<count;i++)order[i]=i;
   bool changed;U waves=0;
   do{changed=false;std::shuffle(order,order+count,rng);for(U i:order)changed=selfPropagate(w,i)||changed;waves++;assert(waves<=count+1);}while(changed);
   for(U i=0;i<count;i++){selfClassify(w,i);assert(rows[i].workBoundJ==oracle[i].workBoundJ);skipped+=!rows[i].workBoundJ;}
   for(U i=0;i<count;i++)narrowContact(c,pairs[i].ids,pairs[i].split);
   w.a.p=y;std::fill(dirty,dirty+n,0);
   ContactStats filtered{};
   for(U i=0;i<count;i++){
     bool initiallyHit=rows[i].edgeEdge;
     if(rows[i].workBoundJ)orderedProject(w,i);
     reprobed+=!initiallyHit&&rows[i].signedWorkJ!=0;
     filtered.vertexFace+=rows[i].vertexFace;filtered.edgeEdge+=rows[i].edgeEdge;filtered.uncertain+=rows[i].uncertain;
     filtered.normalImpulseNs+=rows[i].normalImpulseNs;filtered.maxCorrectionM=maxd(filtered.maxCorrectionM,rows[i].maxCorrectionM);
   }
   assert(!std::memcmp(x,y,sizeof(x)));
   assert(serial.vertexFace==filtered.vertexFace&&serial.edgeEdge==filtered.edgeEdge&&serial.uncertain==filtered.uncertain);
   assert(serial.normalImpulseNs==filtered.normalImpulseNs&&serial.maxCorrectionM==filtered.maxCorrectionM);
 }
 assert(skipped&&reprobed&&hits);
 printf("28800 exact candidate projections, %u proof skips, %u live re-probes, %u initial hits\n",skipped,reprobed,hits);
}
