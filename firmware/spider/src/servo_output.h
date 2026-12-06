#pragma once

#include "leg_channels.h"

namespace spider {

constexpr int factoryServoMinUs = 400;
constexpr int factoryServoMaxUs = 2400;
constexpr int factoryServoSpanUs = factoryServoMaxUs - factoryServoMinUs;
constexpr int servoAngleSpan = 179;

constexpr int servoPulseUs(int angle) {
    return factoryServoMinUs + (angle - 1) * factoryServoSpanUs / servoAngleSpan;
}

constexpr int firstAngleAtOrAbove(int pulseUs) {
    return 1 + ((pulseUs - factoryServoMinUs) * servoAngleSpan + factoryServoSpanUs - 1) /
                   factoryServoSpanUs;
}

struct ServoPulseLimits {
    int lowUs;
    int highUs;

    constexpr int lowAngle() const { return firstAngleAtOrAbove(lowUs); }
    constexpr int highAngle() const { return firstAngleAtOrAbove(highUs + 1) - 1; }
    constexpr bool valid() const {
        return lowUs >= factoryServoMinUs && highUs <= factoryServoMaxUs &&
               lowUs <= highUs && lowAngle() <= highAngle();
    }
};

constexpr ServoPulseLimits factoryServoLimits{factoryServoMinUs, factoryServoMaxUs};

inline ServoPulseLimits servoLimitsForChannel(size_t channel, ServoPulseLimits hipLimits) {
    for (const size_t hip : hipChannel) {
        if (channel == hip) return hipLimits;
    }
    return factoryServoLimits;
}

inline int servoTargetAngle(int angle, int trim, ServoPulseLimits limits) {
    // Clip in angle space so telemetry and leg tracking reflect the emitted pulse.
    const int trimmed = angle + trim;
    if (trimmed < limits.lowAngle()) return limits.lowAngle();
    if (trimmed > limits.highAngle()) return limits.highAngle();
    return trimmed;
}

}  // namespace spider
