// Exercise the production sender with a queue that can refuse the complete
// lwIP copy. No blocking write/flush implementation exists in the test.
#include <cassert>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

struct JsonDocument {
    std::string text;
    bool overflowed() const { return false; }
};
size_t measureJson(const JsonDocument& doc) { return doc.text.size(); }
size_t serializeJson(const JsonDocument& doc, uint8_t* dest, size_t size) {
    assert(size >= doc.text.size());
    memcpy(dest, doc.text.data(), doc.text.size());
    return doc.text.size();
}
constexpr unsigned TCP_SND_BUF = 2920, TCP_WRITE_FLAG_COPY = 1;
constexpr int ERR_OK = 0, WSop_text = 1, WSC_CONNECTED = 3;
constexpr uint32_t RANDOM_REG32 = 0x8f6ab932;
struct tcp_pcb {
    unsigned room = TCP_SND_BUF, snd_wnd = 32000;
    void* unsent = nullptr;
    bool memoryPressure = false;
    unsigned writes = 0, outputs = 0;
    std::vector<std::vector<uint8_t>> frames;
};
unsigned tcp_sndbuf(const tcp_pcb* p) { return p->room; }
int tcp_write(tcp_pcb* p, const void* data, size_t size, unsigned flags) {
    assert(flags == TCP_WRITE_FLAG_COPY);
    ++p->writes;
    if (p->memoryPressure || p->room < size) return -1;
    auto* bytes = static_cast<const uint8_t*>(data);
    p->frames.emplace_back(bytes, bytes + size);
    p->room -= size;
    return ERR_OK;
}
void tcp_output(tcp_pcb* p) { ++p->outputs; }

struct ClientContext {
    tcp_pcb pcb;
    tcp_pcb* getPCB() { return &pcb; }
};
using IPAddress = uint32_t;
class WiFiClient {
public:
    IPAddress remoteIP() const { return 0x7f000001; }
    explicit WiFiClient(ClientContext* context) : _client(context) {}
protected:
    ClientContext* _client;
};
class WebSocketsClient {
public:
    void attach(WiFiClient* wifi) { _client.tcp = wifi; _client.status = WSC_CONNECTED; }
protected:
    struct Client { int status = 0; WiFiClient* tcp = nullptr; } _client;
    void createHeader(uint8_t* p, int op, size_t length, bool mask, uint8_t* key, bool fin) {
        assert(op == WSop_text && fin && mask);
        *p++ = 0x81;
        if (length < 126) *p++ = 0x80 | length;
        else { *p++ = 0xfe; *p++ = length >> 8; *p++ = length; }
        memcpy(p, key, 4);
    }
};
// The receive client is qualified separately against the pinned vendor parser.
#define SPIDER_ACTUATOR_RX_H
namespace spider { using ActuatorReceiveClient = WebSocketsClient; }
#include "../../src/actuator_tx.h"
#include "../../src/wireless_motion.h"

std::string decoded(const std::vector<uint8_t>& f) {
    assert(f[0] == 0x81 && (f[1] & 0x80));
    size_t head = (f[1] & 127) == 126 ? 8 : 6;
    size_t bytes = head == 8 ? (unsigned(f[2]) << 8) + f[3] : (f[1] & 127);
    assert(bytes + head == f.size());
    std::string s;
    for (size_t i = 0; i < bytes; ++i) s += char(f[head + i] ^ f[head - 4 + i % 4]);
    return s;
}

int main() {
    using namespace spider;
    ClientContext context;
    auto& pcb = context.pcb;
    WiFiClient wifi(&context);
    ActuatorSocket socket;
    WirelessFeedback sampler;
    assert(!socket.canSample() && !socket.canSendClock());
    socket.attach(&wifi);
    sampler.connected(0);
    // The first sample is still waiting for the network to carry it. During
    // 2.6 seconds of backpressure, the original motion deadline still fires.
    MotionEngine motion;
    assert(motion.command({Kind::Walk, Action::Forward, 1, 400}, 0));
    std::string first(817, 'a');
    assert(socket.trySend({first}, true));
    pcb.unsent = &pcb; pcb.snd_wnd = 0;
    for (uint32_t now = 1; now <= 2600; ++now) {
        tickWirelessMotion(motion, now, true);
        if (now == 400) assert(motion.state() != State::Walking);
        if (sampler.sampleDue(now, 50)) assert(!socket.canSample());
    }
    assert(pcb.writes == 1 && pcb.outputs == 1 && decoded(pcb.frames[0]) == first);
    // Room for a control reply remains when a full telemetry frame won't fit.
    pcb.unsent = nullptr; pcb.snd_wnd = 32000; pcb.room = 840;
    assert(!socket.trySend({first}, true) && pcb.writes == 1);
    assert(socket.canSendClock() && socket.trySend({"clock"}, false));
    assert(decoded(pcb.frames.back()) == "clock");
    // TCP can also reject for segment memory even when snd_buf reports space.
    pcb.room = TCP_SND_BUF; pcb.memoryPressure = true;
    assert(!socket.trySend({first}, true) && pcb.outputs == 2 && pcb.frames.size() == 2);
    // On recovery, no stale snapshots replay and no receiver ACK is needed.
    pcb.memoryPressure = false;
    assert(!sampler.sampleDue(2601, 50));
    assert(sampler.sampleDue(2650, 50) && sampler.sequence() == 53);
    std::string fresh(2100, 'b');
    assert(socket.canSample() && socket.trySend({fresh}, true));
    assert(decoded(pcb.frames.back()) == fresh && pcb.outputs == 3);
}
