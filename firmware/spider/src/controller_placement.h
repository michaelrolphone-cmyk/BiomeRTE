#pragma once

#include <stdint.h>
#include <string.h>

namespace spider {

// The coordinator's durable witness appends a decimal counter to its boot ID.
// Different opaque epochs and different services have no defined ordering.
struct Placement {
    char service[97];
    char epoch[97];
    uint32_t generation;
};

enum class PlacementOrder { Older, Equal, Newer };

inline bool placementName(const char* text, size_t length) {
    if (!text || length == 0 || length > 96 || strlen(text) != length) return false;
    for (size_t i = 0; i < length; ++i) {
        const char c = text[i];
        if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
              c == '_' || c == '-' || c == '.' || c == '/' || c == ':')) return false;
    }
    return true;
}

inline const char* epochNumber(const char* epoch) {
    const char* dash = strrchr(epoch, '-');
    const char* number = dash ? dash + 1 : epoch;
    if (!*number || strspn(number, "0123456789") != strlen(number)) return nullptr;
    while (*number == '0' && number[1]) ++number;
    return number;
}

inline PlacementOrder comparePlacement(const Placement& previous, const Placement& next) {
    if (!previous.generation) return PlacementOrder::Newer;
    if (strcmp(previous.service, next.service)) return PlacementOrder::Older;
    if (!strcmp(previous.epoch, next.epoch)) {
        if (previous.generation == next.generation) return PlacementOrder::Equal;
        return next.generation > previous.generation ? PlacementOrder::Newer : PlacementOrder::Older;
    }
    const char* a = epochNumber(previous.epoch);
    const char* b = epochNumber(next.epoch);
    if (!a || !b) return PlacementOrder::Older;
    const bool newer = strlen(b) > strlen(a) || (strlen(a) == strlen(b) && strcmp(b, a) > 0);
    return newer ? PlacementOrder::Newer : PlacementOrder::Older;
}

} // namespace spider
