#pragma once

// Compiled only for an explicitly targeted OTA handoff image. The build binding
// contains the expected physical MAC and previous receiver ID, both public.
#include <esp_system.h>
#include <mbedtls/md.h>
#include "c3_provision.h"
#include "c3_handoff_target.h"

namespace C3Handoff {
inline void apply() {
    using namespace C3Provision;
    if (!configured() || strcmp(config.receiverId, c3PreviousReceiver)) return;
    uint8_t mac[6];
    if (esp_read_mac(mac, ESP_MAC_WIFI_STA) != ESP_OK || memcmp(mac, c3TargetMac, sizeof(mac))) return;
    Settings next = config;
    snprintf(next.receiverId, sizeof(next.receiverId), "spider-c3-%02x%02x%02x%02x%02x%02x",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
    // This OTA verifier is private to the C3 and its operator. The previous
    // sensor receiver cannot predict this token from its ingress credentials.
    char context[180];
    int size = snprintf(context, sizeof(context), "biome/spider-c3/sensor-handoff/v1|%s|%s",
                        config.receiverId, next.receiverId);
    if (size <= 0 || static_cast<size_t>(size) >= sizeof(context)) return;
    uint8_t digest[32];
    const auto info = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
    if (!info || mbedtls_md_hmac(info, reinterpret_cast<const uint8_t*>(config.otaHash),
            strlen(config.otaHash), reinterpret_cast<const uint8_t*>(context), size, digest)) return;
    memset(next.sensorToken, 0, sizeof(next.sensorToken));
    for (size_t i = 0; i < sizeof(digest); ++i) snprintf(next.sensorToken + i * 2, 3, "%02x", digest[i]);
    Preferences nvs;
    if (!nvs.begin("spider-c3", false)) return;
    bool saved = nvs.putBytes("settings-v1", &next, sizeof(next)) == sizeof(next);
    nvs.end();
    if (saved) config = next;
}
} // namespace C3Handoff
