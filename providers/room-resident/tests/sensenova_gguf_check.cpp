// Integration oracle: built against the unmodified model release's gguf.h and ggml-base.
// Checks the actual native reader's interpretation, without loading any model.
#include "gguf.h"
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>
using G = std::unique_ptr<gguf_context, decltype(&gguf_free)>;
static G openmodel(const char* path) {
    G g(gguf_init_from_file(path, {true, nullptr}), &gguf_free);
    if (!g) throw std::runtime_error("upstream GGUF reader rejected header");
    return g;
}
static void check(bool pred, const char* reason) { if (!pred) throw std::runtime_error(reason); }
static void check_kv_str(const gguf_context* g,const char* k,const char* v){
    int64_t id=gguf_find_key(g,k);
    check(id>=0 && gguf_get_kv_type(g,id)==GGUF_TYPE_STRING && std::strcmp(gguf_get_val_str(g,id),v)==0,"metadata mismatch");
}
int main(int argc,char** argv) try {
    if(argc!=5)throw std::runtime_error("usage: check model.gguf projector.gguf packed.gguf headers|bytes");
    const bool bytes=std::string(argv[4])=="bytes";
    check(bytes || std::string(argv[4])=="headers","unknown mode");
    auto pack=openmodel(argv[3]);
    auto p=pack.get(); check_kv_str(p,"general.architecture","qwen35");check_kv_str(p,"qwen35.decision.mmproj.general.architecture","clip");
    auto flag=gguf_find_key(p,"qwen35.decision.embedded_mmproj");
    check(flag>=0 && gguf_get_kv_type(p,flag)==GGUF_TYPE_BOOL && gguf_get_val_bool(p,flag),"embedded projector flag not set");
    std::set<std::string> seen;
    std::ifstream merged(argv[3],std::ios::binary);
    std::vector<char> a(1024*1024), b(a.size());
    for(int j=1;j<=2;j++){
        auto src=openmodel(argv[j]); auto s=src.get();
        std::ifstream stream(argv[j],std::ios::binary);
        check(gguf_get_alignment(s)==gguf_get_alignment(p),"bad alignment");
        for(int64_t i=0;i<gguf_get_n_tensors(s);i++){
            auto n=gguf_get_tensor_name(s,i);check(seen.insert(n).second,"duplicate input tensor");
            auto k=gguf_find_tensor(p,n);check(k>=0,"missing tensor");
            check(gguf_get_tensor_type(s,i)==gguf_get_tensor_type(p,k),"dtype changed");
            for(int d=0;d<GGML_MAX_DIMS;d++)check(gguf_get_tensor_ne(s,i)[d]==gguf_get_tensor_ne(p,k)[d],"shape changed");
            auto len=gguf_get_tensor_size(s,i);
            check(len==gguf_get_tensor_size(p,k),"tensor byte length differs");
            if(!bytes)continue;
            stream.seekg(gguf_get_data_offset(s)+gguf_get_tensor_offset(s,i));
            merged.seekg(gguf_get_data_offset(p)+gguf_get_tensor_offset(p,k));
            while(len){
                auto count=std::min(a.size(),len);stream.read(a.data(),count);merged.read(b.data(),count);
                check(stream && merged && std::memcmp(a.data(),b.data(),count)==0,"tensor contents differ");
                len-=count;
            }
        }
    }
    check(int64_t(seen.size())==gguf_get_n_tensors(p),"extra tensors");
    std::cout<<seen.size()<<" tensors: "<<(bytes?"shapes, types, byte contents":"headers, types, shapes")<<" verified by native GGUF reader\n";
    return 0;
} catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}
