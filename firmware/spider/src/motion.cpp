#include <Arduino.h>
#include <EEPROM.h>
#include <ESP8266WiFi.h>
#include <Servo.h>

#include "motion_engine.h"
#include "servo_output.h"
#ifndef SPIDER_MOTION_UART
#include "actuator_socket.h"
#include "placement_store.h"
#include "motion_storage.h"
#include "actuator_ota.h"
#include "wireless_motion.h"
#include "actuator_tx.h"
#include "actuator_datagram.h"
#include "ir_remote.h"
#if __has_include("leg_calibration.h")
#include "leg_calibration.h"
#else
#include "leg_calibration.example.h"
#endif
#endif

namespace {

constexpr uint8_t servoPins[] = {14, 12, 13, 15, 16, 5, 4, 2};
#if defined(SPIDER_HIP_PULSE_AT_1_US) && defined(SPIDER_HIP_PULSE_AT_180_US)
constexpr spider::ServoPulseMapping hipPulses{SPIDER_HIP_PULSE_AT_1_US, SPIDER_HIP_PULSE_AT_180_US};
static_assert(hipPulses.valid(), "Hip pulse endpoints must be compatible with ESP8266 Servo::attach");
#elif defined(SPIDER_HIP_PULSE_AT_1_US) || defined(SPIDER_HIP_PULSE_AT_180_US)
#error Define both SPIDER_HIP_PULSE_AT_1_US and SPIDER_HIP_PULSE_AT_180_US
#else
constexpr auto hipPulses = spider::factoryServoPulses;
#endif
constexpr uint32_t servoStartSpacingMs = 10;
constexpr uint32_t updateMs = 10;
Servo servos[8];
int8_t trims[8] = {};
spider::MotionEngine motion;
#ifdef SPIDER_MOTION_UART
spider::Decoder decoder;
#endif
uint32_t lastWrite;
uint32_t lastSample;
uint32_t boot;
uint8_t targets[spider::jointCount];

void attachServos() {
    for (size_t i = 0; i < spider::jointCount; ++i) {
        const auto pulses = spider::servoPulsesForChannel(i, hipPulses);
        const int angle = spider::servoTargetAngle(motion.angles()[i], trims[i]);
        // Select the calibrated first pulse on attach, then pace channels as the kit does.
        servos[i].attach(servoPins[i], pulses.at1Us, pulses.at180Us, pulses.pulseUs(angle));
        targets[i] = angle;
        delay(servoStartSpacingMs);
    }
}

void writeServo(size_t channel) {
    const int angle = spider::servoTargetAngle(motion.angles()[channel], trims[channel]);
    // The hardware timer already repeats this pulse every servo frame.
    if (targets[channel] == angle) return;
    targets[channel] = angle;
    const auto pulses = spider::servoPulsesForChannel(channel, hipPulses);
    servos[channel].writeMicroseconds(pulses.pulseUs(angle));
}

#ifdef SPIDER_MOTION_UART
void send(const spider::Message& message) {
    uint8_t bytes[spider::maxWireSize];
    const auto size = spider::encode(message, bytes);
    if (Serial.availableForWrite() >= int(size)) Serial.write(bytes, size);
}

#else

using namespace spider;
ActuatorSocket socketClient;
PlacementStore placement;
MotionStore<BankFiles> motions;
ActuatorDatagrams datagrams;
LegTracker tracker(legCalibration);
char bootId[17], sessionId[17];
uint32_t acceptedSequence;
WirelessFeedback feedback;
bool connected, calibrationStored;
String socketAuth;
// Keep the SDK in charge of joining and DHCP. Retain the callback objects
// for the life of the radio so startup timings survive application reconnects.
WiFiEventHandler stationJoined, stationAddressed, stationDhcpTimeout;
uint32_t firstAssociationMs, firstAddressMs, firstSocketMs;
bool renewAfterDhcpTimeout;
char pendingClockId[65];
int64_t clockReceivedUs;
uint32_t lastClockAttemptMs;

// The wireless build frees the factory UART pins for the front HC-SR04.
constexpr uint8_t sonarTrigger = 1, sonarEcho = 3;
constexpr uint32_t echoTimeoutUs = 30000, pingIntervalUs = 200000;
volatile bool echoArmed, echoRising, echoComplete;
volatile uint32_t echoStart, echoWidth;
uint32_t pingStarted, sonarSequence, sonarObservedMs;
uint32_t lastEchoWidth;
bool pingPending;

void IRAM_ATTR sonarEdge() {
    if (!echoArmed) return;
    const uint32_t now = micros();
    if (digitalRead(sonarEcho)) {
        echoStart = now;
        echoRising = true;
    } else if (echoRising) {
        echoWidth = now - echoStart;
        echoComplete = true;
        echoArmed = false;
    }
}

void pollSonar() {
    const uint32_t now = micros();
    if (pingPending && (echoComplete || now - pingStarted >= echoTimeoutUs)) {
        noInterrupts();
        echoArmed = false;
        lastEchoWidth = echoComplete ? echoWidth : 0;
        interrupts();
        pingPending = false;
        sonarObservedMs = millis();
        ++sonarSequence;
    }
    if (!pingPending && now - pingStarted >= pingIntervalUs) {
        pingStarted = now;
        pingPending = true;
        noInterrupts();
        echoComplete = echoRising = false;
        echoArmed = true;
        interrupts();
        digitalWrite(sonarTrigger, HIGH);
        delayMicroseconds(10);
        digitalWrite(sonarTrigger, LOW);
    }
}

void writeFrontSonar(JsonObject row) {
    const float meters = lastEchoWidth * 0.0001715f;
    const bool valid = meters >= 0.02f && meters <= 4.0f;
    row["id"] = "front";
    row["sequence"] = sonarSequence;
    row["valid"] = valid;
    row["status"] = !sonarSequence ? "not_sampled" : valid ? "ok" :
                    lastEchoWidth ? "out_of_range" : "no_echo";
    row["observed_uptime_ms"] = sonarObservedMs;
    row["age_ms"] = millis() - sonarObservedMs;
    if (valid) row["distance_m"] = meters;
}

enum class ControlSource { Boot, Socket, Infrared };
ControlSource owner = ControlSource::Boot;
constexpr uint8_t irPin = 0;  // Factory D3 receiver, idle high.
constexpr uint8_t edgeMask = 127;
volatile uint32_t edgeTimes[edgeMask + 1];
volatile uint8_t edgeWrite, edgeRead;
volatile bool edgeOverflow;
NecRemote remote;
uint32_t lastInfraredMs;
bool irPriority;

#ifdef SPIDER_SIGNED_OTA
bool otaActive;
void prepareOta() {
    otaActive = true;
    remote.reset();
    motion.command({spider::Kind::Stop, spider::Action::None}, millis(), false);
    socketClient.disconnect();
    for (auto& servo : servos) servo.detach();
}

void recoverOta() {
    if (!otaActive) return;
    otaActive = false;
    // Drop IR edges accumulated while the flash was busy.
    noInterrupts();
    edgeRead = edgeWrite;
    edgeOverflow = false;
    interrupts();
    motion.tick(millis(), false);
    attachServos();
}
#endif

void IRAM_ATTR captureIrEdge() {
    const uint8_t next = (edgeWrite + 1) & edgeMask;
    if (next == edgeRead) {
        edgeOverflow = true;
        return;
    }
    edgeTimes[edgeWrite] = micros();
    edgeWrite = next;
}

void pollInfrared() {
    if (edgeOverflow) {
        noInterrupts();
        edgeRead = edgeWrite;
        edgeOverflow = false;
        interrupts();
        remote.reset();
    }
    while (edgeRead != edgeWrite) {
        const uint32_t edge = edgeTimes[edgeRead];
        edgeRead = (edgeRead + 1) & edgeMask;
        Message intent{};
        if (!remote.falling(edge, intent) || micros() - edge > 100000) continue;
        const uint32_t now = millis();
        if (motion.command(intent, now)) {
            motions.cancel();
            owner = ControlSource::Infrared;
            lastInfraredMs = now;
            irPriority = true;
        }
    }
    if (irPriority && millis() - lastInfraredMs >= linkTimeoutMs) irPriority = false;
    // A finite IR pose can finish after the button is released. Walk leases
    // can only be renewed by another valid NEC data/repeat frame.
    if (owner == ControlSource::Infrared && motion.state() == State::Posing) {
        motion.command({Kind::Probe, Action::None}, millis());
    }
}

void randomId(char (&out)[17]) {
    const uint32_t first = RANDOM_REG32;
    const uint32_t second = RANDOM_REG32;
    snprintf(out, sizeof(out), "%08lx%08lx", (unsigned long)first, (unsigned long)second);
}

// Factory physical labels run front-left, front-right, rear-left, rear-right,
// with the hip first in each pair. EEPROM and gait arrays use GPIO order.
constexpr uint8_t factoryServoChannel[jointCount] = {5, 4, 1, 0, 6, 7, 2, 3};
constexpr uint32_t trimMarker = 0x53505401;
constexpr int trimMarkerAddress = 32;

bool saveCalibration(const int8_t* labelled) {
    int8_t values[jointCount];
    for (size_t i = 0; i < jointCount; ++i) values[factoryServoChannel[i]] = labelled[i];
    if (motion.state() != State::Idle) return false;
    if (calibrationStored && !memcmp(values, trims, sizeof(trims))) return true;
    uint32_t previousMarker;
    EEPROM.get(trimMarkerAddress, previousMarker);
    for (size_t i = 0; i < jointCount; ++i) EEPROM.write(i, uint8_t(values[i]));
    EEPROM.put(trimMarkerAddress, trimMarker);
    if (!EEPROM.commit()) {
        for (size_t i = 0; i < jointCount; ++i) EEPROM.write(i, uint8_t(trims[i]));
        EEPROM.put(trimMarkerAddress, previousMarker);
        return false;
    }
    memcpy(trims, values, sizeof(trims));
    calibrationStored = true;
    tracker.zero();
    return true;
}

void sendClockReply(uint32_t now) {
    if (!*pendingClockId || now - lastClockAttemptMs < updateMs) return;
    lastClockAttemptMs = now;
    if (!socketClient.canSendClock()) return;
    JsonDocument reply;
    reply["type"] = "clock";
    reply["id"] = pendingClockId;
    reply["boot_id"] = bootId;
    reply["received_monotonic_us"] = clockReceivedUs;
    reply["served_monotonic_us"] = micros64();
    if (socketClient.trySend(reply, false)) *pendingClockId = 0;
}

void applyCommand(const JsonDocument& request, int64_t now);

void socketEvent(WStype_t event, uint8_t* data, size_t size) {
    if (event == WStype_CONNECTED) {
        if (!firstSocketMs) firstSocketMs = millis();
        randomId(sessionId);
        connected = true;
        acceptedSequence = 0;
        feedback.connected(millis());
        *pendingClockId = 0;
        return;
    }
    if (event == WStype_DISCONNECTED) {
        motions.cancel();
        datagrams.reset();
        connected = false;
        if (owner == ControlSource::Socket && (motion.state() == State::Walking || motion.state() == State::Posing)) {
            motion.command({Kind::Stop, Action::None}, millis());
        }
        return;
    }
    if (event != WStype_TEXT || !connected || size > 1400) return;
    const int64_t now = micros64();
    JsonDocument request;
    if (deserializeJson(request, data, size, DeserializationOption::NestingLimit(3))) return;
    const char* type = request["type"] | "";
    if (!strcmp(type, "clock")) {
        datagrams.offer(request["state_datagrams"].as<const char*>(), millis());
        const char* id = request["id"] | "";
        if (!*id || strlen(id)>64) return;
        socketClient.observedPeerClock(id);
        // Keep one clock response. Capture its receive time even if the TCP
        // queue is full; the served time is supplied on the actual send.
        if (strcmp(pendingClockId, id)) {
            strcpy(pendingClockId, id);
            clockReceivedUs = now;
        }
        return;
    }
    if (!strcmp(type, "actuator_ack")) return;  // Older ingress versions.
    applyCommand(request, now);
}

void applyCommand(const JsonDocument& request, int64_t now) {
    ActuatorCommand command;
    if (!readActuatorCommand(request, sessionId, acceptedSequence, now, command)) return;
    const bool stop = command.message.kind == Kind::Stop && !command.saveCalibration;
    if (!command.bankOp || placement.advances(command.placement)) motions.cancel();
    if (placement.advances(command.placement) && owner == ControlSource::Socket &&
        (motion.state() == State::Walking || motion.state() == State::Posing)) {
        motion.command({Kind::Stop, Action::None}, millis(), false);
    }
    if (!placement.admit(command.placement, stop)) return;
    // Persisting a new placement can exceed the lease on slow flash. Recheck
    // the device clock before energizing and shorten the gait lease accordingly.
    const int64_t leftUs = request["expires_monotonic_us"].as<int64_t>() - static_cast<int64_t>(micros64());
    if (!stop && leftUs <= 0) return;
    if (command.message.kind == Kind::Walk || command.message.kind == Kind::Gait) {
        if (leftUs < 1000) return;
        command.message.value = static_cast<uint16_t>(leftUs / 1000);
    }
    if (command.bankOp) {
        if (irPriority || !motions.update(command.bankOp, motion.state() == State::Idle)) return;
        motion.setBank(motions.bank());
    } else if (command.named) {
        if (irPriority || !motion.play(command.named,millis())) return;
        owner = ControlSource::Socket;
    } else if (command.saveCalibration) {
        if (!saveCalibration(command.offsets)) return;
    } else if (command.message.kind == Kind::Origin) {
        tracker.zero();
    } else {
        const uint32_t nowMs = millis();
        if (command.message.kind != Kind::Stop && irPriority) return;
        if (command.message.kind == Kind::Stop) remote.reset();
        if (!motion.command(command.message, nowMs, owner != ControlSource::Socket,
                            command.countedWalk ? &command.cycleTarget : nullptr, command.countedStart)) return;
        owner = ControlSource::Socket;
    }
    acceptedSequence = command.message.sequence;
}

void observeJoints(uint32_t now) {
    Message sample{Kind::JointSample, motion.learned() ? Action::Custom : motion.action(), now,
                   uint16_t(uint16_t(motion.keyframe()) << 8 | uint16_t(motion.state()))};
    memcpy(sample.angles, targets, sizeof(targets));
    sample.stance = motion.stance();
    sample.boot = boot;
    tracker.sample(sample, micros64());
}

void publishStatus(uint32_t sequence, bool sendTcp) {
    JsonDocument tick;
    tick["type"] = "spider_actuator.v1";
    tick["feedback_transport"] = "latest_state_v1";
    tick["receiver_id"] = actuatorId;
    tick["robot_id"] = "spider";
    tick["boot_id"] = bootId;
    tick["capture_monotonic_us"] = micros64();
    tick["stream_sequence"] = sequence;
    auto status = tick["spider_motion"].to<JsonObject>();
    status["session"] = sessionId;
    writeFrontSonar(status["front_sonar"].to<JsonObject>());
    status["enabled"] = true;
    status["actuator_ready"] = true;
    status["controller_placement_v1"] = placement.ready();
    status["controller_placement_managed"] = placement.managed();
    status["joint_pose_available"] = true;
    status["factory_frame_v1"] = true;
    auto startup = status["startup"].to<JsonObject>();
    startup["associated_ms"] = firstAssociationMs;
    startup["ip_ms"] = firstAddressMs;
    startup["socket_ms"] = firstSocketMs;
    status["reset_reason"] = ESP.getResetInfoPtr()->reason;
#ifdef SPIDER_SIGNED_OTA
    status["ota_release"] = otaRelease;
    status["ota_hostname"] = ArduinoOTA.getHostname();
#endif
    status["timed_gaits"] = true;
    status["carpet_gait_v1"] = true;
    status["carpet_gait_v2"] = true;  // All six directions, with a reverse hip stroke at lift-off.
    if (placement.ready()) {
        status["motion_bank_v1"] = motions.id();
        if (auto bank = motions.bank()) {
            auto names = status["motion_names"].to<JsonArray>();
            for (const auto& e : bank->entries) if (e.count) names.add(e.name);
        }
    }
    if (motion.learned()) status["motion_name"] = motion.namedAction();
    if (motion.state() == State::Walking)
        status["gait_profile"] = motion.learned() ? "learned" : motion.carpetWalking() ? "carpet" : "factory";
    status["completed_walk_cycles"] = motion.completedWalkCycles();
    status["bounded_walk_cycles_v1"] = true;
    if (motion.reachedWalkTarget()) status["reached_walk_target"] = motion.completedWalkCycles();
    status["last_accepted_sequence"] = acceptedSequence;
    status["last_acknowledged_sequence"] = acceptedSequence;
    status["action"] = actionLabel(motion.action());
    status["control_source"] = owner == ControlSource::Infrared ? "infrared" :
                               owner == ControlSource::Socket ? "socket" : "boot";
    status["state"] = unsigned(motion.state());
    auto joints = status["joints"].to<JsonObject>();
    joints["fresh"] = true;
    joints["keyframe"] = motion.keyframe();
    joints["stance_mask"] = motion.stance();
    joints["actuator_boot"] = boot;
    joints["actuator_uptime_ms"] = millis();
    joints["position_source"] = "trimmed_pwm_target";
    auto angles = joints["targets_deg"].to<JsonArray>();
    auto calibration = status["calibration"].to<JsonObject>();
    auto offsets = calibration["offsets_deg"].to<JsonArray>();
    for (size_t i=0; i<jointCount; ++i) {
        angles.add(targets[i]);
        offsets.add(int(trims[factoryServoChannel[i]]));
    }
    calibration["order"] = "factory_servo_1_to_8";
    calibration["persisted"] = calibrationStored;
    auto odom = status["servo_odometry"].to<JsonObject>();
    odom["calibration_valid"] = tracker.calibrated();
    odom["source"] = "servo_targets_assumed_stance";
    odom["origin_epoch"] = tracker.state().epoch;
    if (tracker.calibrated()) {
        const auto& state = tracker.state();
        odom["calibration_revision"] = legCalibration.revision;
        odom["continuous_from_origin"] = state.continuous;
        odom["x_mm"] = state.xMm; odom["y_mm"] = state.yMm;
        odom["heading_rad"] = state.yawRad; odom["integrated_travel_mm"] = state.travelMm;
        odom["rejected_steps"] = state.rejected;
        if (state.tracking == Tracking::Estimated) {
            auto delta = odom["latest_body_delta"].to<JsonObject>();
            delta["x_mm"] = state.stepXMm;
            delta["y_mm"] = state.stepYMm;
            delta["yaw_rad"] = state.stepYawRad;
            odom["fit_residual_mm"] = state.residualMm;
        }
        odom["displacement_mm"] = hypotf(state.xMm, state.yMm);
        auto legs = status["legs_body_mm"].to<JsonObject>();
        const char* names[] = {"front_right","rear_right","front_left","rear_left"};
        for (size_t i=0; i<legCount; ++i) {
            auto leg = legs[names[i]].to<JsonObject>();
            const LegPoints& point = state.legs[i];
            auto vector = [&](const char* name, Vec3 v) {
                auto a = leg[name].to<JsonArray>(); a.add(v.x); a.add(v.y); a.add(v.z);
            };
            vector("hip", point.hip); vector("lift_joint", point.lift); vector("foot", point.foot);
        }
    } else {
        odom["status"] = "uncalibrated";
    }
    datagrams.publish(tick, socketClient.peerAddress());
    if (sendTcp) socketClient.trySend(tick, true);
}
#endif

}  // namespace

