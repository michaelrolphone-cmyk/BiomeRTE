// Differential contact replay. Vary endpoints across iterations, move a
// distant patch across the hierarchy and change accepted starts in place.
// No draw, material acceptance or room clock is implied by this fixture.
#define SKIN_GRID_LIBRARY
#include "skin-lod-sweep.cpp"
#include <iomanip>
#include <iostream>

int main(int argc,char** argv){
 hostProfile=true;
 const U side=argc>1?std::stoul(argv[1]):48;
 Grid body(side,true,false),patch(12,false,false);
 Worker w;
 setup(w,patch,body);
 for(auto& v:patch.previous)v.z=-.0015;
 w.prev.upload(patch.previous.data());
 std::cout<<std::setprecision(17);
 for(U window=0;window<7;window++){
   const double from=.125+window*.015625;
   require(w.updateOuterSkin(from,from+.5),"missing articulated sweep");
   skinCounters={};skinLod={};allocationCount=allocatedBytes=0;
   double wall=0;
   for(U pass=0;pass<18;pass++){
     if(pass==15)w.radius*=.8;
     for(U i=0;i<w.init.n;i++){
       Vec end=patch.p[i];
       end.z=-.0014+.00015*std::sin(pass*.4+i);
       if(pass>=5&&pass<=9&&i%77==0)end.x+=.014;
       if(pass==13&&i%29==0)w.prev.data[i].z+=.0004;
       w.p.data[i]=end;
     }
     *w.skinStats.data={};std::fill_n(w.skinRanks.data,w.init.n,UINT32_MAX);
     const auto start=HostScope::Clock::now();
     w.solveSkin(1./120);
     wall+=skinNs(start)/1.e6;
     // Compare the complete binary64 state, including sparse first-touch ranks.
     auto& row=*w.skinStats.data;
     std::fwrite(&row.force,sizeof(double),1,stdout);
     std::fwrite(&row.work,sizeof(double),1,stdout);
     std::fwrite(&row.signedWork,sizeof(double),1,stdout);
     std::fwrite(&row.sequence,sizeof(U),1,stdout);
     std::fwrite(w.skinRanks.data,sizeof(U),w.init.n,stdout);
     std::fwrite(w.p.data,sizeof(Vec),w.init.n,stdout);
   }
   auto& c=skinCounters;
   std::cerr<<"{\"wallMs\":"<<wall<<",\"sweeps\":"<<skinLod.sweeps
      <<",\"allocations\":"<<allocationCount<<",\"allocatedBytes\":"<<allocatedBytes
      <<",\"refitMs\":"<<c.refitNs/1.e6<<",\"searchMs\":"<<c.searchNs/1.e6
      <<",\"projectMs\":"<<c.projectNs/1.e6<<",\"queries\":"<<c.queries
      <<",\"hits\":"<<c.hits<<",\"visits\":"<<c.visits<<",\"pairs\":"<<c.pairs
      <<",\"reverse\":"<<c.reverse<<",\"edges\":"<<c.edges
      <<",\"contacts\":"<<c.contacts<<",\"witnessHits\":"<<c.reused
      <<",\"fallbacks\":"<<c.fallbacks<<"}\n";
 }
}
