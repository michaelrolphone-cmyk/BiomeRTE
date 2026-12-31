#pragma once

#include <WiFiUdp.h>
#include "actuator_socket.h"

namespace spider {

// The WebSocket supplies the peer address and negotiates this optional lane.
// Command authentication, expiry, sequence and execution all use the same handler.
class ActuatorDatagrams {
public:
    void reset() {
        udp_.stop();
        offered_ = receiving_ = false;
    }

    void offer(const char* state, uint32_t now) {
        if (!state) return;
        if (!offered_) offered_ = udp_.begin(0);
        receiving_ = offered_ && !strcmp(state, "receiving");
        lastProbe_ = now;
    }

    bool enabled() const { return offered_; }
    bool useSparseTcp(uint32_t now) const { return receiving_ && now - lastProbe_ < 3000; }

    void publish(const JsonDocument& tick, IPAddress peer) {
        if (!offered_ || !peer || tick.overflowed()) return;
        const size_t length = measureJson(tick);
        if (length == 0 || length > sizeof(buffer_) - 32) return;
        if (serializeJson(tick, buffer_ + 32, length) != length) return;
        br_hmac_key_context key;
        br_hmac_context hmac;
        br_hmac_key_init(&key, &br_sha256_vtable, actuatorToken, sizeof(actuatorToken)-1);
        br_hmac_init(&hmac, &key, 0);
        br_hmac_update(&hmac, buffer_ + 32, length);
        br_hmac_out(&hmac, buffer_);
        if (udp_.beginPacket(peer, SPIDER_ROVER_PORT)) {
            udp_.write(buffer_, length + 32);
            udp_.endPacket();
        }
    }

    template<class Handler>
    void readCommand(IPAddress peer, Handler handle) {
        if (!offered_) return;
        const int length = udp_.parsePacket();
        if (length <= 0 || length > 1400 || udp_.remoteIP() != peer ||
            udp_.remotePort() != SPIDER_ROVER_PORT) return;
        if (udp_.read(buffer_, length) == length) handle(buffer_, size_t(length));
    }

private:
    WiFiUDP udp_;
    uint32_t lastProbe_ = 0;
    bool offered_ = false, receiving_ = false;
    uint8_t buffer_[2240];
};
}  // namespace spider
