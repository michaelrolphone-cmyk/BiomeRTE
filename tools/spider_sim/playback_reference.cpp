// Read an MB01 bank and replay it with the real firmware engine on host ticks.
#include <fstream>
#include <iostream>
#include <memory>
#include <string>
#include <vector>
#include "motion_engine.h"

int main(int argc, char** argv) {
    using namespace spider;
    if (argc != 5) return 2;
    std::ifstream input(argv[1], std::ios::binary);
    std::vector<char> bytes((std::istreambuf_iterator<char>(input)), {});
    auto bank = std::make_unique<MotionBank>();
    if (bytes.size() > sizeof(*bank)) return 3;
    memcpy(bank.get(), bytes.data(), bytes.size());
    if (!bank->valid(bytes.size())) return 4;
    const std::string name(argv[2]);
    const bool walking = std::stoi(argv[3]);
    const uint32_t cycles = std::stoul(argv[4]);
    Action action = Action::None;
    for (const auto& a : actions) if (name == a.name) action = a.action;
    MotionEngine engine;
    if (!engine.command({Kind::Pose, Action::Stand}, 0, false)) return 5;
    engine.tick(500, false);
    engine.setBank(bank.get());
    if (walking) {
        if (!isWalk(action) || !engine.command({Kind::Walk, action, 0, 1000}, 500,
                false, cycles ? &cycles : nullptr, bool(cycles))) return 6;
    } else if (!engine.play(name.c_str(), 500)) return 7;
    uint32_t t;
    while (std::cin >> t) {
        if (t && walking && engine.state() == State::Walking) {
            // command() ticks before renewing; expiry at a bounded cycle may
            // legitimately make this renewal return false.
            engine.command({Kind::Walk, action, 0, 1000}, 500 + t,
                           false, cycles ? &cycles : nullptr, false);
        } else engine.tick(500 + t, false);
        std::cout << t;
        for (size_t i = 0; i < 8; ++i) std::cout << ',' << int(engine.angles()[i]);
        std::cout << ',' << int(engine.state()) << ',' << int(engine.keyframe())
                  << ',' << engine.completedWalkCycles() << '\n';
    }
}
