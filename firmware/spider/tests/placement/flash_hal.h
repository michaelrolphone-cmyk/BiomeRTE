#pragma once
#include <stdint.h>
constexpr uint32_t FS_PHYS_ADDR = 0, FS_PHYS_SIZE = 4096;
struct HostESP { bool flashRead(uint32_t, uint32_t*, size_t) { return false; } };
extern HostESP ESP;
inline void yield() {}