void setup() {
    // The core's default single pending-change mailbox can wait one PWM
    // period per channel. The phase-locked generator updates active channels
    // independently, preserving time for the actuator socket during gaits.
    enablePhaseLockedWaveform();
    boot = RANDOM_REG32;
#ifdef SPIDER_MOTION_UART
    WiFi.mode(WIFI_OFF);
    Serial.begin(spider::uartBaud);
#else
    pinMode(sonarTrigger, OUTPUT);
    digitalWrite(sonarTrigger, LOW);
    pinMode(sonarEcho, INPUT);
    attachInterrupt(digitalPinToInterrupt(sonarEcho), sonarEdge, CHANGE);
    placement.begin();
    if (placement.ready()) {
        motions.begin();
        motion.setBank(motions.bank());
    }
    randomId(bootId);
    pinMode(irPin, INPUT_PULLUP);
    attachInterrupt(digitalPinToInterrupt(irPin), captureIrEdge, FALLING);
#endif
    EEPROM.begin(512);
    bool erased = true, valid = true;
    for (size_t i=0; i<sizeof(trims); ++i) {
        trims[i] = static_cast<int8_t>(EEPROM.read(i));
        erased &= trims[i] == -1;
        valid &= trims[i] >= -45 && trims[i] <= 45;
    }
#ifndef SPIDER_MOTION_UART
    // The marker distinguishes a deliberately saved set of eight -1 trims from blank flash.
    uint32_t marker = 0;
    EEPROM.get(trimMarkerAddress, marker);
    calibrationStored = valid && (!erased || marker == trimMarker);
    if (!calibrationStored) memset(trims, 0, sizeof(trims));
#else
    if (erased || !valid) memset(trims, 0, sizeof(trims));
#endif
    attachServos();
#ifndef SPIDER_MOTION_UART
    if (!*SPIDER_WIFI_SSID) return;
    WiFi.persistent(false);
    stationJoined = WiFi.onStationModeConnected([](const WiFiEventStationModeConnected&) {
        if (!firstAssociationMs) firstAssociationMs = millis();
    });
    stationAddressed = WiFi.onStationModeGotIP([](const WiFiEventStationModeGotIP&) {
        if (!firstAddressMs) firstAddressMs = millis();
        renewAfterDhcpTimeout = false;
    });
    stationDhcpTimeout = WiFi.onStationModeDHCPTimeout([] { renewAfterDhcpTimeout = true; });
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.setSleepMode(WIFI_NONE_SLEEP);
    WiFi.begin(SPIDER_WIFI_SSID, SPIDER_WIFI_PASSWORD);
#ifdef SPIDER_SIGNED_OTA
    configureOta(prepareOta, recoverOta);
#endif
    if (!*SPIDER_ROVER_HOST || sizeof(actuatorToken) < 33 ||
        sizeof(controlSecret) < 33 || strpbrk(actuatorToken, "\r\n")) return;
    socketAuth = "Sensor ";
    socketAuth += actuatorToken;
    socketClient.begin(SPIDER_ROVER_HOST, SPIDER_ROVER_PORT, "/actuator", "");
    socketClient.setAuthorization(socketAuth.c_str());
    socketClient.setReconnectInterval(1000);
    socketClient.onEvent(socketEvent);
#endif
}

