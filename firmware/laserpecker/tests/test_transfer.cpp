#include "lp_transfer.h"
#include <cassert>
#include <iostream>
#include <vector>

static lp::Frame ack(uint16_t index, uint8_t useful) {
  lp::Frame frame;
  frame.function = 0xd0;
  frame.payload = {uint8_t(index >> 8), uint8_t(index), useful, 0, 0};
  return frame;
}
static lp::Frame echo(uint8_t tag) {
  lp::Frame frame;
  frame.function = 0xff;
  frame.payload = {tag, 0, 0, 0, 0};
  return frame;
}
static lp::Frame ready() {
  lp::Frame frame;
  frame.function = 5;
  frame.payload = {1, 0, 0, 0, 0};
  return frame;
}
static std::vector<uint8_t> packet(uint16_t index) {
  uint8_t data[216] = {};
  return lp::dataPacket(index, data, index == 0 ? 216 : 6);
}
int main() {
  std::vector<std::vector<uint8_t>> writes;
  auto sender = [&](const std::vector<uint8_t>& bytes) { writes.push_back(bytes); return true; };
  lp::Transfer t;
  assert(t.begin(2, 0, sender, packet));
  assert(writes.size() == 1 && writes[0] == lp::uploadPrepareStop());
  assert(!t.begin(2, 0, sender, packet));
  t.receive(echo(0x16), 1);  // Stop button ACK is not the prepare ACK.
  assert(writes.size() == 1);
  t.receive(echo(0x20), 2);
  t.tick(121);
  assert(writes.size() == 1);
  t.tick(122);
  assert(writes.size() == 2 && writes[1] == lp::announcePackets(2));
  auto wrongReady = ready();
  wrongReady.payload[1] = 1; // Modern LP2's success value is not the LP1 ACK.
  t.receive(wrongReady, 123);
  assert(writes.size() == 2);
  t.receive(ready(), 124);
  assert(writes.size() == 2);
  t.tick(244);
  assert(writes.size() == 3);
  t.receive(ack(1, 216), 245);
  t.receive(ack(0, 6), 246);
  assert(t.acknowledged() == 0 && writes.size() == 3);
  t.receive(ack(0, 216), 247);
  t.tick(367);
  assert(t.acknowledged() == 1 && writes.size() == 4);
  t.receive(ack(0, 216), 368); // A duplicate ACK must not skip the next packet.
  assert(writes.size() == 4);
  t.receive(ack(1, 6), 369);
  assert(writes.size() == 4);
  t.tick(489);
  assert(t.state() == lp::Transfer::State::Closing);
  assert(writes.size() == 5 && writes.back() == lp::uploadExitCommand());
  assert(t.active());       // All data ACKs alone do not complete the transfer.
  t.receive(echo(0x19), 490);
  assert(t.state() == lp::Transfer::State::Complete && !t.active());
  for (const auto& bytes : writes) assert(bytes[3] != 1); // Never auto-start.

  writes.clear();
  assert(t.begin(2, 100, sender, packet));
  t.tick(10099);
  assert(t.active());
  t.receive(echo(0x19), 10099); // Unrelated replies do not extend the timeout.
  t.tick(10100);
  assert(t.state() == lp::Transfer::State::Failed && writes.size() == 1);
  t.receive(echo(0x20), 10101); // Late reply must not resume a failed transfer.
  assert(writes.size() == 1);

  assert(t.begin(2, UINT32_MAX - 99, sender, packet));
  t.tick(9900); // millis() rollover.
  assert(t.state() == lp::Transfer::State::Failed);
  assert(t.begin(2, 0, sender, packet));
  t.abort("Disconnected");
  const size_t before = writes.size();
  t.receive(echo(0x20), 1);
  assert(writes.size() == before && !t.active());
  assert(!t.begin(1, 0, sender, packet));
  assert(!t.begin(4851, 0, sender, packet));
  auto failed = [](const std::vector<uint8_t>&) { return false; };
  assert(!t.begin(2, 0, failed, packet));
  assert(t.state() == lp::Transfer::State::Failed);

  auto broken = [](uint16_t) { return std::vector<uint8_t>{}; };
  assert(t.begin(2, 0, sender, broken));
  t.receive(echo(0x20), 1);
  t.tick(121);
  t.receive(ready(), 122);
  t.tick(242);
  assert(t.state() == lp::Transfer::State::Failed);
  std::cout << "Transfer tests passed: exact ACKs, duplicates, timeout, disconnect, no automatic start\n";
}
