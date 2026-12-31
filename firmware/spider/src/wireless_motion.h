#pragma once

#include "motion_engine.h"

namespace spider {

// Sample on device time. A missed slot advances the sequence and never queues
// a catch-up frame; ACKs from older receivers have no scheduling role.
class WirelessFeedback {
public:
    void connected(uint32_t now) { lastSlot_ = now; sequence_ = 0; }
    bool sampleDue(uint32_t now, uint32_t period) {
        const uint32_t slots = (now - lastSlot_) / period;
        if (!slots) return false;
        lastSlot_ += slots * period;
        sequence_ += slots;
        return true;
    }
    uint32_t sequence() const { return sequence_; }

private:
    uint32_t lastSlot_ = 0, sequence_ = 0;
};

inline void tickWirelessMotion(MotionEngine& motion, uint32_t now, bool socketOwned) {
    // A socket-owned pose is finite; a walk retains its original signed
    // deadline. The real disconnect handler stops either immediately.
    motion.tick(now, !socketOwned);
}
} // namespace spider
