// Diagnostic child of textile_broadphase.mjs. No application renderer or solver
// is linked. Read a fixed snapshot once, then reuse buffers on every iteration.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <vector>
#ifdef __APPLE__
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#endif

using namespace std;
using U=uint32_t;
struct Meta { int next, order, i, j, k; };
template<typename T> struct Bounds { T x,X,y,Y,z,Z; };
static_assert(sizeof(Meta)==20 && sizeof(Bounds<double>)==48 && sizeof(Bounds<U>)==24);
static double nowMs(){
    return chrono::duration<double,milli>(chrono::steady_clock::now().time_since_epoch()).count();
}
static void require(bool ok,const char *what){
    if(!ok){cerr<<what<<endl;exit(1);}
}
struct Samples {
    vector<double> t;
    void print(const char *key){
        cout<<",\""<<key<<"\":["<<t.front();
        sort(t.begin()+1,t.end());
        for(double q:{.5,.95,.99,1.}) cout<<","<<t[size_t(ceil(q*(t.size()-1)))];
        cout<<"]";
    }
};

template<class T> inline bool overlaps(const Bounds<T>& a,const Bounds<T>& b){
    return a.x<=b.X && b.x<=a.X && a.y<=b.Y && b.y<=a.Y && a.z<=b.Z && b.z<=a.Z;
}
static inline bool independent(const Meta& a,const Meta& b){
    return a.i!=b.i && a.i!=b.j && a.i!=b.k && a.j!=b.i && a.j!=b.j;
}
// Integer comparisons in the shader keep signed zero and denormal handling
// independent of Metal's floating point mode. Monotone rounding of BOTH sides
// of <= can introduce ties, never invert an inclusive double comparison.
static U key(double v){
    float f=static_cast<float>(v);
    if(f==0)return 0x80000000u;
    U bits;memcpy(&bits,&f,sizeof bits);
    return bits&0x80000000u?~bits:bits^0x80000000u;
}
static void convert(const vector<Bounds<double>>& box,Bounds<U>* out){
    for(const auto& b:box)
        *out++={key(b.x),key(b.X),key(b.y),key(b.Y),key(b.z),key(b.Z)};
}

struct Snapshot {
    U Q,N,count,repeats;
    vector<Meta> meta;
    vector<Bounds<double>> box;
    vector<U> reference,pairs;
    explicit Snapshot(const char* path){
        ifstream input(path,ios::binary);
        auto read=[&](auto* p,size_t n){
            require(bool(input.read(reinterpret_cast<char*>(p),n*sizeof(*p))),"Incomplete benchmark data");
        };
        read(&Q,1);read(&N,1);read(&count,1);read(&repeats,1);
        require(Q&&N&&repeats&&uint64_t(Q)*N<=UINT32_MAX&&count<=uint64_t(Q)*N,"Invalid dimensions");
        meta.resize(size_t(Q)+N);box.resize(meta.size());reference.resize(count);pairs.reserve(count);
        read(meta.data(),meta.size());read(box.data(),box.size());read(reference.data(),count);
        for(size_t i=0;i<meta.size();i++){
            int next=meta[i].next;
            require(next>=0&&unsigned(next)<=N&&(i<Q||size_t(next)>i-Q),"Invalid BVH link");
        }
    }
    template<class T,class Emit> void scan(U q,const Bounds<T>* bounds,Emit emit) const {
        const Meta& a=meta[q];
        for(U i=a.next;i<N;){
            const Meta& b=meta[Q+i];
            if(b.order>a.order&&overlaps(bounds[q],bounds[Q+i])){
                if(b.i<0){++i;continue;}
                if(independent(a,b))emit(i);
            }
            i=b.next;
        }
    }
    void exact(U q){
        scan(q,box.data(),[&](U i){pairs.push_back(q*N+i);});
    }
    void verify(U q,U i){
        require(i<N,"Invalid GPU result");
        const Meta &a=meta[q],&b=meta[Q+i];
        if(b.i>=0&&b.order>a.order&&independent(a,b)&&overlaps(box[q],box[Q+i]))pairs.push_back(q*N+i);
    }
    void check()const{require(pairs==reference,"Ordered candidate mismatch");}
    void cpu(){
        Samples total;
        for(U r=0;r<=repeats;r++){
            double t=nowMs();
            pairs.clear();
            for(U q=0;q<Q;q++)exact(q);
            total.t.push_back(nowMs()-t);
            check(); // Untimed benchmark assertion, distinct from the GPU filter.
        }
        total.print("nativeCpuMs");
        vector<Bounds<U>> keys(box.size());
        convert(box,keys.data());
        U raw=0;pairs.clear();
        for(U q=0;q<Q;q++)scan(q,keys.data(),[&](U i){++raw;verify(q,i);});
        check();
        cout<<",\"roundedExtraPairs\":"<<raw-count<<",\"nativeAndRoundedOrderedParity\":true";
    }
};

