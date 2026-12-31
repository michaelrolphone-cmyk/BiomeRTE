#pragma once

#include "spider_uart.h"

namespace spider {

// The demodulating IR receiver is active low. Intervals between falling edges
// include the NEC mark and its following space. A trailing mark ends bit 32.
class NecRemote {
public:
    bool falling(uint32_t atUs, Message& command) {
        const uint32_t dt = atUs - previousUs_;
        previousUs_ = atUs;
        if (dt >= 12500 && dt <= 14500) {
            count_ = 0;
            word_ = 0;
            return false;
        }
        if (dt >= 10300 && dt <= 12100) {
            count_ = idle;
            if (haveLast_ && atUs - lastFrameUs_ <= 165000) {
                lastFrameUs_ = atUs;
                command = last_;
                return true;
            }
            return false;
        }
        if (count_ == idle) return false;
        bool one = dt >= 1750 && dt <= 2750;
        if (!one && !(dt >= 800 && dt <= 1450)) {
            count_ = idle;
            return false;
        }
        word_ = word_ << 1 | unsigned(one);
        if (++count_ != 32) return false;
        count_ = idle;
        haveLast_ = decode(word_, last_);
        if (!haveLast_) return false;
        lastFrameUs_ = atUs;
        command = last_;
        return true;
    }

    void reset() { *this = {}; }

private:
    static bool decode(uint32_t word, Message& out) {
        // These are the active key codes of the LA072 kit, in factory display order.
        switch (word) {
            case 0x00ff629d: out = {Kind::Gait, Action::Forward}; break;
            case 0x00ffa857: out = {Kind::Gait, Action::Backward}; break;
            case 0x00ff22dd: out = {Kind::Gait, Action::ShiftLeft}; break;
            case 0x00ffc23d: out = {Kind::Gait, Action::ShiftRight}; break;
            case 0x00ff6897: out = {Kind::Gait, Action::TurnLeft}; break;
            case 0x00ff9867: out = {Kind::Gait, Action::TurnRight}; break;
            case 0x00ff02fd: out = {Kind::Pose, Action::Zero}; break;
            case 0x00ff42bd: out = {Kind::Pose, Action::Sleep}; break;
            case 0x00ffb04f: out = {Kind::Pose, Action::Lie}; break;
            case 0x00ff52ad: out = {Kind::Stop, Action::None}; break;
            default: return false;
        }
        if (out.kind == Kind::Gait) out.value = 220;
        return true;
    }

    static constexpr uint8_t idle = 255;
    uint8_t count_ = idle;
    uint32_t word_ = 0, previousUs_ = 0, lastFrameUs_ = 0;
    Message last_{};
    bool haveLast_ = false;
};

} // namespace spider
