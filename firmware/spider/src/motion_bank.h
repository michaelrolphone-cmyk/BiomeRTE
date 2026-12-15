#pragma once
#include "factory_keyframes.h"
#include "spider_uart.h"
#include <initializer_list>
#include <memory>
#include <new>

namespace spider {

// MB01. Little-endian, 16 fixed directory entries, contiguous GPIO targets.
// A leading intro may be skipped on subsequent cycles of a held direction.
struct MotionEntry {
    char name[16];
    uint8_t count, loop;
};

inline bool motionName(const char* s) {
    if (!s || !*s || *s < 'a' || *s > 'z') return false;
    for (size_t i = 0; s[i]; ++i)
        if (i >= 15 || !((s[i] >= 'a' && s[i] <= 'z') || s[i] == '_' ||
                         (s[i] >= '0' && s[i] <= '9'))) return false;
    for (const char* reserved : {"none","stop","finish","custom","origin","save","calibration","wave"})
        if (!strcmp(s, reserved)) return false;
    return true;
}

inline uint32_t bankCRC(const uint8_t* data, size_t size) {
    uint32_t crc = ~0u;
    while (size--) {
        crc ^= *data++;
        for (unsigned i = 0; i < 8; ++i) crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320u : 0);
    }
    return ~crc;
}

struct MotionBank {
    char magic[4];
    MotionEntry entries[16];
    Keyframe frames[512];

    const Keyframe* find(const char* name, uint8_t& count, uint8_t& loop) const {
        size_t offset = 0;
        for (const auto& e : entries) {
            if (!e.count) break;
            if (!strcmp(e.name, name)) {
                count = e.count;
                loop = e.loop;
                return frames + offset;
            }
            offset += e.count;
        }
        return nullptr;
    }

    bool valid(size_t size) const {
        if (size < offsetof(MotionBank, frames) || size > sizeof(*this) ||
            memcmp(magic, "MB01", 4) || !entries[0].count) return false;
        size_t n = 0;
        bool ended = false;
        for (const auto& e : entries) {
            if (!e.count) {
                if (e.name[0] || e.loop) return false;
                ended = true;
                continue;
            }
            if (ended || e.name[15] || !motionName(e.name) || e.loop >= e.count ||
                n + e.count > 512) return false;
            for (const auto& p : entries) {
                if (&e == &p) break;
                if (!strcmp(e.name, p.name)) return false;
            }
            bool walk = false;
            for (const auto& a : actions) if (!strcmp(e.name,a.name)) walk = isWalk(a.action);
            if (e.loop && !walk) return false;
            uint32_t duration = 0;
            for (size_t j = 0; j < e.count; ++j) {
                const auto& f = frames[n++];
                if (f.durationMs < 20 || f.durationMs > 5000) return false;
                duration += f.durationMs;
                Message check{Kind::FactoryFrame,Action::Custom,0,200};
                memcpy(check.angles, f.angles, jointCount);
                check.stance = 0;
                if (!validJointPose(check)) return false;
            }
            if (duration > (walk ? 5000u : 30000u)) return false;
        }
        return size == offsetof(MotionBank, frames) + n * sizeof(Keyframe);
    }
};
static_assert(sizeof(MotionBank) == 5412, "MB01 layout");

inline int hexValue(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    return c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
}

inline bool hexWord(const char* p, uint32_t& value) {
    value = 0;
    for (int i=0; i<8; ++i) {
        int v = hexValue(p[i]);
        if (v < 0) return false;
        value = (value << 4) | uint32_t(v);
    }
    return true;
}

