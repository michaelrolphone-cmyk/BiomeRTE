#pragma once
#include <ArduinoJson.h>
#include <cstdint>

namespace spider {
// All hardware/SH2 operations belong to the sensor worker.
bool startC3Bno();
void appendC3Bno(JsonDocument& packet, int64_t captureUs);
void handleC3BnoCommand(JsonObjectConst request, JsonObject reply);
// Call from the network loop after provisioning; the HTTP server has its own task.
void startC3BnoHttp(const char* sensorToken, const char* bootId);
void writeC3BnoSnapshot(JsonObject out, int64_t captureUs);
}  // namespace spider
