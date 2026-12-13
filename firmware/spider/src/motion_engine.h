#pragma once

#include "carpet_gait.h"
#include "motion_bank.h"
#include "spider_uart.h"

namespace spider {

struct Program {
    const Keyframe* frames;
    size_t length;
};

template<size_t N> Program program(const Keyframe (&frames)[N]) { return {frames, N}; }

inline Program programFor(Action action) {
    switch (action) {
        case Action::Forward: return program(forward);
        case Action::Backward: return program(backward);
        case Action::ShiftLeft: return program(shiftLeft);
        case Action::ShiftRight: return program(shiftRight);
        case Action::TurnLeft: return program(turnLeft);
        case Action::TurnRight: return program(turnRight);
        case Action::Stand: return program(stand);
        case Action::Lie: return program(lie);
        case Action::Sleep: return program(sleep);
        case Action::Zero: return program(zero);
        default: return {nullptr, 0};
    }
}

class MotionEngine {
public:
    MotionEngine() { memcpy(angles_, zero[0].angles, sizeof(angles_)); }

    const uint8_t* angles() const { return angles_; }
    State state() const { return state_; }
    Action action() const { return action_; }
    uint32_t completedWalkCycles() const { return completedCycles_; }
    bool reachedWalkTarget() const { return targetReached_; }
    bool carpetWalking() const { return active_.frames == carpet_.frames; }
    uint8_t stance() const { return carpetWalking() ? carpet_.support[frame_] : stance_; }
    uint8_t keyframe() const { return active_.length ? frame_ : 255; }

    bool learned() const { return active_.length && learned_; }
    const char* namedAction() const { return learned() ? name_ : ""; }
    void setBank(const MotionBank* bank) {
        if (state_ == State::Idle && bank_ != bank) { bank_ = bank; refreshPose_ = true; }
    }
    bool play(const char* name, uint32_t now) {
        if (!bank_ || state_ != State::Idle || !motionName(name)) return false;
        uint8_t count, loop;
        const auto* frames = bank_->find(name,count,loop);
        if (!frames) return false;
        lastLink_ = now;
        boundedWalk_ = targetReached_ = false;
        start(Action::Custom,State::Posing,now);
        active_ = {frames,count};
        learned_ = true;
        strcpy(name_,name);
        return true;
    }

    bool command(const Message& message, uint32_t now, bool requireHeartbeat = true,
                 const uint32_t* cycleTarget = nullptr, bool countedStart = false) {
        if (!isCommand(message)) return false;
        tick(now, requireHeartbeat);
        if (cycleTarget) {
            const uint32_t remaining = *cycleTarget - completedCycles_;
            if (message.kind != Kind::Walk || remaining == 0 || remaining > 100) return false;
            if (countedStart) {
                if (state_ != State::Idle) return false;
            } else if (!boundedWalk_ || cycleTarget_ != *cycleTarget || action_ != message.action) {
                return false;
            }
            boundedWalk_ = true;
            cycleTarget_ = *cycleTarget;
            targetReached_ = false;
        } else if (message.kind == Kind::Walk || message.kind == Kind::Gait || message.kind == Kind::CarpetGait ||
                   message.kind == Kind::Pose || message.kind == Kind::JointPose || message.kind == Kind::FactoryFrame) {
            boundedWalk_ = false;
            targetReached_ = false;
        }
        lastLink_ = now;
        switch (message.kind) {
            case Kind::Walk:
            case Kind::Gait:
            case Kind::CarpetGait:
                completeCycle_ = message.kind != Kind::Walk;
                walkStart_ = now;
                walkLease_ = message.value;
                if (state_ != State::Walking || action_ != message.action ||
                    carpetWalking() != (message.kind == Kind::CarpetGait)) {
                    start(message.action, State::Walking, now, message.kind == Kind::CarpetGait);
                }
                break;
            case Kind::FinishGait:
                if (completeCycle_) walkLease_ = 0;
                break;
            case Kind::Pose:
                if ((bank_ && state_ == State::Idle) || refreshPose_ || action_ != message.action || (state_ != State::Idle && state_ != State::Posing)) {
                    start(message.action, State::Posing, now);
                }
                break;
            case Kind::FactoryFrame:
            case Kind::JointPose:
                memcpy(custom_.angles, message.angles, jointCount);
                custom_.durationMs = message.value;
                start(Action::Custom, State::Posing, now);
                stance_ = message.stance;
                break;
            case Kind::Stop:
                stop(now);
                break;
            default:
                break;
        }
        return true;
    }

