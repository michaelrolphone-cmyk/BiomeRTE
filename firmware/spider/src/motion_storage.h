#pragma once
#include <LittleFS.h>

namespace spider {
struct BankFiles {
    size_t read(const char* path, uint8_t* out, size_t capacity) {
        File file = LittleFS.open(path,"r");
        if (!file || file.size() > capacity) return 0;
        size_t n = file.size();
        return file.read(out,n) == n ? n : 0;
    }
    bool replace(const char* path, const uint8_t* bytes, size_t n) {
        const char* tmp = "/motion.tmp";
        File file = LittleFS.open(tmp,"w");
        if (!file || file.write(bytes,n) != n) return false;
        file.close();
        file = LittleFS.open(tmp,"r");
        if (!file || file.size()!=n) return false;
        uint8_t buf[128];
        while (n) {
            size_t len = n < sizeof(buf) ? n : sizeof(buf);
            if (file.read(buf,len)!=len || memcmp(bytes,buf,len)) return false;
            bytes += len;
            n -= len;
        }
        file.close();
        return LittleFS.rename(tmp,path);
    }
};
}
