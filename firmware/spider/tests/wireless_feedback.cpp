#include <cassert>
#include "../src/wireless_motion.h"

int main() {
    using namespace spider;
    WirelessFeedback feedback;
    feedback.connected(0);
    assert(!feedback.sampleDue(49, 50));
    assert(feedback.sampleDue(50, 50) && feedback.sequence() == 1);
    // An unresponsive observer can hold every ACK for seconds. Capture keeps
    // its 50 ms cadence, and a delayed loop never emits a catch-up burst.
    assert(feedback.sampleDue(100, 50) && feedback.sequence() == 2);
    assert(feedback.sampleDue(2699, 50) && feedback.sequence() == 53);
    assert(!feedback.sampleDue(2699, 50));
    assert(feedback.sampleDue(2700, 50) && feedback.sequence() == 54);
    feedback.connected(UINT32_MAX - 24);
    assert(feedback.sampleDue(25, 50) && feedback.sequence() == 1);

    MotionEngine motion;
    assert(motion.command({Kind::Walk, Action::Forward, 1, 400}, 0));
    for (uint32_t now = 10; now < 400; now += 10) {
        tickWirelessMotion(motion, now, true);
        assert(motion.state() == State::Walking);
    }
    tickWirelessMotion(motion, 400, true);
    assert(motion.state() != State::Walking);
    Message pose{Kind::JointPose, Action::Custom, 2, 3000};
    pose.stance = 0;
    for (auto& angle : pose.angles) angle = 90;
    assert(motion.command(pose, 500));
    // No telemetry, command or loop execution during a stalled write.
    for (uint32_t now = 2400; now < 3500; now += 10) {
        tickWirelessMotion(motion, now, true);
        assert(motion.state() == State::Posing);
    }
    tickWirelessMotion(motion, 3500, true);
    assert(motion.state() == State::Idle);
    assert(motion.command(pose, 4000));
    assert(motion.command({Kind::Stop, Action::None}, 4070)); // confirmed disconnect
    assert(motion.state() != State::Posing);
}
