#pragma once

#include <stddef.h>

namespace spider {

// Front right, rear right, front left, rear left, in actuator GPIO array order.
constexpr size_t legCount = 4;
constexpr size_t hipChannel[legCount] = {1, 2, 5, 6};
constexpr size_t liftChannel[legCount] = {0, 3, 4, 7};

}  // namespace spider
