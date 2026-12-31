// Prove the CPU stable sort emits the exact previous device-rank policy,
// including ties, irregular balanced trees, moving triangle/edge bounds.
#define main roomWorkerMain
#include "../native/textile_gpu/solver.cpp"
#undef main
static void reference(SkinTreeBuild& tree,const Vec* p,const Vec* prev,const U* faces,const EdgeIds* edges,bool face,U n){
 tree.configure(n);U* order=tree.first.data,*scratch=tree.second.data;
 for(U i=0;i<n;i++){tree.primitive.data[i]=skinPrimitive(p,prev,faces,edges,face,i);order[i]=i;}
 for(auto level:tree.levels){
   auto*g=tree.branches.data+level.offset;
   for(U i=0;i<level.count;i++)skinBranchAxis(g[i],order,tree.primitive.data);
   for(U width=1;width<level.width;width*=2){
     for(U i=0;i<n;i++)skinMergeRank(g,level.count,tree.primitive.data,order,scratch,n,width,i);
     std::swap(order,scratch);
   }
   U fault=0;for(U i=0;i<n;i++)skinProveOrder(g,level.count,tree.primitive.data,order,n,i,&fault);
   require(!fault,"Reference ordering fault");
 }
 for(U i=0;i<tree.nodes.n;i++)skinLeaf(tree.nodes.data[i],order,faces,edges,face);
}
int main(){
 unsigned tested=0;
 for(U n:{1u,2u,3u,7u,16u,31u,65u,129u,513u,2047u}){
   std::vector<Vec> p(3*n),prev(3*n);std::vector<U> faces(3*n);std::vector<EdgeIds> edges(n);SkinTreeBuild fast,slow;
   for(U i=0;i<n;i++){edges[i]={i*3,i*3+1};for(U j=0;j<3;j++)faces[i*3+j]=i*3+j;}
   for(U motion=0;motion<10;motion++){
     for(U i=0;i<n;i++)for(U j=0;j<3;j++){
       U k=i*3+j;
       // deliberately duplicated centres/ties, changing longest axis and
       // direction, signed zero, nonuniform geometry and exact re-use of allocation
       p[k]={double((i*17+motion*13)%23)/8+double(j)/32,
         double((i*7+motion*3)%11)/4,double((i*3+motion*5)%19)/16};
       prev[k]=p[k]+Vec{double((i+motion)%4)/32,-double((i+motion)%3)/64,0.0};
       if(motion>=5){
         // All exact centres on one or more axes, with different box widths.
         // Axis ties must inherit the preceding stable sort, not original IDs.
         const double width=double((i*5+motion)%17+1)/32;
         double x=motion==5||motion==8?0.0:double(i%3);
         double y=motion==6||motion==8?0.0:double(i%2);
         double z=motion>=7?0.0:double(i%4);
         if(motion==9)x=y=z=0.0;
         p[k]={x+width,y+width,z+width};
         prev[k]={x-width,y-width,z-width};
       }
     }
     for(bool face:{false,true}){
       require(fast.build(p.data(),prev.data(),faces.data(),edges.data(),face,n),"Optimized ordering fault");
       reference(slow,p.data(),prev.data(),faces.data(),edges.data(),face,n);
       require(fast.nodes.n==slow.nodes.n&&fast.depth==slow.depth,"Tree topology changed");
       for(U i=0;i<fast.nodes.n;i++){
         const auto&a=fast.nodes.data[i];const auto&b=slow.nodes.data[i];
         require(a.size==b.size&&a.next==b.next&&a.order==b.order&&a.depth==b.depth&&a.leaf==b.leaf
           &&a.ids[0]==b.ids[0]&&a.ids[1]==b.ids[1]&&a.ids[2]==b.ids[2],"Leaf/order changed");
       }
       for(U i=0;i<fast.branches.n;i++)require(fast.branches.data[i].axis==slow.branches.data[i].axis,"Branch axis changed");
       tested++;
     }
   }
 }
 // Explicit inherited-order witness: authored B(id0),A(id1),C,D.
 // The root splits on X and sorts A before B. Child's Y centres tie,
 // and it must retain A,B rather than fall back to authored B,A.
 Vec p[]={{2,-2,0},{2,2,0},{1,-2,0},{1,2,0},{10,0,0},{10,0,0},{11,0,0},{11,0,0}};
 EdgeIds e[]={{0,1},{2,3},{4,5},{6,7}};SkinTreeBuild fast,slow;
 require(fast.build(p,p,nullptr,e,false,4),"Inherited tie build failed");
 reference(slow,p,p,nullptr,e,false,4);
 require(fast.branches.data[0].axis==0&&fast.branches.data[1].axis==1,"Inherited tie witness not exercised");
 require(fast.nodes.data[2].ids[0]==2&&fast.nodes.data[3].ids[0]==0,"Stable parent A,B order was lost");
 require(slow.nodes.data[2].ids[0]==2&&slow.nodes.data[3].ids[0]==0,"Reference parent order mismatch");
 std::printf("Exact rank-equivalent skin trees: %u; explicit inherited tie passed\n",tested);
}
