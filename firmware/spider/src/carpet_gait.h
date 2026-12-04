#pragma once

#include "factory_keyframes.h"
#include "leg_channels.h"
#include "spider_uart.h"

namespace spider {

// One foot advances at a time. Once all four have been planted ahead of
// the body, the common return of the hips moves the body over the feet.
struct CarpetGait {
    static constexpr size_t length = 1 + 5 * legCount + 1;
    Keyframe frames[length];
    uint8_t support[length];  // Planned contacts, in leg-odometry bit order.

    void prepare(Action direction) {
        constexpr uint8_t planted[jointCount] = {65, 90, 90, 115, 115, 90, 90, 65};
        constexpr uint8_t lifted[legCount] = {105, 75, 75, 105};
        constexpr size_t footfall[legCount] = {3, 2, 1, 0};  // LH, LF, RH, RF.
        constexpr uint8_t allFeet = (1u << legCount) - 1;
        Keyframe pose{};
        memcpy(pose.angles, planted, sizeof(planted));
        size_t index = 0;
        auto append = [&](uint16_t duration, uint8_t feet) {
            pose.durationMs = duration;
            frames[index] = pose;
            support[index++] = feet;
        };

        // Contact is unknown when entering from another pose or gait.
        append(300, 0);
        for (size_t leg : footfall) {
            const uint8_t threeFeet = allFeet & ~(1u << leg);
            const size_t lift = liftChannel[leg];
            pose.angles[lift] = lifted[leg];
            append(400, threeFeet);
            append(80, threeFeet);  // Settle at full lift before swinging.
            const int forwardSwing = leg < 2 ? 20 : -20;  // Mirrored hips.
            pose.angles[hipChannel[leg]] = 90 + (direction == Action::Forward ? forwardSwing : -forwardSwing);
            append(260, threeFeet);
            pose.angles[lift] = planted[lift];
            append(400, threeFeet);  // Keep the hip still while lowering.
            append(80, allFeet);
        }
        memcpy(pose.angles, planted, sizeof(planted));
        append(320, allFeet);
    }
};

}  // namespace spider
