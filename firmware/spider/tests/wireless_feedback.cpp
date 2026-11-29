#include <cassert>
#include "../src/wireless_motion.h"

int main() {
    using namespace spider;
    WirelessFeedback feedback;
    feedback.connected(0);
    assert(feedback.due(50, 50));
    assert(feedback.next(50) == 1);
    // No status ACK, zero retries when nothing has come from the peer.
    assert(!feedback.due(5000, 50));
    feedback.peerReceived();
    assert(feedback.due(5000, 50));
    assert(feedback.next(5000) == 2);
    feedback.acknowledge(1);  // A superseded tick cannot unblock the new one.
    assert(!feedback.due(5090, 50));
    feedback.acknowledge(2);
    assert(feedback.due(5090, 50));
    assert(feedback.next(5090) == 3);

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
