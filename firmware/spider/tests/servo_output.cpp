#include <algorithm>
#include <cassert>
#include <cstdlib>

#include "servo_output.h"
#include "spider_uart.h"

using namespace spider;

int main() {
    constexpr ServoPulseMapping mg90d270{841, 2167};
    static_assert(mg90d270.valid(), "Expected valid hip mapping");
    static_assert(mg90d270.pulseUs(1) == 841, "Servo at logical angle 1");
    static_assert(mg90d270.pulseUs(90) == 1500, "Servo at neutral");
    static_assert(mg90d270.pulseUs(180) == 2167, "Servo at logical angle 180");
    static_assert(!ServoPulseMapping{199, 2000}.valid(), "Reject angle-valued initial pulses");
    static_assert(!ServoPulseMapping{1000, 3001}.valid(), "Reject pulses above the driver range");
    static_assert(!ServoPulseMapping{2000, 1000}.valid(), "Reject reversed endpoints");

    // Factory labels Servo1–8, mirroring the wiring and calibration API.
    constexpr size_t channels[jointCount] = {5, 4, 1, 0, 6, 7, 2, 3};
    for (size_t i = 0; i < jointCount; ++i) {
        const auto configured = servoPulsesForChannel(channels[i], mg90d270);
        const auto factory = servoPulsesForChannel(channels[i], factoryServoPulses);
        const bool hip = i % 2 == 0;
        assert(configured.at1Us == (hip ? 841 : 400));
        assert(configured.at180Us == (hip ? 2167 : 2400));
        for (int angle = 1; angle <= 180; ++angle) {
            for (int trim = -45; trim <= 45; ++trim) {
                const int stockAngle = std::max(1, std::min(180, angle + trim));
                const int stockPulse = 400 + (stockAngle - 1) * 2000 / 179;
                const int target = servoTargetAngle(angle, trim);
                assert(target == stockAngle);
                assert(factory.pulseUs(target) == stockPulse);
                const int pulse = configured.pulseUs(target);
                if (hip) {
                    assert(pulse >= 500 && pulse <= 2500);
                    // 270 degrees over 2000 us is 135 millidegrees per us.
                    const int travel = (pulse - 1500) * 135;
                    assert(std::abs(travel - (target - 90) * 1000) <= 135);
                } else {
                    assert(pulse == stockPulse);
                }
            }
        }
    }
}
