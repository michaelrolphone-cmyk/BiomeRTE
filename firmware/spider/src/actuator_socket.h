#pragma once

#include <ArduinoJson.h>
#include <ESP8266WiFi.h>
#include <WebSocketsClient.h>
#include <bearssl/bearssl.h>

#include "control.h"
#include "controller_placement.h"
#if __has_include("actuator_config.h")
#include "actuator_config.h"
#elif __has_include("site_config.h")
#include "site_config.h"
#else
#include "actuator_config.example.h"
#endif

#ifndef SPIDER_ACTUATOR_ID
#define SPIDER_ACTUATOR_ID "spider-actuator"
#endif
#ifndef SPIDER_ACTUATOR_TOKEN
#define SPIDER_ACTUATOR_TOKEN ""
#endif

namespace spider {

constexpr char actuatorId[] = SPIDER_ACTUATOR_ID;
constexpr char actuatorToken[] = SPIDER_ACTUATOR_TOKEN;
constexpr char controlSecret[] = SPIDER_ROVER_CONTROL_SECRET;
constexpr uint32_t tickPeriodMs = 50;

struct ActuatorCommand {
    Message message;
    Placement placement{};
    const char* bankOp = nullptr;
    const char* named = nullptr;
    bool saveCalibration = false;
    bool countedWalk = false, countedStart = false;
    uint32_t cycleTarget = 0;
    int8_t offsets[jointCount]{};
};

inline const char* actionLabel(Action action) {
    for (const auto& pair : actions) if (pair.action == action) return pair.name;
    return "none";
}

inline bool matchSignature(const String& canonical, const char* signature) {
    if (!signature || strlen(signature) != 64 || sizeof(controlSecret) < 33) return false;
    br_hmac_key_context key;
    br_hmac_context context;
    br_hmac_key_init(&key, &br_sha256_vtable, controlSecret, sizeof(controlSecret) - 1);
    br_hmac_init(&context, &key, 0);
    br_hmac_update(&context, canonical.c_str(), canonical.length());
    uint8_t digest[32];
    br_hmac_out(&context, digest);
    constexpr char digits[] = "0123456789abcdef";
    unsigned diff = 0;
    for (unsigned i = 0; i < sizeof(digest); ++i) {
        diff |= signature[2*i] ^ digits[digest[i] >> 4];
        diff |= signature[2*i+1] ^ digits[digest[i] & 15];
    }
    return diff == 0;
}

inline bool readActuatorCommand(const JsonDocument& request, const char* session,
                                uint32_t lastSequence, int64_t now, ActuatorCommand& out) {
    const char* wire = request["type"] | "";
    const bool managed = !strcmp(wire, "spider_command.v2");
    if ((!managed && strcmp(wire, "spider_command.v1")) ||
        strcmp(request["session"] | "", session) ||
        strcmp(request["receiver_id"] | "", actuatorId) ||
        !request["sequence"].is<uint32_t>() || !request["issued_monotonic_us"].is<int64_t>() ||
        !request["expires_monotonic_us"].is<int64_t>()) return false;
    if (managed) {
        const JsonObjectConst fence = request["controller_fence"].as<JsonObjectConst>();
        const JsonString service = fence["service_id"].as<JsonString>();
        const JsonString epoch = fence["boot_epoch"].as<JsonString>();
        if (fence.size() != 3 || !placementName(service.c_str(), service.size()) ||
            !placementName(epoch.c_str(), epoch.size()) || !fence["grant_generation"].is<uint32_t>()) return false;
        strcpy(out.placement.service, service.c_str());
        strcpy(out.placement.epoch, epoch.c_str());
        out.placement.generation = fence["grant_generation"].as<uint32_t>();
        if (!out.placement.generation) return false;
    }
    const uint32_t sequence = request["sequence"];
    const int64_t issued = request["issued_monotonic_us"], expires = request["expires_monotonic_us"];
    if (sequence <= lastSequence || issued < 0 || issued > now || now >= expires ||
        expires - issued > maximumCommandUs) return false;
    const char* mode = request["mode"] | "";
    const char* action = request["action"] | "";
    Action selected = Action::None;
    for (const auto& pair : actions) if (!strcmp(pair.name, action)) selected = pair.action;
    Kind kind{};
    if (!strcmp(mode, "walk") && isWalk(selected)) kind = Kind::Walk;
    else if ((!strcmp(mode, "walk_counted_start") || !strcmp(mode, "walk_counted_renew")) && isWalk(selected)) {
        if (!request["cycle_target"].is<uint32_t>()) return false;
        kind = Kind::Walk;
        out.countedWalk = true;
        out.countedStart = !strcmp(mode, "walk_counted_start");
        out.cycleTarget = request["cycle_target"].as<uint32_t>();
    }
    else if (!strcmp(mode, "gait") && isWalk(selected)) kind = Kind::Gait;
    else if (!strcmp(mode, "carpet_gait") && isWalk(selected)) kind = Kind::CarpetGait;
    else if (!strcmp(mode, "gait") && !strcmp(action, "finish")) kind = Kind::FinishGait;
    else if (!strcmp(mode, "pose") && isPose(selected)) kind = Kind::Pose;
    else if (!strcmp(mode, "stop") && !strcmp(action, "none")) kind = Kind::Stop;
    else if (!strcmp(mode, "factory_frame") && selected == Action::Custom) kind = Kind::FactoryFrame;
    else if (!strcmp(mode, "joint_pose") && selected == Action::Custom) kind = Kind::JointPose;
    else if (!strcmp(mode, "origin") && selected == Action::Zero) kind = Kind::Origin;
    else if (!strcmp(mode, "calibration") && !strcmp(action, "save")) out.saveCalibration = true;
    else if (managed && (!strcmp(mode,"motion_bank") || !strcmp(mode,"named"))) {
        const auto field = request["action"].as<JsonString>();
        if (!*action || field.size() > 660 || strlen(action) != field.size() ||
            strpbrk(action,"\r\n")) return false;
        if (!strcmp(mode,"named")) out.named = action;
        else out.bankOp = action;
    } else return false;

    char header[175], times[48];
    const int length = snprintf(header, sizeof(header), "%s\n%s\n%s\n%lu\n%s\n",
                                wire, session, actuatorId, static_cast<unsigned long>(sequence), mode);
    const int tail = snprintf(times, sizeof(times), "\n%lld\n%lld",
                              static_cast<long long>(issued), static_cast<long long>(expires));
    if (length <= 0 || size_t(length) >= sizeof(header) || tail <= 0 || size_t(tail) >= sizeof(times))
        return false;
    String canonical;
    if (!canonical.reserve(length + strlen(action) + tail + 256)) return false;
    canonical += header;
    canonical += action;
    canonical += times;
    if (out.countedWalk) {
        canonical += '\n';
        canonical += static_cast<unsigned long>(out.cycleTarget);
    }
    const bool timed = kind == Kind::Walk || kind == Kind::Gait || kind == Kind::CarpetGait;
    out.message = {kind, selected, sequence, uint16_t(timed ? (expires - now) / 1000 : 0)};
    if (kind == Kind::JointPose || kind == Kind::FactoryFrame || out.saveCalibration) {
        const auto values = request[out.saveCalibration ? "offsets_deg" : "angles_deg"].as<JsonArrayConst>();
        if (values.size() != jointCount) return false;
        if (!out.saveCalibration) {
            if (!request["duration_ms"].is<uint16_t>() || !request["stance_mask"].is<uint8_t>()) return false;
            out.message.value = request["duration_ms"];
            out.message.stance = request["stance_mask"];
            canonical += '\n'; canonical += out.message.value;
            canonical += '\n'; canonical += out.message.stance;
        }
        for (size_t i = 0; i < jointCount; ++i) {
            if (!values[i].is<int>()) return false;
            const int value = values[i];
            if (out.saveCalibration) {
                if (value < -45 || value > 45) return false;
                out.offsets[i] = value;
            } else {
                if (value < 0 || value > 180) return false;
                out.message.angles[i] = value;
            }
            canonical += i ? ',' : '\n';
            canonical += value;
        }
    }
    if (managed) {
        canonical += '\n'; canonical += out.placement.service;
        canonical += '\n'; canonical += out.placement.epoch;
        canonical += '\n'; canonical += static_cast<unsigned long>(out.placement.generation);
    }
    return (out.bankOp || out.named || out.saveCalibration || kind == Kind::Origin || isCommand(out.message)) &&
           matchSignature(canonical, request["signature"] | "");
}
} // namespace spider
