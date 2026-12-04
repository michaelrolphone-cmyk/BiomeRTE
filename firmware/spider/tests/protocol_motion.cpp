#include <cstdlib>
#include <array>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <limits>

#include "control.h"
#include "motion_engine.h"

using namespace spider;

static void verifyWire() {
    assert(crc16(reinterpret_cast<const uint8_t*>("123456789"), 9) == 0x29b1);
    Decoder decoder;
    Message received{};
    const Message original{Kind::Walk, Action::Forward, 0x7e7d1100, 400};
    uint8_t bytes[maxWireSize];
    const size_t length = encode(original, bytes);
    assert(!decoder.feed(0xa5, received));
    for (size_t i = 0; i < length; ++i) {
        assert(decoder.feed(bytes[i], received) == (i == length - 1));
    }
    assert(received.kind == original.kind && received.action == original.action &&
           received.sequence == original.sequence && received.value == original.value);
    assert(!isCommand({Kind::Walk, Action::Zero, 1, 100}));
    assert(!isCommand({Kind::Walk, Action::Forward, 1, 1001}));
    assert(!isCommand({Kind::Stop, Action::Forward, 1, 0}));

    for (size_t i = 0; i < length; ++i) {
        assert(!decoder.feed(i == 2 ? bytes[i] ^ 1 : bytes[i], received));
    }
    assert(!decoder.feed(delimiter, received));
    for (int i = 0; i < 200; ++i) assert(!decoder.feed(7, received));
    for (size_t i = 0; i < length; ++i) {
        assert(decoder.feed(bytes[i], received) == (i == length - 1));
    }
}

static void verifyGaits() {
    const std::array<Action, 6> walks = {Action::Forward, Action::Backward, Action::ShiftLeft,
                                        Action::ShiftRight, Action::TurnLeft, Action::TurnRight};
    for (const auto action : walks) {
        MotionEngine motion;
        assert(motion.command({Kind::Walk, action, 1, 400}, 0));
        const Program expected = programFor(action);
        uint32_t now = 0;
        for (int repeat = 0; repeat < 2; ++repeat) {
            for (size_t step = 0; step < expected.length; ++step) {
                now += expected.frames[step].durationMs;
                // Repeating the same walk renews it and preserves the gait phase.
                assert(motion.command({Kind::Walk, action, 1, 400}, now));
                assert(std::memcmp(motion.angles(), expected.frames[step].angles, 8) == 0);
            }
        }
        motion.tick(now + linkTimeoutMs - 1);
        assert(motion.state() == State::Walking);
        motion.tick(now + linkTimeoutMs);
        assert(motion.state() == State::Returning);
        motion.tick(now + linkTimeoutMs + stand[0].durationMs);
        assert(motion.state() == State::Idle && motion.action() == Action::Stand);
        assert(std::memcmp(motion.angles(), stand[0].angles, 8) == 0);
    }
}

static void verifyCompleteCycles() {
    for (auto action : {Action::Forward, Action::Backward, Action::ShiftLeft,
                        Action::ShiftRight, Action::TurnLeft, Action::TurnRight}) {
        const auto gait = programFor(action);
        MotionEngine tap;
        assert(tap.command({Kind::Gait, action, 1, 100}, 0));
        assert(tap.command({Kind::FinishGait, Action::None}, 25));
        uint32_t time = 0;
        for (size_t i=0; i<gait.length; ++i) {
            assert(tap.keyframe()==i && tap.action()==action);
            time += gait.frames[i].durationMs;
            tap.tick(time);
            assert(std::memcmp(tap.angles(), gait.frames[i].angles, jointCount)==0);
        }
        assert(tap.state()==State::Returning);
        assert(tap.completedWalkCycles()==1);
        tap.tick(time + stand[0].durationMs);
        assert(tap.state()==State::Idle && tap.action()==Action::Stand);
        MotionEngine hold;
        for (uint32_t t=0; t<time*2+100; ++t) {
            if (t%150==0) assert(hold.command({Kind::Gait,action,1,350},t));
            hold.tick(t);
            assert(hold.keyframe()==(t/200)%gait.length && hold.state()==State::Walking);
        }
        assert(hold.completedWalkCycles()==2);
        assert(hold.command({Kind::Stop,Action::None},time*2+100));
        assert(hold.state()==State::Returning);
    }
}

