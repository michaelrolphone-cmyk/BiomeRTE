#pragma once

#include "leg_channels.h"

namespace spider {

struct ServoPulseMapping {
    int at1Us;
    int at180Us;

    constexpr int pulseUs(int angle) const {
        return at1Us + (angle - 1) * (at180Us - at1Us) / 179;
    }

    constexpr bool valid() const {
        // Bounds accepted by ESP8266 Servo::attach with a first pulse in microseconds.
        return at1Us >= 200 && at180Us >= 250 && at180Us <= 3000 && at1Us < at180Us;
    }
};

constexpr ServoPulseMapping factoryServoPulses{400, 2400};

inline ServoPulseMapping servoPulsesForChannel(size_t channel, ServoPulseMapping hipPulses) {
    for (const size_t hip : hipChannel) {
        if (channel == hip) return hipPulses;
    }
    return factoryServoPulses;
}

inline int servoTargetAngle(int angle, int trim) {
    const int trimmed = angle + trim;
    if (trimmed < 1) return 1;
    if (trimmed > 180) return 180;
    return trimmed;
}

}  // namespace spider
