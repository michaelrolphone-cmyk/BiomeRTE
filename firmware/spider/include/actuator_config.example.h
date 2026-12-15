#pragma once

// Copy to actuator_config.h locally. Keep credentials out of version control.
#define SPIDER_WIFI_SSID ""
#define SPIDER_WIFI_PASSWORD ""
#define SPIDER_ROVER_HOST ""
#define SPIDER_ROVER_PORT 9879
#define SPIDER_ACTUATOR_ID "spider-actuator"
#define SPIDER_ACTUATOR_TOKEN ""
#define SPIDER_ROVER_CONTROL_SECRET ""

// The lafvin-motion-mg90d-270 build selects the HOOYIJ hip pulse mapping.
// For a different hip model, a custom build can define SPIDER_HIP_PULSE_AT_1_US
// and SPIDER_HIP_PULSE_AT_180_US for physical Servo1, Servo3, Servo5 and Servo7.
