#pragma once
#include <cstdio>
#include <cstdint>
#include <string>
#include <sys/stat.h>

struct LittleFSConfig { explicit LittleFSConfig(bool) {} };
class File {
    FILE* file_;
public:
    explicit File(FILE* file) : file_(file) {}
    File(const File&) = delete;
    File(File&& other) : file_(other.file_) { other.file_ = nullptr; }
    ~File() { close(); }
    explicit operator bool() const { return file_ != nullptr; }
    void close() { if (file_) { fclose(file_); file_ = nullptr; } }
    size_t write(const uint8_t* data, size_t n) { return fwrite(data, 1, n, file_); }
    size_t read(uint8_t* data, size_t n) { return fread(data, 1, n, file_); }
    size_t size() const { struct stat s; return fstat(fileno(file_), &s) ? 0 : size_t(s.st_size); }
};
struct HostLittleFS {
    std::string dir;
    bool refuseRename = false;
    void setConfig(const LittleFSConfig&) {}
    bool begin() const { return true; }
    bool format() { return false; }
    bool exists(const char* path) const { struct stat s; return stat((dir+path).c_str(), &s) == 0; }
    File open(const char* path, const char* mode) const { return File(fopen((dir+path).c_str(),mode)); }
    bool rename(const char* from, const char* to) const {
        return !refuseRename && std::rename((dir+from).c_str(), (dir+to).c_str()) == 0;
    }
};
extern HostLittleFS LittleFS;
