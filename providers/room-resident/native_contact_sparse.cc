// Mac native numerical linear solver. The protocol carries only the
// exact lower triangle and RHS of a numerical matrix; no pose, image,
// command, filename or external connection is accepted.
#include <Accelerate/Accelerate.h>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <vector>
using Clock=std::chrono::steady_clock;
static double ms(Clock::time_point t){return std::chrono::duration<double,std::milli>(Clock::now()-t).count();}
template<class T> static bool readOne(T &v){return fread(&v,sizeof(v),1,stdin)==1;}
template<class T> static bool writeOne(const T &v){return fwrite(&v,sizeof(v),1,stdout)==1;}
static bool response(uint32_t n,int32_t status,uint32_t reused,uint32_t reserved,double setup,double factor,double solve,double residual,const std::vector<double>&x){
 if(!writeOne(n)||!writeOne(status)||!writeOne(reused)||!writeOne(reserved)||!writeOne(setup)||!writeOne(factor)||!writeOne(solve)||!writeOne(residual))return false;
 if(status==0&&fwrite(x.data(),sizeof(double),x.size(),stdout)!=x.size())return false;
 return fflush(stdout)==0;
}
int main(){
 SparseOpaqueFactorization_Double factorization{};bool factorReady=false;
 std::vector<int> oldRows,oldCols;uint32_t oldN=0;
 for(;;){
   uint32_t n=0,k=0;if(!readOne(n)){if(feof(stdin))break;return 2;}if(!readOne(k))return 2;
   const bool batch=(n&0x80000000u)!=0;n&=0x7fffffffu;uint32_t nrhs=1;if(batch&&!readOne(nrhs))return 2;
   if(!nrhs||!n||n>std::numeric_limits<int>::max()||uint64_t(k)>uint64_t(n)*(n+1)/2)return 3;
   std::vector<int> rows(k),cols(k);if(uint64_t(n)*nrhs>std::numeric_limits<size_t>::max()/sizeof(double))return 3;
   const size_t count=size_t(n)*nrhs;
   std::vector<double> val(k),rhs(count),solution(count),check(n);bool valid=true;
   int previousRow=-1,previousCol=-1;
   for(uint32_t i=0;i<k;i++){
     if(!readOne(rows[i])||!readOne(cols[i])||!readOne(val[i]))return 2;
     const int row=rows[i],col=cols[i];
     if(col<0||row<col||row>=int(n)||!std::isfinite(val[i])||row<previousRow||(row==previousRow&&col<=previousCol))valid=false;
     previousRow=row;previousCol=col;
   }
   if(fread(rhs.data(),sizeof(double),count,stdin)!=count)return 2;
   for(double x:rhs)if(!std::isfinite(x))valid=false;
   if(!valid){if(!response(n,-4,0,batch?nrhs:0,0,0,0,0,solution))return 2;continue;}
   SparseAttributes_t attr{};attr.kind=SparseSymmetric;attr.triangle=SparseLowerTriangle;
   auto start=Clock::now();auto A=SparseConvertFromCoordinate(n,n,k,1,attr,rows.data(),cols.data(),val.data());double setup=ms(start);
   const bool reuse=factorReady&&oldN==n&&rows==oldRows&&cols==oldCols;
   auto factorStart=Clock::now();
   if(reuse)SparseRefactor(A,&factorization);
   else{
     if(factorReady)SparseCleanup(factorization);
     factorization=SparseFactor(SparseFactorizationCholesky,A);
     factorReady=true;oldN=n;oldRows=rows;oldCols=cols;
   }
   double fact=ms(factorStart);
   int32_t status=factorization.status;
   double solve=0,residual=0;
   if(status>=0){
     DenseVector_Double c{int(n),check.data()};
     // Retain one exact numerical factor through every RHS. Each column
     // receives its own relative residual check; no aggregate can hide
     // a poorly solved smaller contact coordinate.
     for(uint32_t j=0;j<nrhs&&status>=0;j++){
       const size_t off=size_t(j)*n;
       DenseVector_Double b{int(n),rhs.data()+off},x{int(n),solution.data()+off};
       auto st=Clock::now();SparseSolve(factorization,b,x);solve+=ms(st);SparseMultiply(A,x,c);
       double maxR=0,maxB=0;
       for(uint32_t i=0;i<n;i++){if(!std::isfinite(solution[off+i])||!std::isfinite(check[i]))status=-1;maxR=fmax(maxR,fabs(check[i]-rhs[off+i]));maxB=fmax(maxB,fabs(rhs[off+i]));}
       residual=fmax(residual,maxR/fmax(maxB,1e-300));if(!std::isfinite(residual))status=-1;
     }
   }
   // A failed numeric factorization is reported and disposed. It may
   // not become an implicit change in solver or material law.
   if(status<0&&factorReady){SparseCleanup(factorization);factorReady=false;}
   SparseCleanup(A);
   if(!response(n,status,uint32_t(reuse),batch?nrhs:0,setup,fact,solve,residual,solution))return 2;
 }
 if(factorReady)SparseCleanup(factorization);
 return 0;
}
