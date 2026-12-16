#include <iostream>
#include "c3_wire.h"

int main() {
    constexpr int64_t tick = 1234567;
    spider::C3LidarSample grid;
    for (unsigned i = 0; i < 64; ++i) {
        grid.distance[i] = 1000 + i;
        grid.status[i] = 5;
    }
    for (auto observed : {tick - 10000, tick - 500001, tick + 1, int64_t(0)}) {
        grid.observedUs = observed;
        grid.ready = observed != 0;
        JsonDocument packet;
        spider::writeC3Envelope(packet, "spider-sensor-fixture", "boot123", tick, 42);
        spider::writeC3Lidar(packet, tick, grid, grid.ready);
        packet["served_monotonic_us"] = tick + 100;
        serializeJson(packet, std::cout);
        std::cout << '\n';
    }
}
