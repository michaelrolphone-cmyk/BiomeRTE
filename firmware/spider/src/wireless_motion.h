#pragma once

#include "motion_engine.h"

namespace spider {

// Keep one ordinary telemetry frame in flight. If the peer is still sending
// on the socket, replace a lost observation with a fresh low-rate sample.
class WirelessFeedback {
public:
    void connected(uint32_t now) {
        sequence_ = 0;
        lastSent_ = now;
        pending_ = heardPeer_ = false;
    }
    void peerReceived() { heardPeer_ = true; }
    void acknowledge(uint32_t sequence) {
        if (sequence != 0 && sequence == sequence_) pending_ = false;
    }
    bool due(uint32_t now, uint32_t period) const {
        if (pending_) return heardPeer_ && now - lastSent_ >= 1500;
        return now - lastSent_ >= period;
    }
    uint32_t next(uint32_t now) {
        lastSent_ = now;
        pending_ = true;
        heardPeer_ = false;
        return ++sequence_;
    }

private:
    uint32_t sequence_ = 0, lastSent_ = 0;
    bool pending_ = false, heardPeer_ = false;
};

inline void tickWirelessMotion(MotionEngine& motion, uint32_t now, bool socketOwned) {
    // A socket-owned pose is finite; a walk retains its original signed
    // deadline. The real disconnect handler stops either immediately.
    motion.tick(now, !socketOwned);
}
} // namespace spider
