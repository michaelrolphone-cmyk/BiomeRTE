#include "c3_lidar.h"
#include "c3_pins.h"
#include "c3_wire.h"

#include <Arduino.h>
#include <SparkFun_VL53L5CX_Library.h>
#include <Update.h>
#include <Wire.h>
#include <esp_timer.h>

namespace spider {
namespace {
constexpr uint8_t defaultAddress = 0x29;
constexpr int64_t lostUs = 2000000;
constexpr uint32_t retryMs = 2000;


SparkFun_VL53L5CX_IO io;
SparkFun_VL53L5CX driver;
// The driver normally allocates these on each begin(). Keep a single sensor's
// storage in internal SRAM across reconnects; only the LiDAR worker touches it.
VL53L5CX_Configuration device;
VL53L5CX_ResultsData results;
portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;
C3LidarSample latest;
bool workerStarted;

void publish(const C3LidarSample& next) {
    portENTER_CRITICAL(&lock);
    latest = next;
    portEXIT_CRITICAL(&lock);
}

const char* initialize() {
    // LPn stays enabled. A warm MCU reset can leave the sensor at its assigned address.
    uint8_t address = c3LidarAddress;
    if (!io.begin(address, Wire)) {
        address = defaultAddress;
        if (!io.begin(address, Wire)) return "not_detected";
    }
    memset(&device, 0, sizeof(device));
    device.platform.address = address;
    device.platform.VL53L5CX_i2c = &io;
    driver.Dev = &device;
    driver.VL53L5CX_i2c = &io;
    driver.setWireMaxPacketSize(128);
    uint8_t alive = 0;
    if (vl53l5cx_is_alive(&device, &alive) || !alive) return "unexpected_device";
    if (address != c3LidarAddress && !driver.setAddress(c3LidarAddress)) return "address_failed";
    if (vl53l5cx_init(&device) || !driver.setResolution(64) ||
        !driver.setRangingFrequency(5) || !driver.startRanging()) return "initialization_failed";
    return nullptr;
}

void worker(void*) {
    while (!Wire.begin(c3pins::tofSda, c3pins::tofScl, 400000)) delay(100);
    Wire.setTimeOut(20);
    C3LidarSample sample;
    int64_t lastRead = 0;
    for (;;) {
        if (Update.isRunning()) {
            delay(20);
            continue;
        }
        if (!sample.ready) {
            ++sample.attempts;
            sample.error = initialize();
            sample.ready = sample.error == nullptr;
            sample.observedUs = 0;
            lastRead = esp_timer_get_time();
        } else {
            uint8_t ready = 0;
            if (vl53l5cx_check_data_ready(&device, &ready)) {
                sample.error = "readiness_check_failed";
            } else if (ready) {
                if (vl53l5cx_get_ranging_data(&device, &results)) {
                    sample.error = "read_failed";
                } else {
                    lastRead = sample.observedUs = esp_timer_get_time();
                    ++sample.sequence;
                    for (unsigned zone = 0; zone < 64; ++zone) {
                        sample.distance[zone] = results.distance_mm[zone];
                        sample.status[zone] = results.target_status[zone];
                    }
                }
            } else if (esp_timer_get_time() - lastRead > lostUs) {
                sample.error = "data_timeout";
            } else {
                delay(20);
                continue;
            }
        }
        if (sample.error) {
            sample.ready = false;
            sample.observedUs = 0;
            ++sample.errors;
        }
        publish(sample);
        delay(sample.ready ? 20 : retryMs);
    }
}
}  // namespace

bool startC3Lidar() {
    workerStarted = xTaskCreate(worker, "spider-lidar", 6144, nullptr, 1, nullptr) == pdPASS;
    return workerStarted;
}

void appendC3Lidar(JsonDocument& packet, int64_t tickUs) {
    C3LidarSample sample;
    portENTER_CRITICAL(&lock);
    sample = latest;
    portEXIT_CRITICAL(&lock);
    writeC3Lidar(packet, tickUs, sample, workerStarted);
}
}  // namespace spider
