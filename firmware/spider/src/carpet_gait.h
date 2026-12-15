#pragma once

#include "factory_keyframes.h"
#include "leg_channels.h"
#include "spider_uart.h"

namespace spider {

struct CarpetGait {
    static constexpr size_t capacity = sizeof(forward) / sizeof(Keyframe);
    static_assert(sizeof(backward) <= sizeof(forward) && sizeof(shiftLeft) <= sizeof(forward) &&
                  sizeof(shiftRight) <= sizeof(forward) && sizeof(turnLeft) <= sizeof(forward) &&
                  sizeof(turnRight) <= sizeof(forward), "Carpet gait buffer must fit every direction");
    static constexpr int backsweepDegrees = 3;
    static constexpr int backsweepMs = 60;
    Keyframe frames[capacity];
    uint8_t support[capacity];  // Planned contacts, in leg-odometry bit order.
    uint8_t rising[capacity];   // Legs starting to lift during this factory beat.

    void prepare(const Keyframe* stock, size_t length) {
        for (size_t i = 0; i < length; ++i) {
            frames[i] = stock[i];
            support[i] = 0;
            rising[i] = 0;
            for (size_t leg = 0; leg < legCount; ++leg) {
                const size_t lift = liftChannel[leg];
                const int planted = stock[0].angles[lift];
                const int rise = stock[i].angles[lift] - planted;
                // Retain the kit's planted stance. A 20-degree lift becomes 35 degrees.
                frames[i].angles[lift] += rise * 3 / 4;
                if (i == 0 || stock[i - 1].angles[lift] != planted) continue;
                if (rise == 0) {
                    support[i] |= 1u << leg;
                    continue;
                }
                rising[i] |= 1u << leg;
                const size_t hip = hipChannel[leg];
                const int start = stock[i].angles[hip];
                if (i + 1 == length || start != stock[i - 1].angles[hip]) continue;
                // Begin the upcoming swing during lift. If the next phase lands,
                // finish the swing here and lower the foot at its new position.
                const Keyframe& next = stock[i + 1];
                const int swing = next.angles[hip] - start;
                frames[i].angles[hip] = start + (next.angles[lift] == planted ? swing : swing / 2);
            }
        }
    }

    void applyBacksweep(size_t frame, int elapsed, const uint8_t* origin, uint8_t* angles) const {
        const Keyframe& target = frames[frame];
        for (size_t leg = 0; leg < legCount; ++leg) {
            if (!(rising[frame] & (1u << leg))) continue;
            const size_t hip = hipChannel[leg];
            const int start = origin[hip], finish = target.angles[hip];
            if (start == finish) continue;  // A balancing foot lifts in place.
            // Reverse relative to this foot's own swing, including mirrored turns and sidesteps.
            const int rock = start + (finish > start ? -backsweepDegrees : backsweepDegrees);
            if (elapsed <= backsweepMs) {
                angles[hip] = start + (rock - start) * elapsed / backsweepMs;
            } else {
                angles[hip] = rock + (finish - rock) * (elapsed - backsweepMs) /
                                     (target.durationMs - backsweepMs);
            }
        }
    }
};

}  // namespace spider
