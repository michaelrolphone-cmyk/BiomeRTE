#include <cassert>
#include <cstdint>
#include "ir_remote.h"
#include "motion_engine.h"

using namespace spider;

struct Fixture {
    NecRemote remote;
    uint32_t us = 0xffff0000U;
    Message command{};
    bool full(uint32_t code) {
        us += 50000; remote.falling(us, command); // Leading mark
        us += 13500; assert(!remote.falling(us, command)); // First data mark
        bool result = false;
        for (int bit = 31; bit >= 0; --bit) {
            us += ((code >> bit) & 1U ? 2250 : 1125) + (bit % 2 ? 60 : -60);
            result = remote.falling(us, command);
            if (bit) assert(!result);
        }
        return result;
    }
    bool repeat(uint32_t gap) {
        us += gap; assert(!remote.falling(us, command));
        us += 11250; return remote.falling(us, command);
    }
};

int main() {
    Fixture fixture;
    assert(!fixture.repeat(45000));
    const uint32_t codes[] = {0xff629d, 0xffa857, 0xff22dd, 0xffc23d, 0xff6897, 0xff9867};
    for (unsigned i=0; i<6; ++i) {
        assert(fixture.full(codes[i]));
        assert(fixture.command.kind == Kind::Gait && fixture.command.action == Action(i + 1));
        assert(fixture.command.value == 220 && isCommand(fixture.command));
    }
    assert(fixture.full(0xff02fd) && fixture.command.action == Action::Zero);
    assert(fixture.full(0xff42bd) && fixture.command.action == Action::Sleep);
    assert(fixture.full(0xffb04f) && fixture.command.action == Action::Lie);
    assert(fixture.full(0xff52ad) && fixture.command.kind == Kind::Stop);
    assert(!fixture.full(0xff12ef)); // Invalid address/command or unsupported key.
    assert(!fixture.repeat(45000));

    MotionEngine motion;
    assert(fixture.full(0xff629d) && motion.command(fixture.command, 0));
    assert(fixture.repeat(42000) && motion.command(fixture.command, 110));
    motion.tick(329);
    assert(motion.state()==State::Walking);
    motion.tick(330);
    assert(motion.state()==State::Walking);
    for (uint32_t ms=331; ms<2500; ++ms) motion.tick(ms);
    assert(motion.state()==State::Returning);
    assert(!fixture.repeat(250000));
    assert(fixture.full(0xffa857));
    fixture.remote.reset(); // A socket stop clears the repeat state.
    assert(!fixture.repeat(42000));
}
