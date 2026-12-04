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
    // In factory GPIO order the two right hip servos advance in the opposite
    // direction from the left pair. Each foot has its own advancing beat.
    const size_t forwardBeat[] = {6, 3, 9, 1};
    const size_t backwardBeat[] = {1, 9, 3, 6};
    for (auto direction : {Action::Forward, Action::Backward}) {
        const bool forwards = direction == Action::Forward;
        const auto* stock = forwards ? forward : backward;
        const auto* advancingBeat = forwards ? forwardBeat : backwardBeat;
        MotionEngine tap;
        assert(tap.command({Kind::CarpetGait, direction, 1, 350}, 0));
        assert(tap.command({Kind::FinishGait, Action::None}, 20));
        int minHip[4] = {90, 90, 90, 90}, maxHip[4] = {90, 90, 90, 90};
        for (size_t frame = 0; frame < 11; ++frame) {
            assert(tap.keyframe() == frame);
            uint8_t start[jointCount];
            memcpy(start, tap.angles(), sizeof(start));
            unsigned contact = 0;
            for (size_t leg = 0; leg < legCount; ++leg) {
                const size_t lift = liftChannel[leg];
                if (frame && stock[frame-1].angles[lift] == stock[0].angles[lift]
                          && stock[frame].angles[lift] == stock[0].angles[lift])
                    contact |= 1u << leg;
            }
            assert(tap.stance() == contact);
            for (int elapsed = 10; elapsed <= 200; elapsed += 10) {
                tap.tick(static_cast<uint32_t>(frame * 200 + elapsed));
                for (size_t leg = 0; leg < legCount; ++leg) {
                    const size_t lift = liftChannel[leg], hip = hipChannel[leg];
                    const int liftSign = stock[0].angles[lift] == 70 ? 1 : -1;
                    const int swingSign = (leg < 2) == forwards ? 1 : -1;
                    if (frame == advancingBeat[leg] && elapsed == 50) {
                        assert(liftSign * (int(tap.angles()[lift]) - start[lift]) >= 8);
                        assert(swingSign * (int(tap.angles()[hip]) - start[hip]) >= 5);
                    }
                    if (contact & (1u << leg)) {
                        assert(tap.angles()[lift] == stock[0].angles[lift]);
                        const int delta = int(stock[frame].angles[hip]) - start[hip];
                        assert(tap.angles()[hip] == start[hip] + delta * elapsed / 200);
                    }
                    if (elapsed == 200) {
                        const bool raised = stock[frame].angles[lift] != stock[0].angles[lift];
                        assert(tap.angles()[lift] == stock[0].angles[lift] + (raised ? 35 * liftSign : 0));
                        const int angle = tap.angles()[hip];
                        if (angle < minHip[leg]) minHip[leg] = angle;
                        if (angle > maxHip[leg]) maxHip[leg] = angle;
                        if (frame != advancingBeat[leg]) assert(angle == stock[frame].angles[hip]);
                    }
                }
            }
        }
        for (size_t leg = 0; leg < legCount; ++leg) {
            assert(maxHip[leg] - minHip[leg] == (forwards && leg < 2 ? 51 : 45));
        }
        assert(tap.completedWalkCycles() == 1 && !tap.carpetWalking() && tap.state() == State::Returning);
        assert(memcmp(tap.angles(), stock[0].angles, jointCount) == 0);
        tap.tick(2700);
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
    assert(!held.command({Kind::CarpetGait, Action::ShiftRight, 2, 350}, 3120));
    assert(!held.command({Kind::CarpetGait, Action::Forward, 2, 0}, 3120));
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
