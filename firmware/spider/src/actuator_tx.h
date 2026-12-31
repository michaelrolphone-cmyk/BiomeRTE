#pragma once

#include <ArduinoJson.h>
#include "actuator_rx.h"
#include <lwip/tcp.h>
#include <include/ClientContext.h>

namespace spider {

// Core 3.1.2's WiFiClient::write can wait repeatedly for TCP space. Use a
// counted reference to the same plain Wi-Fi client and lwIP's atomic copy
// instead. ERR_MEM leaves the complete frame unsent.
class ActuatorTcp : public WiFiClient {
public:
    explicit ActuatorTcp(const WiFiClient& client) : WiFiClient(client) {}
    tcp_pcb* connection() const { return _client ? _client->getPCB() : nullptr; }
};

class ActuatorSocket : public ActuatorReceiveClient {
public:
    IPAddress peerAddress() {
        return _client.tcp ? _client.tcp->remoteIP() : IPAddress();
    }
    bool canSample() {
        auto* pcb = connection();
        return pcb && !pcb->unsent && pcb->snd_wnd && tcp_sndbuf(pcb) > clockReserve + headerBytes;
    }
    bool canSendClock() {
        auto* pcb = connection();
        return pcb && tcp_sndbuf(pcb) >= clockReserve;
    }
    bool trySend(const JsonDocument& message, bool telemetry) {
        auto* pcb = connection();
        if (!pcb || message.overflowed()) return false;
        const size_t length = measureJson(message);
        const size_t header = length < 126 ? 6 : 8;
        const size_t total = header + length;
        if (length > payloadBytes || length == 0 ||
            tcp_sndbuf(pcb) < total + (telemetry ? clockReserve : 0)) return false;
        uint8_t* payload = frame_ + headerBytes;
        if (serializeJson(message, payload, payloadBytes) != length) return false;
        const uint32_t entropy = RANDOM_REG32;
        uint8_t mask[4];
        memcpy(mask, &entropy, sizeof(mask));
        uint8_t* start = payload - header;
        createHeader(start, WSop_text, length, true, mask, true);
        for (size_t i = 0; i < length; ++i) payload[i] ^= mask[i % 4];
        if (tcp_write(pcb, start, total, TCP_WRITE_FLAG_COPY) != ERR_OK) return false;
        // TCP owns the frame now, including any retransmission after link loss.
        tcp_output(pcb);
        return true;
    }

private:
    static constexpr size_t headerBytes = 8, payloadBytes = 2100, clockReserve = 256;
    static_assert(TCP_SND_BUF >= headerBytes + payloadBytes + clockReserve,
                  "The actuator needs room for a calibrated frame and a clock reply");
    uint8_t frame_[headerBytes + payloadBytes];
    tcp_pcb* connection() {
        if (_client.status != WSC_CONNECTED || !_client.tcp) return nullptr;
        return ActuatorTcp(*_client.tcp).connection();
    }
};
} // namespace spider
