// Dump the actual firmware's logical targets, no actuators or network.
#include <initializer_list>
#include <cstdio>
#include "motion_engine.h"
using namespace spider;

int main() {
    for (auto mode : {Kind::Gait, Kind::CarpetGait}) {
        MotionEngine engine;
        if (!engine.command({Kind::Pose, Action::Stand, 1}, 0, false)) return 1;
        engine.tick(500, false);
        for (unsigned ms = 0; ms < 4400; ms += 20) {
            if (ms % 500 == 0 &&
                !engine.command({mode, Action::Forward, ms + 2, 1000}, 500 + ms, false))
                return 2;
            engine.tick(ms + 500, false);
            std::printf("%s,%u", mode == Kind::Gait ? "factory" : "carpet", ms);
            for (int j = 0; j < 8; ++j) std::printf(",%u", unsigned(engine.angles()[j]));
            std::puts("");
        }
        engine.tick(4900, false);
        if (engine.completedWalkCycles() != 2) return 3;
    }
}
