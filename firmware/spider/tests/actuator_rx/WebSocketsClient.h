#pragma once
// POSIX transport and event recorder for the pinned library's real frame parser.
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <string>
#include <thread>
#include <vector>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

#define WEBSOCKETS_NETWORK_TYPE 1
#define NETWORK_ESP8266_ASYNC 2
#define WEBSOCKETS_TCP_TIMEOUT 5000
#define WEBSOCKETS_MAX_HEADER_SIZE 14
#define WEBSOCKETS_MAX_DATA_SIZE 15360
#define DEBUG_WEBSOCKETS(...)
#define NODEBUG_WEBSOCKETS
#define WEBSOCKETS_YIELD() std::this_thread::yield()
#define WEBSOCKETS_YIELD_MORE() std::this_thread::sleep_for(std::chrono::milliseconds(1))

inline uint32_t timeOffsetMs = 0;
inline uint32_t millis() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count() + timeOffsetMs;
}
struct Tcp {
    int fd;
    bool aborted = false;
    bool connected() const { return !aborted; }
    void abort() { aborted = true; }
    int available() const { int n=0; assert(ioctl(fd,FIONREAD,&n)==0); return n; }
    int read(uint8_t* p,size_t n) { return recv(fd,p,n,MSG_DONTWAIT); }
};
enum WSopcode_t { WSop_continuation=0, WSop_text=1, WSop_binary=2, WSop_close=8, WSop_ping=9, WSop_pong=10 };
enum { WSC_NOT_CONNECTED, WSC_HEADER, WSC_CONNECTED };
struct WSMessageHeader_t {
    bool fin{},rsv1{},rsv2{},rsv3{},mask{};
    WSopcode_t opCode{};
    size_t payloadLen{};
    uint8_t* maskKey{};
};
struct WSclient_t {
    Tcp* tcp{};
    int status=WSC_CONNECTED;
    bool pongReceived{};
    uint8_t cWsRXsize{}, cWsHeader[14]{};
    WSMessageHeader_t cWsHeaderDecode{};
};
struct Event { WSopcode_t opcode; std::string bytes; bool fin; };
class WebSockets {
protected:
    using WSreadWaitCb=std::function<void(WSclient_t*,bool)>;
    virtual void clientDisconnect(WSclient_t*)=0;
    virtual void messageReceived(WSclient_t*,WSopcode_t,uint8_t*,size_t,bool)=0;
    void clientDisconnect(WSclient_t*,uint16_t,char* = nullptr,size_t = 0);
    bool sendFrame(WSclient_t*,WSopcode_t op,uint8_t* data,size_t size) {
        sent.push_back({op,std::string(reinterpret_cast<char*>(data),size),true});
        return true;
    }
    bool readCb(WSclient_t*,uint8_t*,size_t,WSreadWaitCb);
    void handleWebsocket(WSclient_t*);
    bool handleWebsocketWaitFor(WSclient_t*,size_t);
    void handleWebsocketCb(WSclient_t*);
    void handleWebsocketPayloadCb(WSclient_t*,bool,uint8_t*);
public:
    std::vector<Event> sent;
};
class WebSocketsClient : protected WebSockets {
protected:
    WSclient_t _client;
    void messageReceived(WSclient_t*,WSopcode_t op,uint8_t* ptr,size_t n,bool fin) override {
        received.push_back({op,n?std::string(reinterpret_cast<char*>(ptr),n):std::string(),fin});
    }
    void clientDisconnect(WSclient_t*) override { _client.status=WSC_NOT_CONNECTED; }
    bool clientIsConnected(WSclient_t* c) { return c->tcp && c->tcp->connected(); }
    void handleHBPing() {}
    void handleHBTimeout(WSclient_t*) {}
public:
    using WebSockets::sent;
    std::vector<Event> received;
    void attach(Tcp* t, int state=WSC_CONNECTED) { t->aborted=false; _client.tcp=t; _client.status=state; }
    void loop() { if (_client.tcp->available()) handleWebsocket(&_client); }
    bool connected() const { return _client.status==WSC_CONNECTED; }
};