#ifdef __APPLE__
static const char* program=R"MSL(
#include <metal_stdlib>
using namespace metal;
struct Meta { int next, order, i, j, k; };
struct Box { uint x,X,y,Y,z,Z; };
kernel void candidates(device const Meta* meta [[buffer(0)]], device const Box* box [[buffer(1)]],
                       device uint* rows [[buffer(2)]], constant uint3& size [[buffer(3)]],
                       uint q [[thread_position_in_grid]]){
    if(q>=size.x)return;
    const Meta a=meta[q];
    const Box u=box[q];
    device uint* row=rows+q*size.z;
    uint hits=0;
    for(uint i=uint(a.next);i<size.y;){
        const Meta b=meta[size.x+i];
        const Box v=box[size.x+i];
        if(b.order>a.order && u.x<=v.X && v.x<=u.X && u.y<=v.Y && v.y<=u.Y && u.z<=v.Z && v.z<=u.Z){
            if(b.i<0){++i;continue;}
            if(a.i!=b.i && a.i!=b.j && a.i!=b.k && a.j!=b.i && a.j!=b.j){
                if(++hits==size.z)break;
                row[hits]=i;
            }
        }
        i=uint(b.next);
    }
    row[0]=hits;
}
)MSL";
static void metal(Snapshot& s){
    double start=nowMs();
    id<MTLDevice> device=MTLCreateSystemDefaultDevice();
    if(!device){cout<<",\"metal\":\"no device\"";return;}
    NSError* error=nil;
    id<MTLLibrary> lib=[device newLibraryWithSource:[NSString stringWithUTF8String:program] options:nil error:&error];
    if(!lib){cerr<<error.localizedDescription.UTF8String;exit(1);}
    id<MTLFunction> fn=[lib newFunctionWithName:@"candidates"];
    id<MTLComputePipelineState> pipeline=[device newComputePipelineStateWithFunction:fn error:&error];
    if(!pipeline){cerr<<error.localizedDescription.UTF8String;exit(1);}
    id<MTLCommandQueue> queue=[device newCommandQueue];
    // Each thread writes its own row in traversal order. A full row forces
    // EXACT CPU traversal of this query, including all omitted candidates.
    const U stride=33,dims[4]={s.Q,s.N,stride,0};
    auto mode=MTLResourceStorageModeShared;
    id<MTLBuffer> topology=[device newBufferWithBytes:s.meta.data() length:s.meta.size()*sizeof(Meta) options:mode];
    id<MTLBuffer> boxes=[device newBufferWithLength:s.box.size()*sizeof(Bounds<U>) options:mode];
    id<MTLBuffer> rows=[device newBufferWithLength:s.Q*stride*sizeof(U) options:mode];
    require(queue&&topology&&boxes&&rows,"Metal allocation failed");
    cout<<",\"metalSetupMs\":"<<nowMs()-start<<",\"sharedBytes\":"<<topology.length+boxes.length+rows.length;
    Samples total,upload,encode,wait,gpu,verify;
    U fallback=0;
    for(U r=0;r<=s.repeats;r++)@autoreleasepool {
        double t=nowMs();
        convert(s.box,static_cast<Bounds<U>*>(boxes.contents));
        double a=nowMs();
        id<MTLCommandBuffer> command=[queue commandBuffer];
        id<MTLComputeCommandEncoder> pass=[command computeCommandEncoder];
        [pass setComputePipelineState:pipeline];
        [pass setBuffer:topology offset:0 atIndex:0];
        [pass setBuffer:boxes offset:0 atIndex:1];
        [pass setBuffer:rows offset:0 atIndex:2];
        [pass setBytes:dims length:sizeof(dims) atIndex:3];
        NSUInteger width=pipeline.threadExecutionWidth;
        [pass dispatchThreadgroups:MTLSizeMake((s.Q+width-1)/width,1,1)
             threadsPerThreadgroup:MTLSizeMake(width,1,1)];
        [pass endEncoding];[command commit];
        double b=nowMs();
        [command waitUntilCompleted];
        double c=nowMs();
        require(command.status==MTLCommandBufferStatusCompleted,"Metal command failed");
        s.pairs.clear();fallback=0;
        auto data=static_cast<const U*>(rows.contents);
        for(U q=0;q<s.Q;q++){
            auto row=data+q*stride;
            if(row[0]>=stride){s.exact(q);++fallback;}
            else for(U j=1;j<=row[0];j++)s.verify(q,row[j]);
        }
        double d=nowMs();
        s.check();
        total.t.push_back(d-t);upload.t.push_back(a-t);encode.t.push_back(b-a);
        wait.t.push_back(c-b);verify.t.push_back(d-c);
        gpu.t.push_back((command.GPUEndTime-command.GPUStartTime)*1000);
    }
    cout<<",\"metalOrderedParity\":true,\"fallbackQueries\":"<<fallback;
    total.print("metalTotalMs");upload.print("sharedBoundsWriteMs");encode.print("encodeCommitMs");
    wait.print("waitMs");gpu.print("gpuMs");verify.print("readAndVerifyMs");
}
#endif

int main(int argc,char** argv){
    require(argc==2,"Expected snapshot path");
    double start=nowMs();
    Snapshot s(argv[1]);
    cout<<"{\"nativeLoadMs\":"<<nowMs()-start;
    s.cpu();
#ifdef __APPLE__
    @autoreleasepool {metal(s);}
#else
    cout<<",\"metal\":\"requires macOS\"";
#endif
    cout<<"}"<<endl;
}
