#pragma once

#include <ArduinoJson.h>
#include <cstdint>
#include <cstdio>

namespace spider {
constexpr uint8_t c3LidarAddress = 0x2b;

struct C3LidarSample {
    int64_t observedUs = 0;
    uint32_t sequence = 0, attempts = 0, errors = 0;
    bool ready = false;
    const char* error = "starting";
    int16_t distance[64] = {};
    uint8_t status[64] = {};
};

inline void writeC3Envelope(JsonDocument& packet, const char* receiverId, const char* bootId,
                            int64_t tick, uint64_t sequence) {
    char frameId[48];
    snprintf(frameId, sizeof(frameId), "%s:%lld", bootId, static_cast<long long>(tick));
    packet["schema"] = "biome.sensor_tick.v1";
    packet["frame_id"] = frameId;
    packet["receiver_id"] = receiverId;
    // Historical ingress wire role; the physical LiDAR faces forward.
    packet["camera_id"] = "rear";
    packet["boot_id"] = bootId;
    packet["capture_clock"] = "esp_timer";
    packet["capture_monotonic_us"] = tick;
    packet["capture_timestamp_semantics"] = "sensor_snapshot_tick_no_camera_frame";
    packet["image_available"] = false;
    packet["delivery_mode"] = "continuous";
    packet["sampling_mode"] = "latest_mailbox";
    packet["stream_sequence"] = sequence;
}

inline void writeC3Lidar(JsonDocument& packet, int64_t tickUs, const C3LidarSample& sample,
                         bool workerStarted) {
    auto lidar = packet["lidar"].to<JsonObject>();
    lidar["schema"] = "rover.lidar.v1";
    lidar["worker_ready"] = workerStarted;
    auto row = lidar["sensors"].to<JsonArray>().add<JsonObject>();
    row["id"] = "spider-tof-1";
    row["facing"] = "front";
    row["address_7bit"] = c3LidarAddress;
    row["resolution"] = 64;
    row["ready"] = sample.ready;
    row["sequence"] = sample.sequence;
    row["errors"] = sample.errors;
    row["error"] = workerStarted ? sample.error : "worker_unavailable";
    row["initialization_attempts"] = sample.attempts;
    row["observed_monotonic_us"] = sample.observedUs;
    const bool observed = sample.observedUs && sample.observedUs <= tickUs;
    if (observed) row["age_ms"] = (tickUs - sample.observedUs) / 1000;
    else row["age_ms"] = nullptr;
    const bool valid = sample.ready && observed && tickUs - sample.observedUs <= 500000;
    row["valid"] = valid;
    if (!valid) return;
    auto distances = row["distance_mm"].to<JsonArray>();
    auto statuses = row["target_status"].to<JsonArray>();
    for (unsigned zone = 0; zone < 64; ++zone) {
        distances.add(sample.distance[zone]);
        statuses.add(sample.status[zone]);
    }
}
}  // namespace spider
