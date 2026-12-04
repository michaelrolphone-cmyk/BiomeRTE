#pragma once

#include "factory_keyframes.h"
#include "leg_channels.h"
#include "spider_uart.h"

namespace spider {

struct CarpetGait {
    static constexpr size_t length = sizeof(forward) / sizeof(forward[0]);
    static_assert(length == sizeof(backward) / sizeof(backward[0]), "Fore/aft gait lengths differ");
    Keyframe frames[length];
    uint8_t support[length];  // Planned contacts, in leg-odometry bit order.

    void prepare(Action direction) {
        const Keyframe* stock = direction == Action::Forward ? forward : backward;
        for (size_t i = 0; i < length; ++i) {
            frames[i] = stock[i];
            support[i] = 0;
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
};

}  // namespace spider
