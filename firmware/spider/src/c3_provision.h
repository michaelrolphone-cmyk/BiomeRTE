#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>
#include <ArduinoOTA.h>
#include <Preferences.h>
#include <WiFi.h>

// Owned by the C3 Arduino loop. A single NVS blob commits all connection fields together.
namespace C3Provision {
struct Settings {
    char ssid[33];
    char wifiPassword[65];
    char host[254];
    uint16_t port;
    char receiverId[96];
    char sensorToken[193];
    char otaHash[33];
};

static Settings config{};
static bool enrolled = false;
static bool otaStarted = false;

inline bool configured() { return enrolled; }

inline void begin() {
    Preferences prefs;
    if (prefs.begin("spider-c3", true)) {
        enrolled = prefs.getBytesLength("settings-v1") == sizeof(config) &&
                   prefs.getBytes("settings-v1", &config, sizeof(config)) == sizeof(config);
        prefs.end();
    }
}

template <size_t N>
bool readField(JsonObjectConst source, const char *key, char (&dest)[N], size_t minimum) {
    const JsonString value = source[key].as<JsonString>();
    if (value.isNull() || value.size() < minimum || value.size() >= N) return false;
    for (size_t i = 0; i < value.size(); ++i) {
        const uint8_t ch = static_cast<uint8_t>(value.c_str()[i]);
        if (ch < 32 || ch == 127) return false;
    }
    memcpy(dest, value.c_str(), value.size() + 1);
    return true;
}

inline bool save(const char *json) {
    JsonDocument doc;
    if (deserializeJson(doc, json, DeserializationOption::NestingLimit(2))) return false;
    JsonObjectConst obj = doc.as<JsonObjectConst>();
    Settings next{};
    if (!readField(obj, "ssid", next.ssid, 1) ||
        !readField(obj, "wifi_password", next.wifiPassword, 0) ||
        !readField(obj, "host", next.host, 1) ||
        !readField(obj, "receiver_id", next.receiverId, 1) ||
        !readField(obj, "sensor_token", next.sensorToken, 32) ||
        !readField(obj, "ota_md5", next.otaHash, 32) ||
        !obj["port"].is<uint16_t>()) return false;
    next.port = obj["port"].as<uint16_t>();
    if (next.port == 0) return false;
    for (const char *p = next.otaHash; *p; ++p)
        if (!strchr("0123456789abcdef", *p)) return false;

    Preferences prefs;
    if (!prefs.begin("spider-c3", false)) return false;
    const bool written = prefs.putBytes("settings-v1", &next, sizeof(next)) == sizeof(next);
    prefs.end();
    return written;
}

inline void command(const char *line) {
    constexpr char probe[] = "SPIDER-C3-IDENTIFY ";
    constexpr char provision[] = "SPIDER-C3-PROVISION ";
    if (strncmp(line, probe, sizeof(probe) - 1) == 0) {
        const char *nonce = line + sizeof(probe) - 1;
        if (strlen(nonce) == 16 && strspn(nonce, "0123456789abcdef") == 16)
            Serial.printf("SPIDER-C3 READY %s\n", nonce);
    } else if (strncmp(line, provision, sizeof(provision) - 1) == 0) {
        if (save(line + sizeof(provision) - 1)) {
            Serial.println("SPIDER-C3 SAVED");
            Serial.flush();
            delay(100);
            ESP.restart();
        } else {
            Serial.println("SPIDER-C3 REJECTED");
        }
    }
}

inline void poll() {
    static char line[2048];
    static size_t used = 0;
    static bool overflow = false;
    // Bound each pass so a continuously active USB console cannot starve the sensor socket.
    for (unsigned count = 0; count < 256 && Serial.available() > 0; ++count) {
        const int c = Serial.read();
        if (c == '\n') {
            if (!overflow) {
                line[used] = '\0';
                command(line);
            }
            memset(line, 0, used);
            used = 0;
            overflow = false;
        } else if (c != '\r' && c >= 0) {
            if (used < sizeof(line) - 1) line[used++] = static_cast<char>(c);
            else overflow = true;
        }
    }
    if (enrolled && WiFi.status() == WL_CONNECTED) {
        if (!otaStarted) {
            ArduinoOTA.setHostname("spider-sensors-c3");
            ArduinoOTA.setPasswordHash(config.otaHash);
            ArduinoOTA.begin();
            otaStarted = true;
        }
        ArduinoOTA.handle();
    } else if (otaStarted) {
        ArduinoOTA.end();
        otaStarted = false;
    }
}
}  // namespace C3Provision
