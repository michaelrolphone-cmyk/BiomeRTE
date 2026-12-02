#include "actuator_rx.h"
#include "vendor_methods.inc"
#include <iostream>

struct Pair {
    int fds[2];
    Tcp tcp;
    Pair() :tcp{-1} { assert(socketpair(AF_UNIX,SOCK_STREAM,0,fds)==0); tcp.fd=fds[0]; }
    ~Pair() { close(fds[0]); close(fds[1]); }
    void write(const std::string& data) {
        assert(send(fds[1], data.data(), data.size(),0)==ssize_t(data.size()));
    }
};
template<class Client> int delayedFrame(unsigned& calls) {
    Pair pair;
    Client client;
    client.attach(&pair.tcp);
    pair.write(std::string("\x81\x05" "A",3));
    std::thread delayed([&] {
        std::this_thread::sleep_for(std::chrono::milliseconds(180));
        pair.write("BCDE");
    });
    uint32_t longest=0;
    while(client.received.empty()) {
        auto start=millis();
        client.loop();
        longest=std::max(longest,uint32_t(millis()-start));
        ++calls;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    delayed.join();
    assert(client.received[0].bytes=="ABCDE");
    return longest;
}

int main() {
    unsigned beforeCalls=0,afterCalls=0;
    int before=delayedFrame<WebSocketsClient>(beforeCalls);
    int after=delayedFrame<spider::ActuatorReceiveClient>(afterCalls);
    assert(before>=130 && beforeCalls==1 && after<60 && afterCalls>20);
    std::cout<<"Stock longest dispatch "<<before<<" ms, bounded "<<after
             <<" ms, scheduler turns during split frame "<<afterCalls<<"\n";

    Pair pair;
    spider::ActuatorReceiveClient client;
    client.attach(&pair.tcp);
    // Split an extended length header, mask and fragmented payload into single bytes.
    std::string frame{"\x01\xfe\x00\x82\x11\x22\x33\x44",8};
    const std::string mask=frame.substr(4);
    for(int i=0;i<130;++i) frame.push_back('a'^mask[i%4]);
    for(char c:frame) { pair.write(std::string(1,c)); client.loop(); }
    assert(client.received.size()==1 && client.received[0].opcode==WSop_text &&
           !client.received[0].fin && client.received[0].bytes==std::string(130,'a'));
    pair.write(std::string("\x89\x01!\x80\x01X\x8a\x00",8));
    for(int i=0;i<3;++i) client.loop();
    assert(client.sent[0].opcode==WSop_pong && client.sent[0].bytes=="!");
    assert(client.received[2].opcode==WSop_continuation && client.received[2].fin);
    assert(client.received[3].opcode==WSop_pong);
    // Larger than the MCU receive window; data must be drained incrementally.
    frame=std::string("\x82\x7e\x1f\x40",4)+std::string(8000,'z');
    for(size_t i=0;i<frame.size();i+=500) { pair.write(frame.substr(i,500)); client.loop(); }
    assert(client.received.back().bytes==std::string(8000,'z'));
    pair.write(std::string("\x88\x02\x03\xe8",4)); client.loop();
    assert(!client.connected() && client.sent.back().opcode==WSop_close);

    client.attach(&pair.tcp);
    pair.write(std::string("\x81\x7f\x00\x00\x00\x01\x00\x00\x00\x00",10));
    client.loop();
    assert(!client.connected() && client.sent.back().bytes==std::string("\x03\xf1",2));

    client.attach(&pair.tcp);
    pair.write(std::string("\x81\x04" "A",3)); client.loop();
    timeOffsetMs+=WEBSOCKETS_TCP_TIMEOUT+1;
    client.loop();
    assert(!client.connected() && client.sent.back().bytes==std::string("\x03\xea",2));
    client.attach(&pair.tcp);
    pair.write(std::string("\x81\x02OK",4)); client.loop();
    assert(client.received.back().bytes=="OK");

    // New receiver challenges prove the previous clock response was accepted.
    const auto timeout = spider::ActuatorReceiveClient::peerClockTimeoutMs;
    for (unsigned i=0; i<3; ++i) {
        timeOffsetMs += timeout - 100;
        client.observedPeerClock(std::to_string(i).c_str());
        client.loop();
        assert(client.connected());
    }
    // The transport still claims connected and there is no partial frame.
    // No application command or servo transition is sent to recover the link.
    const auto incoming = client.received.size(), outgoing = client.sent.size();
    timeOffsetMs += timeout / 2;
    client.observedPeerClock("2");
    timeOffsetMs += timeout / 2 + 1;
    client.loop();
    assert(pair.tcp.aborted && !client.connected());
    assert(client.received.size()==incoming && client.sent.size()==outgoing);
    client.attach(&pair.tcp);
    pair.write(std::string("\x81\x03NEW",5)); client.loop();
    assert(client.connected() && client.received.back().bytes=="NEW");
    // An accepted TCP connection can also go silent during the WS upgrade.
    Pair handshake;
    spider::ActuatorReceiveClient upgrading;
    upgrading.attach(&handshake.tcp, WSC_HEADER);
    upgrading.loop();
    timeOffsetMs += timeout + 1;
    upgrading.loop();
    assert(handshake.tcp.aborted && upgrading.received.empty() && upgrading.sent.empty());
}