static void verifyBoundedWalk() {
    const Message walk{Kind::Walk, Action::Forward, 1, 320};
    const uint32_t goal = 10, wrongGoal = 11, tooFar = 101, zero = 0;
    MotionEngine motion;
    assert(!motion.command(walk, 0, false, &goal, false));
    assert(!motion.command(walk, 0, false, &tooFar, true));
    assert(!motion.command(walk, 0, false, &zero, true));
    assert(motion.command(walk, 0, false, &goal, true));
    assert(!motion.command(walk, 1, false, &goal, true));
    assert(!motion.command(walk, 1, false, &wrongGoal, false));
    const Message turn{Kind::Walk, Action::TurnRight, 2, 320};
    assert(!motion.command(turn, 1, false, &goal, false));
    uint32_t cycleMs = 0;
    for (const auto& frame : forward) cycleMs += frame.durationMs;
    const uint32_t finish = goal * cycleMs;
    for (uint32_t now = 1; now <= finish + cycleMs; ++now) {
        if (now % 100 == 0 && now < finish) assert(motion.command(walk, now, false, &goal));
        // The final 320 ms renewal crosses the target. The host may stay silent indefinitely.
        motion.tick(now, false);
        if (now == finish) {
            assert(motion.state() == State::Returning && motion.action() == Action::Stand);
            assert(motion.reachedWalkTarget() && motion.completedWalkCycles() == goal);
        }
    }
    const uint32_t now = finish + cycleMs;
    assert(motion.state() == State::Idle && motion.completedWalkCycles() == goal);
    assert(!motion.command(walk, now, false, &goal));
    assert(!motion.command(walk, now, false, &goal, true));
    assert(motion.command({Kind::Stop, Action::None}, now, false));
    assert(motion.reachedWalkTarget());
    assert(motion.command(walk, now, false, &wrongGoal, true));
    motion.tick(now + 320, false);  // Lost lease stops an incomplete walk.
    assert(!motion.reachedWalkTarget() && motion.state() == State::Returning);
    motion.tick(now + 320 + stand[0].durationMs, false);
    assert(!motion.command(walk, now + 1000, false, &wrongGoal));
    assert(motion.command(walk, now + 1000, false));  // Legacy streaming still works.
}

static void verifyStopsAndPoses() {
    MotionEngine motion;
    const auto wrap = std::numeric_limits<uint32_t>::max() - 50;
    assert(motion.command({Kind::Walk, Action::Forward, 1, 100}, wrap));
    assert(motion.command({Kind::Probe, Action::None, 2, 0}, 15));
    motion.tick(48);
    assert(motion.state() == State::Walking);
    motion.tick(49);
    assert(motion.state() == State::Returning);
    motion.tick(600);
    assert(motion.state() == State::Idle);

    assert(motion.command({Kind::Pose, Action::Sleep, 3, 0}, 1000));
    for (uint32_t now = 1100; now <= 3000; now += 100) {
        assert(motion.command({Kind::Probe, Action::None, now, 0}, now));
    }
    assert(motion.state() == State::Idle && motion.action() == Action::Sleep);
    assert(std::memcmp(motion.angles(), sleep[3].angles, 8) == 0);
    motion.tick(5000);
    assert(motion.action() == Action::Sleep); // A completed static pose is held.

    assert(motion.command({Kind::Walk, Action::TurnRight, 4, 400}, 5000));
    assert(motion.command({Kind::Stop, Action::None, 5, 0}, 5050));
    assert(motion.state() == State::Returning && motion.action() == Action::Stand);
    assert(motion.command({Kind::Stop, Action::None, 6, 0}, 5240));
    motion.tick(5550);
    assert(motion.state() == State::Idle); // A repeated stop can't restart centering.
    assert(motion.command({Kind::Pose, Action::Lie, 7, 0}, 5600));
    motion.tick(5850);
    assert(motion.state() == State::Returning);
}

