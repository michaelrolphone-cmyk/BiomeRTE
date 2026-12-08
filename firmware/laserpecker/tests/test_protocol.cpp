#include "../include/lp_protocol.h"
#include "capture_vectors.h"
#include <algorithm>
#include <cassert>
#include <iostream>
#include <string>

static std::vector<uint8_t> hex(const char* s) {
  std::vector<uint8_t> out;
  const std::string text(s);
  assert(text.size() % 2 == 0);
  for (size_t i = 0; i < text.size(); i += 2)
    out.push_back(static_cast<uint8_t>(std::stoul(text.substr(i, 2), nullptr, 16)));
  return out;
}

static lp::Frame decode(const char* s) {
  const auto data = hex(s);
  lp::Decoder decoder;
  decoder.feed(data.data(), data.size());
  lp::Frame frame;
  assert(decoder.next(frame));
  assert(!decoder.next(frame));
  assert(decoder.badFrames() == 0);
  return frame;
}

static void capturedCommands() {
  assert(lp::versionQuery() == hex(captured::kVersionRequest));
  assert(lp::statusQuery() == hex(captured::kStatusRequest));
  assert(lp::stopCommand() == hex(captured::kStopRequest));
  assert(lp::uploadPrepareStop() == hex(captured::kUploadPrepareStop));
  assert(lp::uploadExitCommand() == hex(captured::kUploadExit));
  lp::Preview preview;
  preview.width = 200; preview.height = 102;
  preview.x = 400; preview.y = 449; preview.power = 2;
  assert(lp::previewCommand(preview) == hex(captured::kPreviewRequest));
  lp::Print print;
  print.fileId = 0x0006d65d; print.x = 400; print.y = 449;
  print.power = 100; print.wireSpeed = 30; print.passes = 1;
  assert(lp::printCommand(print) == hex(captured::kStartRequest));
  assert(lp::announcePackets(11) == hex(captured::kAnnounceRequest));
  const auto header = lp::makeLineHeader(200, 102, print.fileId, 342);
  assert(header.size() == 216);
  assert(lp::dataPacket(0, header.data(), header.size()) == hex(captured::kFirstPacket));
  const auto last = hex(captured::kLastPacket);
  assert(lp::dataPacket(10, last.data() + 7, 108) == last);
  assert(lp::parseAnnounceAck(decode(captured::kAnnounceReply)));
  assert(!lp::parseAnnounceAck(decode(captured::kPreviewReply)));
  assert(lp::parsePacketAck(decode(captured::kFirstPacketReply), 0, 216));
  assert(lp::parsePacketAck(decode(captured::kLastPacketReply), 10, 108));
  assert(!lp::parsePacketAck(decode(captured::kLastPacketReply), 9, 108));
  assert(!lp::parsePacketAck(decode(captured::kLastPacketReply), 10, 216));
  uint16_t software = 0;
  uint32_t hardware = 0;
  assert(lp::parseVersion(decode(captured::kVersionReply), software, hardware));
  assert(software == 102 && hardware == 0x0122b130);
  assert(!lp::parseVersion(decode(captured::kIdleReply), software, hardware));
  lp::Status status;
  assert(lp::parseStatus(decode(captured::kIdleReply), status));
  assert(status.mode == 6 && status.workState == 0 && status.error == 0);
  assert(lp::parseStatus(decode(captured::kRunningReply), status));
  assert(status.mode == 1 && status.workState == 1 && status.power == 100);
  assert(status.wireSpeed == 30 && status.fileId == 0x6d65d);
  assert(!lp::parseStatus(decode(captured::kVersionReply), status));
}

static void streamBoundaries() {
  const auto data = hex(captured::kVersionReply);
  // Exercise every BLE split boundary against a real captured reply.
  for (size_t cut = 0; cut < data.size(); ++cut) {
    lp::Decoder decoder;
    lp::Frame frame;
    decoder.feed(data.data(), cut);
    assert(!decoder.next(frame));
    decoder.feed(data.data() + cut, data.size() - cut);
    assert(decoder.next(frame));
    assert(frame.function == 0 && frame.payload.size() == 7);
    assert(!decoder.next(frame));
  }
  lp::Decoder decoder;
  lp::Frame frame;
  for (size_t i = 0; i < data.size(); ++i) {
    decoder.feed(data.data() + i, 1);
    assert(decoder.next(frame) == (i + 1 == data.size()));
  }
  auto stream = hex(captured::kIdleReply);
  const auto packetAck = hex(captured::kFirstPacketReply);
  stream.insert(stream.end(), data.begin(), data.end());
  stream.insert(stream.end(), packetAck.begin(), packetAck.end());
  decoder.feed(stream.data(), stream.size());
  assert(decoder.next(frame) && frame.payload.size() == 12);
  assert(decoder.next(frame) && frame.payload.size() == 7);
  assert(decoder.next(frame) && lp::parsePacketAck(frame, 0, 216));
  assert(!decoder.next(frame));

  auto bad = data;
  bad.back() ^= 1;
  bad.insert(bad.end(), data.begin(), data.end());
  decoder.feed(bad.data(), bad.size());
  assert(decoder.next(frame) && frame.payload.size() == 7);
  assert(decoder.badFrames() == 1);
  const uint8_t noise[] = {0, 0xaa, 0, 0xbb, 0xaa, 0xbb, 1, 0};
  decoder.feed(noise, sizeof noise);
  decoder.feed(data.data(), data.size());
  assert(decoder.next(frame) && frame.payload.size() == 7);
  assert(decoder.badFrames() == 2);

  // A partial length-delimited frame is retained until completion or an
  // explicit timeout clear; it is never interpreted as a successful reply.
  const uint8_t partial[] = {0xaa, 0xbb, 0xff, 0};
  decoder.feed(partial, sizeof partial);
  assert(!decoder.next(frame));
  decoder.clear();
  decoder.feed(data.data(), data.size());
  assert(decoder.next(frame));
  std::vector<uint8_t> overflow(100000, 0x42);
  overflow.insert(overflow.end(), data.begin(), data.end());
  decoder.feed(overflow.data(), overflow.size());
  assert(decoder.next(frame) && frame.payload.size() == 7);
  assert(!decoder.next(frame));
  assert(decoder.badFrames() == 3);

  // Validate the actual one-byte length boundary without truncation.
  const auto longest = lp::encode(0, std::vector<uint8_t>(252, 255));
  assert(longest.size() == 258 && longest[2] == 255);
  decoder.feed(longest.data(), longest.size());
  assert(decoder.next(frame) && frame.payload.size() == 252);
  assert(lp::encode(0, std::vector<uint8_t>(253, 0)).empty());
}

