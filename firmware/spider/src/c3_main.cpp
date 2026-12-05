#include <Arduino.h>
#include <ArduinoJson.h>
#include <Update.h>
#include <WebSocketsClient.h>
#include <WiFi.h>
#include <esp_timer.h>

#include "c3_bno.h"
#include "c3_lidar.h"
#include "c3_provision.h"
#include "c3_wire.h"
#ifdef SPIDER_C3_HANDOFF
#include "c3_handoff.h"
#endif

namespace {
constexpr int64_t publishPeriodUs = 50000;
constexpr int64_t clockTimeoutUs = 5000000;
WebSocketsClient sensors;
char bootId[17];
bool connected = false, synchronizedClock = false;
int64_t lastClockUs = 0, lastPublishUs = 0;
uint64_t sequence = 0;

bool sendDocument(const JsonDocument& document) {
    // A failed allocation must never turn a partially serialized packet into telemetry.
    if (document.overflowed()) return false;
    const size_t bytes = measureJson(document);
    String payload;
    if (!payload.reserve(bytes) || serializeJson(document, payload) != bytes) return false;
    return sensors.sendTXT(payload);
}

void socketEvent(WStype_t type, uint8_t* data, size_t size) {
    if (type == WStype_CONNECTED || type == WStype_DISCONNECTED) {
        connected = type == WStype_CONNECTED;
        synchronizedClock = false;
        lastClockUs = esp_timer_get_time();
        return;
    }
    if (type != WStype_TEXT || !connected || size > 1024) return;
    const int64_t received = esp_timer_get_time();
    JsonDocument request;
    if (deserializeJson(request, data, size, DeserializationOption::NestingLimit(3))) return;
    const char* kind = request["type"] | "";
    JsonDocument reply;
    if (!strcmp(kind, "clock")) {
        const char* id = request["id"] | "";
        if (!id[0] || strlen(id) > 64) return;
        reply["type"] = "clock";
        reply["id"] = id;
        reply["boot_id"] = bootId;
        reply["received_monotonic_us"] = received;
        reply["served_monotonic_us"] = esp_timer_get_time();
        if (sendDocument(reply)) {
            lastClockUs = received;
            synchronizedClock = true;
        } else sensors.disconnect();
    } else if (!strcmp(kind, "bno")) {
        spider::handleC3BnoCommand(request.as<JsonObjectConst>(), reply.to<JsonObject>());
        reply["type"] = "bno";
        if (!sendDocument(reply)) sensors.disconnect();
    }
}

void publish(int64_t tick) {
    JsonDocument packet;
    spider::writeC3Envelope(packet, C3Provision::config.receiverId, bootId, tick, ++sequence);
    spider::appendC3Lidar(packet, tick);
    spider::appendC3Bno(packet, tick);
    packet["served_monotonic_us"] = esp_timer_get_time();
    if (!sendDocument(packet)) sensors.disconnect();
}

void socketWorker(void*) {
    const auto& config = C3Provision::config;
    sensors.begin(config.host, config.port, "/sensors", "");
    String authorization = String("Sensor ") + config.sensorToken;
    sensors.setAuthorization(authorization.c_str());
    sensors.setReconnectInterval(1000);
    sensors.onEvent(socketEvent);
    for (;;) {
        if (WiFi.status() != WL_CONNECTED || Update.isRunning()) {
            if (connected) sensors.disconnect();
            delay(50);
            continue;
        }
        sensors.loop();
        const int64_t now = esp_timer_get_time();
        if (connected && now - lastClockUs > clockTimeoutUs) {
            sensors.disconnect();
        } else if (synchronizedClock && now - lastPublishUs >= publishPeriodUs) {
            // Take just the latest snapshot. Missed slots are never replayed.
            lastPublishUs = now;
            publish(now);
        }
        delay(2);
    }
}
}  // namespace

void setup() {
    Serial.setRxBufferSize(2048);
    Serial.begin(115200);
    C3Provision::begin();
#ifdef SPIDER_C3_HANDOFF
    C3Handoff::apply();
#endif
    if (!C3Provision::configured()) {
        Serial.println("Spider ESP32-C3 awaiting USB provisioning");
        return;
    }
    snprintf(bootId, sizeof(bootId), "%08lx%08lx",
             static_cast<unsigned long>(esp_random()), static_cast<unsigned long>(esp_random()));
    // The ESP8266 owns locomotion. This board opens only the sensor lane.
    if (!spider::startC3Lidar()) Serial.println("LiDAR worker unavailable");
    if (!spider::startC3Bno()) Serial.println("BNO085 worker unavailable");
    WiFi.persistent(false);
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(true);
    WiFi.setAutoReconnect(true);
    WiFi.begin(C3Provision::config.ssid, C3Provision::config.wifiPassword);
    if (xTaskCreate(socketWorker, "spider-sensors", 8192, nullptr, 1, nullptr) != pdPASS)
        Serial.println("Sensor uplink worker unavailable");
}

void loop() {
    C3Provision::poll();
    static uint32_t lastReconnectMs = 0;
    if (C3Provision::configured() && WiFi.status() == WL_CONNECTED)
        spider::startC3BnoHttp(C3Provision::config.sensorToken, bootId);
    if (C3Provision::configured() && WiFi.status() != WL_CONNECTED &&
        millis() - lastReconnectMs >= 15000) {
        lastReconnectMs = millis();
        WiFi.reconnect();
    }
    delay(5);
}
