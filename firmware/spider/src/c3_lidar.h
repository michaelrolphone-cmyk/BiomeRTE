#pragma once

#include <ArduinoJson.h>

namespace spider {
bool startC3Lidar();
void appendC3Lidar(JsonDocument& packet, int64_t tickUs);
}
