#pragma once

#include <LittleFS.h>
#include <flash_hal.h>
#include "controller_placement.h"
#include "spider_uart.h"

namespace spider {

// LittleFS's atomic rename preserves the previous committed fence through an
// interrupted update. Only a completely erased filesystem partition may be
// formatted automatically. Servo trims live in the separate EEPROM sector.
class PlacementStore {
public:
    void begin() {
        LittleFS.setConfig(LittleFSConfig(false));
        if (!LittleFS.begin()) {
            if (!erasedPartition() || !LittleFS.format() || !LittleFS.begin()) return;
        }
        if (!LittleFS.exists(path)) {
            ready_ = true;
            return;
        }
        ready_ = read(path, current_);
    }

    bool ready() const { return ready_; }
    bool managed() const { return current_.generation != 0; }
    bool advances(const Placement& next) const {
        return ready_ && next.generation && comparePlacement(current_, next) == PlacementOrder::Newer;
    }

    bool admit(const Placement& next, bool stop) {
        if (!ready_) return stop;
        if (!next.generation) return !managed() || stop;
        const PlacementOrder order = comparePlacement(current_, next);
        if (order == PlacementOrder::Older) return stop;
        if (order == PlacementOrder::Equal) return true;
        File file = LittleFS.open(staging, "w");
        if (!file) { ready_ = false; return stop; }
        Record record{};
        record.token = next;
        record.check = crc16(reinterpret_cast<const uint8_t*>(&record.token), sizeof(record.token));
        const size_t written = file.write(reinterpret_cast<const uint8_t*>(&record), sizeof(record));
        file.close();
        Placement check{};
        if (written != sizeof(record) || !read(staging, check) ||
            comparePlacement(check, next) != PlacementOrder::Equal || !LittleFS.rename(staging, path)) {
            ready_ = false;
            return stop;
        }
        current_ = next;
        return true;
    }

private:
    static constexpr const char* path = "/controller-fence";
    static constexpr const char* staging = "/controller-fence.tmp";
    struct Record { Placement token; uint16_t check; };
    Placement current_{};
    bool ready_ = false;

    static bool read(const char* name, Placement& token) {
        File file = LittleFS.open(name, "r");
        Record record{};
        if (!file || file.size() != sizeof(record) ||
            file.read(reinterpret_cast<uint8_t*>(&record), sizeof(record)) != sizeof(record)) return false;
        if (!record.token.generation || record.token.service[96] || record.token.epoch[96] ||
            !placementName(record.token.service, strlen(record.token.service)) ||
            !placementName(record.token.epoch, strlen(record.token.epoch)) ||
            record.check != crc16(reinterpret_cast<const uint8_t*>(&record.token), sizeof(record.token))) return false;
        token = record.token;
        return true;
    }

    static bool erasedPartition() {
        const uint32_t length = FS_PHYS_SIZE;
        uint32_t words[64];
        if (!length || length % sizeof(words)) return false;
        for (uint32_t offset = 0; offset < length; offset += sizeof(words)) {
            if (!ESP.flashRead(FS_PHYS_ADDR + offset, words, sizeof(words))) return false;
            for (uint32_t word : words) if (word != UINT32_MAX) return false;
            if (!(offset % 4096)) yield();
        }
        return true;
    }
};

} // namespace spider
