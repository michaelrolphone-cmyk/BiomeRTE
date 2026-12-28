// Long-lived ordered BVH candidate generator. Build this same translation
// unit as C++ for CI, Objective-C++ for Metal or CUDA for NVIDIA.
// The solver rechecks every retained leaf against the exact live geometry.
// A full row means "repeat that entire query on the CPU", never truncation.
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <vector>

#if defined(__CUDACC__)
#include <cuda_runtime.h>
constexpr unsigned backend = 2;
#elif defined(__OBJC__) && defined(__APPLE__)
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
constexpr unsigned backend = 1;
#else
constexpr unsigned backend = 0;
#endif

using Word = std::uint32_t;
constexpr Word magic = 0x31564754;
struct Request { Word tag, queries, nodes, stride; };
struct Response { Word tag, status, device, queries; double gpuMs, nativeMs; };
struct Box {
    Word x, X, y, Y, z, Z;
    std::int32_t order;
    Word link;
};
static_assert(sizeof(Request)==16 && sizeof(Response)==32 && sizeof(Box)==32);
static_assert(sizeof(double)==8 && std::numeric_limits<double>::is_iec559);
static_assert(sizeof(size_t)>=8);
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error TGV1 uses little endian
#endif

static void require(bool ok, const char *reason) {
    if (!ok) throw std::runtime_error(reason);
}

// A monotone projection of IEEE binary64 to 32-bit integer bins. Normalize
// signed zero, flip negative keys, then drop the low 32 mantissa bits.
// Both bounds use the same projection. An inclusive <= stays true even for
// binary64 subnormals and magnitudes outside the binary32 range. Distinct
// disjoint bounds can tie, so the host must still perform its exact test.
static Word key(double x) {
    std::uint64_t bits;
    std::memcpy(&bits, &x, sizeof bits);
    if ((bits << 1) == 0) return 0x80000000u;
    const Word high = Word(bits >> 32);
    return high & 0x80000000u ? ~high : high ^ 0x80000000u;
}

// Validate all fields before dispatch. Strictly forward skip links bound
// traversal, and the root's skip link ends a query in a packed forest.
static void readBoxes(const Request& r, Box *out) {
    std::array<std::array<double,8>,512> block;
    const size_t total = size_t(r.queries) + r.nodes;
    for (size_t offset=0; offset<total;) {
        const size_t n = std::min(total-offset, block.size());
        require(std::fread(block.data(),sizeof(block[0]),n,stdin)==n, "Short BVH input");
        for (size_t j=0;j<n;++j) {
            const size_t i = offset+j;
            const auto& a = block[j];
            for (double x : a) require(std::isfinite(x), "Nonfinite BVH input");
            require(a[0]<=a[1] && a[2]<=a[3] && a[4]<=a[5], "Reversed BVH input");
            const bool query = i<r.queries;
            require(a[6]>=(query ? -1 : 0) && a[6]<=INT32_MAX && a[6]==std::trunc(a[6]),
                    "Invalid BVH order");
            require(a[7]>=0 && a[7]==std::trunc(a[7]) &&
                    (query ? a[7]<r.nodes : a[7]>i-r.queries && a[7]<=r.nodes),
                    "Invalid BVH link");
            out[i]={key(a[0]),key(a[1]),key(a[2]),key(a[3]),key(a[4]),key(a[5]),
                    std::int32_t(a[6]),Word(a[7])};
        }
        offset+=n;
    }
    // An invalid internal skip could omit an entire subtree even when
    // every individual index is in range. Require the two contiguous
    // children and verify the conservative bins used to prune them.
    const Box *nodes=out+r.queries;
    for (Word i=0;i<r.nodes;++i) {
        const Box& p=nodes[i];
        if (p.link==i+1) continue;
        const Box& a=nodes[i+1];
        require(a.link<p.link && nodes[a.link].link==p.link, "Broken BVH subtree");
        auto contains=[&](const Box& c){
            return p.order>=c.order && p.x<=c.x && p.X>=c.X && p.y<=c.y &&
                   p.Y>=c.Y && p.z<=c.z && p.Z>=c.Z;
        };
        require(contains(a) && contains(nodes[a.link]), "Nonconservative parent");
    }
}

#if defined(__CUDACC__) || !defined(__OBJC__)
#ifdef __CUDACC__
__device__
#endif
static void traverse(const Box *boxes, Word *rows, Word q, Word count, Word stride) {
    const Box a = boxes[q];
    const Box *nodes = boxes+count;
    Word *row = rows+size_t(q)*stride;
    Word hits = 0;
    const Word stop = nodes[a.link].link;
    for (Word i=a.link; i<stop;) {
        const Box b = nodes[i];
        if (b.order>a.order && a.x<=b.X && b.x<=a.X && a.y<=b.Y && b.y<=a.Y &&
            a.z<=b.Z && b.z<=a.Z) {
            if (b.link!=i+1) { ++i; continue; }
            if (++hits==stride) break;
            row[hits]=i;
        }
        i=b.link;
    }
    for (Word j=hits+1; j<stride; ++j) row[j]=0;
    row[0]=hits;
}
#endif