// Selectors hold both generations. Write a third, unreferenced file first,
// so even an interrupted second update leaves *both* choices recoverable.
template<class Storage>
class MotionStore {
    struct Selector {
        uint8_t active, previous;
        uint16_t check;
        uint32_t currentCRC, previousCRC;
        uint16_t checksum() const {
            Selector copy = *this;
            copy.check = 0;
            return crc16(reinterpret_cast<const uint8_t*>(&copy), sizeof(copy));
        }
    } sel{};
    Storage fs;
    std::unique_ptr<MotionBank> live, draft;
    uint32_t expected = 0;
    size_t received = 0;
    static const char* path(uint8_t slot) {
        return slot == 1 ? "/motion1" : slot == 2 ? "/motion2" : "/motion3";
    }
    bool load(uint8_t slot, uint32_t hash, std::unique_ptr<MotionBank>& dest) {
        dest.reset();
        if (!slot) return hash == 0;
        if (slot > 3) return false;
        std::unique_ptr<MotionBank> tmp(new (std::nothrow) MotionBank{});
        if (!tmp) return false;
        auto bytes = reinterpret_cast<uint8_t*>(tmp.get());
        size_t n = fs.read(path(slot), bytes, sizeof(MotionBank));
        if (!tmp->valid(n) || bankCRC(bytes,n) != hash) return false;
        dest.swap(tmp);
        return true;
    }
    bool select(uint8_t slot, uint32_t hash) {
        Selector next{slot,sel.active,0,hash,sel.currentCRC};
        next.check = next.checksum();
        if (!fs.replace("/motion.idx",reinterpret_cast<const uint8_t*>(&next),sizeof(next))) return false;
        sel = next;
        live.swap(draft);
        cancel();
        return true;
    }
public:
    const MotionBank* bank() const { return live.get(); }
    uint32_t id() const { return sel.currentCRC; }
    void cancel() { draft.reset(); received = expected = 0; }
    void begin() {
        cancel();
        live.reset();
        sel = {};
        Selector a{};
        if (fs.read("/motion.idx",reinterpret_cast<uint8_t*>(&a),sizeof(a)) != sizeof(a) ||
            a.active > 3 || a.previous > 3 || a.check != a.checksum()) return;
        if (load(a.active,a.currentCRC,live)) sel = a;
        else if (load(a.previous,a.previousCRC,live)) sel = {a.previous,0,0,a.previousCRC,0};
    }
    bool update(const char* op, bool idle) {
        if (!idle) return false;
        if (!strcmp(op,"factory")) {
            cancel();
            return !sel.active || select(0,0);
        }
        if (!strcmp(op,"rollback")) {
            cancel();
            if (!sel.active && !sel.previous) return false;
            return load(sel.previous,sel.previousCRC,draft) && select(sel.previous,sel.previousCRC);
        }
        uint32_t hash;
        size_t len = strlen(op);
        if (len < 10 || op[1] != '.' || !hexWord(op+2,hash)) return false;
        if (*op == 'b' && len == 10) {
            cancel();
            draft.reset(new (std::nothrow) MotionBank{});
            expected = hash;
            return bool(draft);
        }
        if (!draft || hash != expected) return false;
        auto bytes = reinterpret_cast<uint8_t*>(draft.get());
        if (*op == 'd' && len >= 22 && len <= 660 && !(len & 1) && op[10]=='.' && op[19]=='.') {
            uint32_t offset;
            if (!hexWord(op+11,offset) || offset != received ||
                received + (len-20)/2 > sizeof(MotionBank)) return false;
            for (size_t i=20; i<len; i+=2) {
                int a=hexValue(op[i]), b=hexValue(op[i+1]);
                if (a<0 || b<0) return false;
                bytes[received+(i-20)/2] = uint8_t(a*16+b);
            }
            received += (len-20)/2;
            return true;
        }
        if (*op != 'c' || len != 10 || !draft->valid(received) || bankCRC(bytes,received)!=hash)
            return false;
        uint8_t slot = 1;
        while (slot == sel.active || slot == sel.previous) ++slot;
        if (!fs.replace(path(slot),bytes,received)) return false;
        return select(slot,hash);
    }
};
} // namespace spider
