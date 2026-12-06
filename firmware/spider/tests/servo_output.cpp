#include <algorithm>
#include <cassert>

#include "servo_output.h"
#include "spider_uart.h"

using namespace spider;

int main() {
    constexpr ServoPulseLimits limits{1000, 2000};
    static_assert(limits.valid(), "Expected valid hip limits");
    static_assert(!ServoPulseLimits{399, 2000}.valid(), "Reject pulses below the factory range");
    static_assert(!ServoPulseLimits{1000, 2401}.valid(), "Reject pulses above the factory range");
    static_assert(!ServoPulseLimits{2000, 1000}.valid(), "Reject reversed endpoints");
    static_assert(!ServoPulseLimits{1000, 1002}.valid(), "Reject ranges without a representable angle");

    // Factory labels Servo1–8, mirroring the wiring and calibration API.
    constexpr size_t channels[jointCount] = {5, 4, 1, 0, 6, 7, 2, 3};
    for (size_t i = 0; i < jointCount; ++i) {
        const auto configured = servoLimitsForChannel(channels[i], limits);
        const auto factory = servoLimitsForChannel(channels[i], factoryServoLimits);
        const bool hip = i % 2 == 0;
        assert(configured.lowUs == (hip ? 1000 : 400));
        assert(configured.highUs == (hip ? 2000 : 2400));
        for (int angle = 1; angle <= 180; ++angle) {
            for (int trim = -45; trim <= 45; ++trim) {
                const int stockAngle = std::max(1, std::min(180, angle + trim));
                const int stockPulse = 400 + (stockAngle - 1) * 2000 / 179;
                assert(servoPulseUs(servoTargetAngle(angle, trim, factory)) == stockPulse);

                const int target = servoTargetAngle(angle, trim, configured);
                const int pulse = servoPulseUs(target);
                assert(pulse >= configured.lowUs && pulse <= configured.highUs);
                if (!hip || (stockPulse >= 1000 && stockPulse <= 2000)) assert(pulse == stockPulse);
                if (hip && stockPulse < 1000) assert(pulse == 1003);
                if (hip && stockPulse > 2000) assert(pulse == 1997);
            }
        }
    }
}