#ifdef __CUDACC__

static void check(cudaError_t result) {
    if (result!=cudaSuccess) throw std::runtime_error(cudaGetErrorString(result));
}

__global__ void candidates(const Box *boxes, Word *rows, Word count, Word stride) {
    const Word q = blockIdx.x*blockDim.x + threadIdx.x;
    if (q<count) traverse(boxes,rows,q,count,stride);
}

struct Device {
    cudaStream_t stream = nullptr;
    cudaEvent_t begin = nullptr, end = nullptr;
    unsigned char *host = nullptr, *device = nullptr;
    size_t capacity = 0;

    ~Device() {
        // Also drain partially submitted work on an exception. No receipt
        // from a failed launch can be treated as a successful empty row.
        if (stream) cudaStreamSynchronize(stream);
        if (device) cudaFree(device);
        if (host) cudaFreeHost(host);
        if (begin) cudaEventDestroy(begin);
        if (end) cudaEventDestroy(end);
        if (stream) cudaStreamDestroy(stream);
    }
    Box *reserve(size_t inputBytes, size_t outputBytes) {
        const size_t bytes=inputBytes+outputBytes;
        if (!stream) {
            int least=0, greatest=0;
            check(cudaDeviceGetStreamPriorityRange(&least,&greatest));
            check(cudaStreamCreateWithPriority(&stream,cudaStreamNonBlocking,least));
            check(cudaEventCreate(&begin));
            check(cudaEventCreate(&end));
        }
        if (capacity<bytes) {
            if (device) { check(cudaFree(device)); device=nullptr; }
            if (host) { check(cudaFreeHost(host)); host=nullptr; }
            check(cudaMallocHost(reinterpret_cast<void**>(&host),bytes));
            check(cudaMalloc(reinterpret_cast<void**>(&device),bytes));
            capacity=bytes;
        }
        return reinterpret_cast<Box*>(host);
    }
    const void *results(size_t offset) const { return host+offset; }
    double run(const Request& r, size_t offset, size_t resultBytes) {
        const size_t inputBytes=(size_t(r.queries)+r.nodes)*sizeof(Box);
        check(cudaMemcpyAsync(device,host,inputBytes,cudaMemcpyHostToDevice,stream));
        check(cudaEventRecord(begin,stream));
        constexpr Word width = 128;
        candidates<<<(r.queries+width-1)/width,width,0,stream>>>(
            reinterpret_cast<const Box*>(device),reinterpret_cast<Word*>(device+offset),
            r.queries,r.stride);
        check(cudaGetLastError());
        check(cudaEventRecord(end,stream));
        check(cudaMemcpyAsync(host+offset,device+offset,resultBytes,cudaMemcpyDeviceToHost,stream));
        check(cudaStreamSynchronize(stream));
        float ms=0;
        check(cudaEventElapsedTime(&ms,begin,end));
        return ms;
    }
};

#elif defined(__OBJC__) && defined(__APPLE__)

static const char *shader = R"MSL(
#include <metal_stdlib>
using namespace metal;
struct Box { uint x,X,y,Y,z,Z; int order; uint link; };
kernel void candidates(device const Box *boxes [[buffer(0)]],
                       device uint *rows [[buffer(1)]],
                       constant uint2& dims [[buffer(2)]],
                       uint q [[thread_position_in_grid]]) {
    if (q>=dims.x) return;
    const Box a=boxes[q];
    device const Box *nodes=boxes+dims.x;
    const uint stride=dims.y;
    device uint *row=rows+q*stride;
    const uint stop=nodes[a.link].link;
    uint hits=0;
    for (uint i=a.link; i<stop;) {
        const Box b=nodes[i];
        if (b.order>a.order && a.x<=b.X && b.x<=a.X && a.y<=b.Y && b.y<=a.Y &&
            a.z<=b.Z && b.z<=a.Z) {
            if (b.link!=i+1) { ++i; continue; }
            if (++hits==stride) break;
            row[hits]=i;
        }
        i=b.link;
    }
    for (uint j=hits+1; j<stride; ++j) row[j]=0;
    row[0]=hits;
}
)MSL";

struct Device {
    id<MTLDevice> gpu = nil;
    id<MTLComputePipelineState> pipeline = nil;
    id<MTLCommandQueue> queue = nil;
    id<MTLBuffer> shared = nil;