    void tick(uint32_t now, bool requireHeartbeat = true) {
        if (!active_.length) return;
        const bool leasedWalk = state_ == State::Walking && !completeCycle_;
        const bool needsLink = leasedWalk || state_ == State::Posing;
        if ((requireHeartbeat && needsLink && now - lastLink_ >= linkTimeoutMs) ||
            (leasedWalk && now - walkStart_ >= walkLease_)) {
            stop(now);
        }
        // Retain the 50 Hz trajectory time base across loop jitter. Bound
        // catch-up after long stalls. Factory interpolation stays unchanged.
        for (unsigned skipped = 0; ; ++skipped) {
            const auto& key = active_.frames[frame_];
            const uint32_t elapsed = now - started_;
            if (elapsed < key.durationMs) {
                for (size_t i = 0; i < sizeof(angles_); ++i) {
                    const int delta = int(key.angles[i]) - origin_[i];
                    angles_[i] = origin_[i] + delta * int(elapsed) / key.durationMs;
                }
                if (carpetWalking()) carpet_.applyBacksweep(frame_, int(elapsed), origin_, angles_);
                return;
            }
            memcpy(angles_, key.angles, sizeof(angles_));
            if (++frame_ == active_.length) {
                if (state_ != State::Walking) {
                    active_ = {nullptr, 0};
                    state_ = State::Idle;
                    return;
                }
                ++completedCycles_;
                if (boundedWalk_ && completedCycles_ == cycleTarget_) {
                    targetReached_ = true;
                    stop(now);
                    return;
                }
                // A direction press owns one complete factory program. Renewals only
                // decide whether to wrap; they never truncate or rewind a keyframe.
                if (completeCycle_ && now - walkStart_ >= walkLease_) {
                    stop(now);
                    return;
                }
                frame_ = loopAt_;
            }
            if (!learned_ || skipped >= 3) { beginFrame(now); return; }
            beginFrame(started_ + key.durationMs);
        }
    }

private:
    void beginFrame(uint32_t now) {
        memcpy(origin_, angles_, sizeof(angles_));
        started_ = now;
    }

    void start(Action action, State state, uint32_t now, bool carpet = false) {
        action_ = action;
        state_ = state;
        active_ = action == Action::Custom ? Program{&custom_, 1} : programFor(action);
        learned_ = refreshPose_ = false;
        loopAt_ = 0;
        // Boot, Stop, expiry and disconnect always have the compiled stand.
        if (bank_ && !carpet && state != State::Returning && action != Action::Custom) {
            for (const auto& a : actions) {
                if (a.action != action) continue;
                uint8_t count;
                if (auto frames = bank_->find(a.name,count,loopAt_)) {
                    active_ = {frames,count};
                    learned_ = true;
                    strcpy(name_,a.name);
                }
            }
        }
        if (carpet) {
            carpet_.prepare(active_.frames, active_.length);
            active_.frames = carpet_.frames;
        }
        stance_ = inferStance;
        frame_ = 0;
        beginFrame(now);
    }

    void stop(uint32_t now) {
        boundedWalk_ = false;
        if (state_ != State::Returning && (learned_ || state_ != State::Idle || action_ != Action::Stand)) {
            start(Action::Stand, State::Returning, now);
        }
    }

    const MotionBank* bank_ = nullptr;
    bool learned_ = false, refreshPose_ = false;
    char name_[16]{};
    uint8_t loopAt_ = 0;
    Keyframe custom_{};
    CarpetGait carpet_{};
    uint8_t stance_ = inferStance;
    uint8_t angles_[8] = {};
    uint8_t origin_[8] = {};
    Program active_{nullptr, 0};
    size_t frame_ = 0;
    uint32_t started_ = 0;
    uint32_t lastLink_ = 0;
    uint32_t completedCycles_ = 0, cycleTarget_ = 0;
    bool boundedWalk_ = false, targetReached_ = false;
    uint32_t walkStart_ = 0;
    uint16_t walkLease_ = 0;
    bool completeCycle_ = false;
    State state_ = State::Idle;
    Action action_ = Action::Zero;
};

}  // namespace spider