static void verifyCarpetGaits() {
    // Known advancing beats and hip targets for FR, RR, FL, RL in each kit program.
    struct Expected {
        Action direction;
        size_t beats;
        uint8_t advancing[4];
        uint8_t hipAtPeak[4];
    };
    const Expected cases[] = {
        {Action::Forward,    11, {6, 3, 9, 1}, {90, 115, 90, 45}},
        {Action::Backward,   11, {1, 9, 3, 6}, {45, 90, 112, 90}},
        {Action::ShiftLeft,  11, {3, 1, 6, 9}, {112, 45, 90, 90}},
        {Action::ShiftRight, 11, {9, 6, 1, 3}, {90, 90, 45, 112}},
        {Action::TurnLeft,    8, {1, 4, 4, 1}, {112, 112, 112, 112}},
        {Action::TurnRight,   8, {4, 1, 1, 4}, {68, 68, 68, 68}},
    };
    for (const auto& expected : cases) {
        const Program stock = programFor(expected.direction);
        assert(stock.length == expected.beats);
        MotionEngine tap;
        assert(tap.command({Kind::CarpetGait, expected.direction, 1, 350}, 0));
        for (size_t frame = 0; frame < stock.length; ++frame) {
            assert(tap.keyframe() == frame);
            uint8_t start[jointCount];
            memcpy(start, tap.angles(), sizeof(start));
            unsigned contact = 0;
            for (size_t leg = 0; leg < legCount; ++leg) {
                const auto lift = liftChannel[leg];
                if (frame && stock.frames[frame-1].angles[lift] == stock.frames[0].angles[lift] &&
                    stock.frames[frame].angles[lift] == stock.frames[0].angles[lift])
                    contact |= 1u << leg;
            }
            assert(tap.stance() == contact);
            for (int ms = 10; ms <= 200; ms += 10) {
                tap.tick(frame * 200 + ms);
                if (frame == 0 && ms == 20) assert(tap.command({Kind::FinishGait, Action::None}, 20));
                for (size_t leg = 0; leg < legCount; ++leg) {
                    const auto hip = hipChannel[leg], lift = liftChannel[leg];
                    const int planted = stock.frames[0].angles[lift];
                    const int rise = int(stock.frames[frame].angles[lift]) - planted;
                    const int high = planted + rise + rise * 3 / 4;
                    assert(tap.angles()[lift] == start[lift] + (high - start[lift]) * ms / 200);
                    if (frame == expected.advancing[leg]) {
                        const int end = expected.hipAtPeak[leg];
                        const int sign = end > start[hip] ? 1 : -1;
                        const int advance = sign * (int(tap.angles()[hip]) - start[hip]);
                        if (ms == 20) assert(advance == -1);
                        if (ms == 40) assert(advance == -2);
                        if (ms == 60) {
                            assert(advance == -3);
                            assert(std::abs(int(tap.angles()[lift]) - planted) == 10);
                        }
                        if (ms == 130) assert(advance > 0);
                        if (ms == 200) {
                            assert(tap.angles()[hip] == end);
                            assert(std::abs(high - planted) == 35);
                        }
                    } else {
                        const int end = stock.frames[frame].angles[hip];
                        assert(tap.angles()[hip] == start[hip] + (end - start[hip]) * ms / 200);
                    }
                }
            }
        }
        assert(tap.completedWalkCycles() == 1 && !tap.carpetWalking() && tap.state() == State::Returning);
        assert(memcmp(tap.angles(), stock.frames[0].angles, jointCount) == 0);
        tap.tick(stock.length * 200 + 500);
        assert(tap.state() == State::Idle && memcmp(tap.angles(), stand[0].angles, jointCount) == 0);
    }

    MotionEngine held;
    for (uint32_t ms = 0; ms <= 2600; ms += 10) {
        if (ms % 150 == 0) assert(held.command({Kind::CarpetGait, Action::Forward, 1, 350}, ms));
        held.tick(ms);
    }
    assert(held.carpetWalking() && held.completedWalkCycles() == 1 && held.keyframe() == 2);
    assert(held.command({Kind::Stop, Action::None}, 2601));
    assert(!held.carpetWalking() && held.state() == State::Returning);
    assert(held.command({Kind::CarpetGait, Action::Forward, 1, 350}, 3100));
    assert(held.command({Kind::Gait, Action::Forward, 2, 350}, 3110));
    assert(!held.carpetWalking() && held.stance() == inferStance && held.keyframe() == 0);
    assert(held.command({Kind::CarpetGait, Action::ShiftRight, 2, 350}, 3120));
    assert(held.command({Kind::CarpetGait, Action::TurnRight, 3, 350}, 3130));
    for (uint32_t ms = 3140; ms <= 4730; ms += 10) held.tick(ms);
    assert(held.state() == State::Returning && held.completedWalkCycles() == 2);
    assert(!held.command({Kind::CarpetGait, Action::Stand, 4, 350}, 4730));
    assert(!held.command({Kind::CarpetGait, Action::Forward, 4, 0}, 4730));
}

static void verifyCommandLeases() {
    CommandGate gate;
    const Intent walk{Kind::Walk, Action::Forward, 1, 100, 400100};
    assert(!gate.accept(walk, 99));
    assert(!gate.accept(walk, 400100));
    assert(gate.accept(walk, 100));
    assert(!gate.accept(walk, 101));
    assert(!gate.accept({Kind::Walk, Action::Forward, 2, 100, 1000101}, 100));
    assert(!gate.accept({Kind::Walk, Action::Sleep, 2, 100, 200}, 100));
    assert(!gate.accept({Kind::Pose, Action::Forward, 2, 100, 200}, 100));
    assert(!gate.accept({Kind::Stop, Action::Lie, 2, 100, 200}, 100));
    assert(gate.accept({Kind::Stop, Action::None, 2, 100, 200}, 100));
    gate.reset();
    assert(gate.accept(walk, 101));
}

int main() {
    verifyWire();
    verifyGaits();
    verifyCompleteCycles();
    verifyCarpetGaits();
    verifyBoundedWalk();
    verifyStopsAndPoses();
    verifyCommandLeases();
}