void loop() {
#ifdef SPIDER_MOTION_UART
    for (int count = 0; count < 64 && Serial.available(); ++count) {
        spider::Message command{};
        if (decoder.feed(Serial.read(), command) && motion.command(command, millis())) {
            send({spider::Kind::Status, motion.action(), command.sequence, uint16_t(motion.state())});
        }
    }
#else
    static uint32_t lastWifiAttemptMs = millis();
    const auto station = wifi_station_get_connect_status();
    if (station == STATION_GOT_IP) {
        lastWifiAttemptMs = millis();
#ifdef SPIDER_SIGNED_OTA
        ArduinoOTA.begin();  // Idempotent; also retries binding after a Wi-Fi outage.
        ArduinoOTA.handle();
#endif
    } else if (*SPIDER_WIFI_SSID && renewAfterDhcpTimeout) {
        renewAfterDhcpTimeout = false;
        lastWifiAttemptMs = millis();
        WiFi.reconnect();
    } else if (*SPIDER_WIFI_SSID && station != STATION_CONNECTING &&
               millis() - lastWifiAttemptMs >= 2000) {
        // begin() with no arguments reuses RAM credentials without the
        // disconnect that would cancel an in-progress association or DHCP.
        lastWifiAttemptMs = millis();
        WiFi.begin();
    }
    pollSonar();
    pollInfrared();
    if (WiFi.status() == WL_CONNECTED && socketAuth.length()) socketClient.loop();
    else if (connected) socketClient.disconnect();
#endif
    const uint32_t now = millis();
#ifdef SPIDER_MOTION_UART
    motion.tick(now);
#else
    tickWirelessMotion(motion, now, connected && owner == ControlSource::Socket);
#endif
    if (now - lastWrite >= updateMs) {
        lastWrite = now;
        for (size_t i = 0; i < sizeof(trims); ++i) writeServo(i);
        if (now - lastSample >= spider::jointPeriodMs) {
            lastSample = now;
#ifdef SPIDER_MOTION_UART
            spider::Message sample{spider::Kind::JointSample, motion.action(), now,
                uint16_t(uint16_t(motion.keyframe()) << 8 | uint16_t(motion.state()))};
            memcpy(sample.angles, targets, sizeof(targets));
            sample.stance = motion.stance();
            sample.boot = boot;
            send(sample);
#else
            observeJoints(now);
#endif
        }
    }
#ifndef SPIDER_MOTION_UART
    if (connected) {
        sendClockReply(now);
        datagrams.readCommand(socketClient.peerAddress(), [](uint8_t* data, size_t size) {
            JsonDocument command;
            if (!deserializeJson(command, data, size, DeserializationOption::NestingLimit(3)))
                applyCommand(command, micros64());
        });
        if (feedback.sampleDue(now, tickPeriodMs)) {
            const bool sendTcp = !*pendingClockId && socketClient.canSample() &&
                (!datagrams.useSparseTcp(now) || feedback.sequence() % 5 == 0);
            if (datagrams.enabled() || sendTcp) publishStatus(feedback.sequence(), sendTcp);
        }
    }
#endif
    yield();
}
