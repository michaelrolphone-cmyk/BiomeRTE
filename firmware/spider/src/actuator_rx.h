#ifndef SPIDER_ACTUATOR_RX_H
#define SPIDER_ACTUATOR_RX_H

#include <WebSocketsClient.h>
#include <algorithm>
#include <cstdlib>
#include <memory>

namespace spider {

// The synchronous WebSockets client waits inside readCb for an entire field.
// Only enter the parser with bytes already in lwIP; keep the vendor's payload
// dispatch, masking, fragmentation, control frames and connection lifecycle.
class ActuatorReceiveClient : public WebSocketsClient {
public:
    void loop() {
        if (_client.status != WSC_CONNECTED || !clientIsConnected(&_client)) {
            resetReceive();
            WebSocketsClient::loop();
            return;
        }
        receiveAvailable();
        if (_client.status == WSC_CONNECTED) {
            handleHBPing();
            handleHBTimeout(&_client);
        }
    }

protected:
    void clientDisconnect(WSclient_t* client) override {
        resetReceive();
        WebSocketsClient::clientDisconnect(client);
    }

private:
    std::unique_ptr<uint8_t, decltype(&std::free)> payload_{nullptr, &std::free};
    size_t headerBytes_ = 0, payloadBytes_ = 0;
    uint32_t lastProgressMs_ = 0;

    void resetReceive() {
        payload_.reset();
        headerBytes_ = payloadBytes_ = 0;
    }

    bool fill(uint8_t* data, size_t& used, size_t wanted) {
        if (used >= wanted) return true;
        const int available = _client.tcp->available();
        if (available > 0) {
            const size_t count = std::min<size_t>(available, wanted - used);
            const int read = _client.tcp->read(data + used, std::min<size_t>(count, 1024));
            if (read > 0) {
                used += read;
                lastProgressMs_ = millis();
            }
        }
        return used == wanted;
    }

    void receiveAvailable() {
        auto* header = _client.cWsHeader;
        auto& frame = _client.cWsHeaderDecode;
        if (headerBytes_ && uint32_t(millis() - lastProgressMs_) > WEBSOCKETS_TCP_TIMEOUT &&
            !_client.tcp->available()) {
            WebSockets::clientDisconnect(&_client, 1002);
            return;
        }
        if (!payload_) {
            if (!fill(header, headerBytes_, 2)) return;
            const uint8_t code = header[1] & 0x7f;
            const size_t lengthBytes = code == 126 ? 2 : code == 127 ? 8 : 0;
            const bool masked = header[1] & 0x80;
            if (!fill(header, headerBytes_, 2 + lengthBytes + (masked ? 4 : 0))) return;
            uint64_t length = lengthBytes ? 0 : code;
            for (size_t i = 0; i < lengthBytes; ++i) length = (length << 8) | header[2 + i];
            if (length > WEBSOCKETS_MAX_DATA_SIZE) {
                WebSockets::clientDisconnect(&_client, 1009);
                return;
            }
            frame.fin = header[0] & 0x80;
            frame.rsv1 = header[0] & 0x40;
            frame.rsv2 = header[0] & 0x20;
            frame.rsv3 = header[0] & 0x10;
            frame.opCode = static_cast<WSopcode_t>(header[0] & 0x0f);
            frame.mask = masked;
            frame.maskKey = masked ? header + 2 + lengthBytes : nullptr;
            frame.payloadLen = static_cast<size_t>(length);
            if (length) {
                payload_.reset(static_cast<uint8_t*>(std::malloc(frame.payloadLen + 1)));
                if (!payload_) {
                    WebSockets::clientDisconnect(&_client, 1011);
                    return;
                }
            }
        }
        if (!fill(payload_.get(), payloadBytes_, frame.payloadLen)) return;
        // The pinned dispatcher owns and frees its payload after the callback.
        auto* completed = payload_.release();
        headerBytes_ = payloadBytes_ = 0;
        handleWebsocketPayloadCb(&_client, true, completed);
    }
};

} // namespace spider

#endif