static void boundsAndAcks() {
  assert(lp::announcePackets(0).empty());
  assert(lp::announcePackets(lp::kMaxPackets + 1).empty());
  assert(lp::dataPacket(0, nullptr, 1).empty());
  const uint8_t zero = 0;
  assert(lp::dataPacket(0, &zero, 0).empty());
  assert(lp::dataPacket(0, &zero, 217).empty());
  assert(lp::dataPacket(lp::kMaxPackets, &zero, 1).empty());
  assert(lp::makeLineHeader(0, 1, 1, 1).empty());
  assert(lp::makeLineHeader(1001, 1, 1, 1).empty());
  assert(lp::makeLineHeader(1, 1, 1, 0).empty());
  assert(lp::makeLineHeader(1, 1, 1, UINT32_MAX).empty());
  lp::Preview preview;
  preview.width = 1000; preview.height = 1000;
  assert(!lp::previewCommand(preview).empty());
  preview.x = 1;
  assert(lp::previewCommand(preview).empty());
  preview.x = UINT16_MAX;
  assert(lp::previewCommand(preview).empty());
  lp::Print print;
  print.power = 101;
  assert(lp::printCommand(print).empty());
  print.power = 1; print.passes = 0;
  assert(lp::printCommand(print).empty());
  auto ack = decode(captured::kAnnounceReply);
  ack.payload[1] = 1;
  assert(!lp::parseAnnounceAck(ack)); // Newer LDS ACK is not legacy evidence.
  ack = decode(captured::kFirstPacketReply);
  ack.payload[3] = 1;
  assert(!lp::parsePacketAck(ack, 0, 216));
}

static void capturedLineGeometry() {
  constexpr size_t count = sizeof captured::kLines / sizeof captured::kLines[0];
  static_assert(count == 342, "original capture had 342 records");
  std::array<std::array<uint8_t, 200>, 102> bitmap{};
  for (auto& row : bitmap) row.fill(255);
  for (const auto& record : captured::kLines) {
    const uint16_t x = record[0], y = record[1], length = record[2];
    assert(y < 102 && length > 0);
    const int begin = (y & 1) ? int(x) - int(length) : x;
    const int end = (y & 1) ? x : int(x) + int(length);
    assert(begin >= 0 && end <= 200);
    for (int i = begin; i < end; ++i) {
      assert(bitmap[y][i] == 255); // All captured intervals are disjoint.
      bitmap[y][i] = 0;
    }
  }
  // The inferred convention must reproduce every actual line, including the
  // direction and exclusive odd-row endpoint; single examples are insufficient.
  size_t n = 0;
  for (uint16_t y = 0; y < 102; ++y) {
    const auto lines = lp::bitmapRow(bitmap[y].data(), 200, y);
    for (const auto& line : lines) {
      assert(n < count);
      assert(line.x == captured::kLines[n][0]);
      assert(line.y == captured::kLines[n][1]);
      assert(line.length == captured::kLines[n][2]);
      ++n;
    }
  }
  assert(n == count);
  const std::array<uint8_t, 6> capturedFirst{{0, 9, 0, 30, 0, 20}};
  assert(lp::lineRecord({9, 30, 20}) == capturedFirst);
  std::array<uint8_t, 1000> alternating{};
  for (size_t i = 0; i < alternating.size(); ++i) alternating[i] = (i & 1) ? 255 : 0;
  assert(lp::bitmapRow(alternating.data(), 1000, 0).size() == 500);
  assert(lp::bitmapRow(alternating.data(), 1000, 1).size() == 500);
  assert(lp::bitmapRow(nullptr, 1, 0).empty());
  assert(lp::bitmapRow(alternating.data(), 1001, 0).empty());
}

int main() {
  capturedCommands();
  streamBoundaries();
  boundsAndAcks();
  capturedLineGeometry();
  std::cout << "LP1 protocol tests passed: external wire vectors, 342 line records, "
               "stream boundaries, corrupt frames, bounded buffers and validation.\n";
}
