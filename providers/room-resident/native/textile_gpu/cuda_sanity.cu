// Fixed, neutral binary64 device-resident qualification. No owner data.
#include <cuda_runtime.h>
#include <cstdio>
#include <cmath>
#include <stdexcept>
static void check(cudaError_t x){if(x!=cudaSuccess)throw std::runtime_error(cudaGetErrorString(x));}
__global__ void step(double *v,int n){int i=blockIdx.x*blockDim.x+threadIdx.x;if(i<n)v[i]=v[i]*2.0+1.0;}
int main(){
 try{
  if(getchar()!='G')return 2;
  int device=0;cudaDeviceProp p{};check(cudaGetDevice(&device));check(cudaGetDeviceProperties(&p,device));
  constexpr int n=4096;double host[n],*gpu=nullptr;for(int i=0;i<n;i++)host[i]=i;
  cudaStream_t stream{};int low,high;check(cudaDeviceGetStreamPriorityRange(&low,&high));check(cudaStreamCreateWithPriority(&stream,cudaStreamNonBlocking,low));
  check(cudaMalloc(&gpu,sizeof(host)));check(cudaMemcpyAsync(gpu,host,sizeof(host),cudaMemcpyHostToDevice,stream));
  cudaEvent_t a,b;check(cudaEventCreate(&a));check(cudaEventCreate(&b));check(cudaEventRecord(a,stream));
  for(int i=0;i<3;i++)step<<<32,128,0,stream>>>(gpu,n);
  check(cudaGetLastError());check(cudaEventRecord(b,stream));check(cudaMemcpyAsync(host,gpu,sizeof(host),cudaMemcpyDeviceToHost,stream));check(cudaStreamSynchronize(stream));
  float ms;check(cudaEventElapsedTime(&ms,a,b));bool exact=true;for(int i=0;i<n;i++)exact=exact&&host[i]==8.0*i+7.0;
  printf("{\"exact\":%s,\"major\":%d,\"minor\":%d,\"device_ms\":%.9g,\"device_bytes\":%zu,\"cycles\":3}\n",exact?"true":"false",p.major,p.minor,ms,sizeof(host));fflush(stdout);
  // Custody remains with the supervisor; keep context visible for measurement.
  getchar();check(cudaFree(gpu));check(cudaEventDestroy(a));check(cudaEventDestroy(b));check(cudaStreamDestroy(stream));return exact?0:3;
 }catch(const std::exception&e){fprintf(stderr,"%s\n",e.what());return 1;}
}