    Box *reserve(size_t inputBytes, size_t outputBytes) {
        const size_t bytes=inputBytes+outputBytes;
        if (!gpu) {
            gpu=MTLCreateSystemDefaultDevice();
            require(gpu!=nil, "No Metal device");
            NSError *error=nil;
            id<MTLLibrary> lib=[gpu newLibraryWithSource:[NSString stringWithUTF8String:shader]
                                                  options:nil error:&error];
            if (!lib) throw std::runtime_error(error.localizedDescription.UTF8String ?: "Metal library");
            id<MTLFunction> fn=[lib newFunctionWithName:@"candidates"];
            require(fn!=nil, "Missing Metal kernel");
            pipeline=[gpu newComputePipelineStateWithFunction:fn error:&error];
            if (!pipeline) throw std::runtime_error(error.localizedDescription.UTF8String ?: "Metal pipeline");
            queue=[gpu newCommandQueue];
            require(queue!=nil, "No Metal command queue");
        }
        if (shared.length<bytes) {
            shared=nil;
            shared=[gpu newBufferWithLength:bytes options:MTLResourceStorageModeShared];
            require(shared!=nil, "Metal allocation failed");
        }
        return static_cast<Box*>(shared.contents);
    }
    const void *results(size_t offset) const {
        return static_cast<const unsigned char*>(shared.contents)+offset;
    }
    double run(const Request& r, size_t offset, size_t) {
        const Word dims[2]={r.queries,r.stride};
        id<MTLCommandBuffer> command=[queue commandBuffer];
        id<MTLComputeCommandEncoder> pass=[command computeCommandEncoder];
        require(command!=nil && pass!=nil, "No Metal encoder");
        [pass setComputePipelineState:pipeline];
        [pass setBuffer:shared offset:0 atIndex:0];
        [pass setBuffer:shared offset:offset atIndex:1];
        [pass setBytes:dims length:sizeof(dims) atIndex:2];
        const NSUInteger width=pipeline.threadExecutionWidth;
        [pass dispatchThreadgroups:MTLSizeMake((r.queries+width-1)/width,1,1)
             threadsPerThreadgroup:MTLSizeMake(width,1,1)];
        [pass endEncoding];
        [command commit];
        [command waitUntilCompleted];
        require(command.status==MTLCommandBufferStatusCompleted, "Metal dispatch failed");
        return (command.GPUEndTime-command.GPUStartTime)*1000;
    }
};

#else

// Portable reference for exercising packing, ordering, overflow handling
// and transport in CI. It never advertises itself as a GPU.
struct Device {
    std::vector<Box> input;
    std::vector<Word> rows;
    Box *reserve(size_t inputBytes, size_t outputBytes) {
        if (inputBytes>input.capacity()*sizeof(Box) || outputBytes>rows.capacity()*sizeof(Word)) {
            std::vector<Box>().swap(input);
            std::vector<Word>().swap(rows);
            input.resize(inputBytes/sizeof(Box));
            rows.resize(outputBytes/sizeof(Word));
        }
        return input.data();
    }
    const void *results(size_t) const { return rows.data(); }
    double run(const Request& r, size_t, size_t) {
        for (Word q=0; q<r.queries; ++q) traverse(input.data(),rows.data(),q,r.queries,r.stride);
        return 0;
    }
};

#endif

static size_t budget() {
    const char *value=std::getenv("TEXTILE_GPU_BUFFER_BYTES");
    if (!value) return size_t(64)<<20;
    char *end=nullptr;
    const auto n=std::strtoull(value,&end,10);
    require(value!=end && !*end && n && n<=UINT32_MAX, "Invalid GPU allocation limit");
    return n;
}

using Clock=std::chrono::steady_clock;

static void process(Device& device, const Request& r) {
    const auto begin=Clock::now();
    require(r.tag==magic && r.queries && r.nodes && r.stride>=2, "Invalid BVH header");
    const size_t count=size_t(r.nodes)+r.queries, elements=size_t(r.queries)*r.stride;
    require(count<=UINT32_MAX && elements<=UINT32_MAX, "BVH dimensions overflow");
    const size_t offset=(count*sizeof(Box)+255)&~size_t(255);
    const size_t resultBytes=elements*sizeof(Word);
    require(offset+resultBytes<=budget(), "BVH buffer limit");
    Box *input=device.reserve(offset,resultBytes);
    readBoxes(r,input);
    const double kernel=device.run(r,offset,resultBytes);
    const double native=std::chrono::duration<double,std::milli>(Clock::now()-begin).count();
    const Response response={magic,0,backend,r.queries,kernel,native};
    const void *rows=device.results(offset);
    require(std::fwrite(&response,sizeof response,1,stdout)==1 &&
            std::fwrite(rows,1,resultBytes,stdout)==resultBytes && std::fflush(stdout)==0,
            "BVH response disconnected");
}

int main() {
    Device device;
    Request r{};
    try {
        while (true) {
            const size_t n=std::fread(&r,1,sizeof r,stdin);
            if (n==0 && std::feof(stdin)) return 0;
            require(n==sizeof r, "Short BVH header");
#if defined(__OBJC__) && defined(__APPLE__)
            @autoreleasepool { process(device,r); }
#else
            process(device,r);
#endif
        }
    } catch (const std::exception& error) {
        const Response failed={magic,1,backend,r.queries,0,0};
        std::fprintf(stderr,"textile candidates: %s\n",error.what());
        std::fwrite(&failed,sizeof failed,1,stdout);
        std::fflush(stdout);
        return 1;
    }
}
