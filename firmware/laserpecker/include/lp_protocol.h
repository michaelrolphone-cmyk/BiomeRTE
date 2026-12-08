#pragma once

// Independent implementation of observed first-generation LaserPecker frames.
// See ../PROTOCOL.md for capture provenance and the limits of the evidence.
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

namespace lp {

constexpr uint16_t kService = 0x1000;
constexpr uint16_t kWriteCharacteristic = 0x1001;
constexpr uint16_t kNotifyCharacteristic = 0x1002;
constexpr size_t kPacketPayload = 216;
constexpr size_t kPacketFrame = 225;
constexpr uint16_t kUploadMtu = 228;  // 225-byte value + three-byte ATT header.
constexpr uint16_t kAreaUnits = 1000;  // Provisional 100 mm at 10 units/mm.
constexpr uint16_t kMaxPackets = 4850; // Android application's documented limit.

struct Frame {
  uint8_t function = 0;
  std::vector<uint8_t> payload;
};

inline std::vector<uint8_t> encode(uint8_t function,
                                   const std::vector<uint8_t>& payload) {
  if (payload.size() > 252) return {};
  std::vector<uint8_t> out;
  out.reserve(payload.size() + 6);
  out.push_back(0xaa);
  out.push_back(0xbb);
  out.push_back(static_cast<uint8_t>(payload.size() + 3));
  out.push_back(function);
  uint16_t checksum = function;
  for (uint8_t b : payload) {
    out.push_back(b);
    checksum = static_cast<uint16_t>(checksum + b);
  }
  out.push_back(static_cast<uint8_t>(checksum >> 8));
  out.push_back(static_cast<uint8_t>(checksum));
  return out;
}

class Decoder {
 public:
  // Feed and next must be called from the same task or externally serialized.
  // At most 1024 received bytes are retained. On overflow retain the newest
  // bytes, report a framing error, and search for the next complete frame.
  void feed(const uint8_t* data, size_t length) {
    if (!data || !length) return;
    if (length >= buffer_.size()) {
      if (size_ || length > buffer_.size()) markBad();
      data += length - buffer_.size();
      length = buffer_.size();
      size_ = 0;
    } else if (size_ + length > buffer_.size()) {
      drop(size_ + length - buffer_.size());
      markBad();
    }
    std::memcpy(buffer_.data() + size_, data, length);
    size_ += length;
  }

  bool next(Frame& frame) {
    while (size_ >= 2) {
      if (buffer_[0] != 0xaa || buffer_[1] != 0xbb) {
        drop(1);
        continue;
      }
      if (size_ < 3) return false;
      if (buffer_[2] < 3) {
        markBad();
        drop(1);
        continue;
      }
      const size_t length = static_cast<size_t>(buffer_[2]) + 3;
      if (size_ < length) return false;
      uint16_t sum = 0;
      for (size_t i = 3; i < length - 2; ++i)
        sum = static_cast<uint16_t>(sum + buffer_[i]);
      const uint16_t expected = static_cast<uint16_t>(
          (static_cast<uint16_t>(buffer_[length - 2]) << 8) |
          buffer_[length - 1]);
      if (sum != expected) {
        markBad();
        drop(1);
        continue;
      }
      frame.function = buffer_[3];
      frame.payload.assign(buffer_.begin() + 4, buffer_.begin() + length - 2);
      drop(length);
      return true;
    }
    return false;
  }

  void clear() { size_ = 0; }
  uint32_t badFrames() const { return bad_; }

 private:
  void drop(size_t n) {
    if (n >= size_) {
      size_ = 0;
      return;
    }
    std::memmove(buffer_.data(), buffer_.data() + n, size_ - n);
    size_ -= n;
  }
  void markBad() { if (bad_ != UINT32_MAX) ++bad_; }
  std::array<uint8_t, 1024> buffer_{};
  size_t size_ = 0;
  uint32_t bad_ = 0;
};

inline void append16(std::vector<uint8_t>& dst, uint16_t value) {
  dst.push_back(static_cast<uint8_t>(value >> 8));
  dst.push_back(static_cast<uint8_t>(value));
}
inline void append32(std::vector<uint8_t>& dst, uint32_t value) {
  dst.push_back(static_cast<uint8_t>(value >> 24));
  dst.push_back(static_cast<uint8_t>(value >> 16));
  dst.push_back(static_cast<uint8_t>(value >> 8));
  dst.push_back(static_cast<uint8_t>(value));
}

// These tags and positions reproduce the Android app's observed LP1 requests.
inline std::vector<uint8_t> versionQuery() {
  return encode(0x00, {0x03, 0x0b, 0x00, 0x00, 0x00});
}
inline std::vector<uint8_t> statusQuery() {
  return encode(0x00, {0x00, 0x06, 0x00, 0x00, 0x00});
}
inline std::vector<uint8_t> settingsQuery() {
  return encode(0x00, {0x02, 0x0c, 0x00, 0x00, 0x00});
}
inline std::vector<uint8_t> stopCommand() {
  return encode(0xff, {0x16, 0x00, 0x00, 0x00, 0x00});
}
inline std::vector<uint8_t> uploadPrepareStop() {
  return encode(0xff, {0x20, 0x00, 0x00, 0x00, 0x00});
}
inline std::vector<uint8_t> uploadExitCommand() {
  return encode(0xff, {0x19, 0x00, 0x00, 0x00, 0x00});
}

// Query replies do not carry the query selector. The caller must serialize
// queries and interpret the frame according to the request it is awaiting.
inline bool parseVersion(const Frame& frame, uint16_t& software,
                         uint32_t& hardware) {
  if (frame.function != 0x00 || frame.payload.size() != 7) return false;
  software = static_cast<uint16_t>((uint16_t(frame.payload[0]) << 8) |
                                   frame.payload[1]);
  hardware = (uint32_t(frame.payload[2]) << 24) |
             (uint32_t(frame.payload[3]) << 16) |
             (uint32_t(frame.payload[4]) << 8) | frame.payload[5];
  return true;
}

struct Status {
  uint8_t mode = 0;
  uint8_t workState = 0;
  uint8_t progress = 0;
  uint8_t power = 0;
  uint8_t wireSpeed = 0;
  uint8_t error = 0;
  uint32_t fileId = 0;
};
inline bool parseStatus(const Frame& frame, Status& status) {
  if (frame.function != 0x00 || frame.payload.size() < 11) return false;
  status.mode = frame.payload[0];
  status.workState = frame.payload[1];
  status.progress = frame.payload[2];
  status.power = frame.payload[3];
  status.wireSpeed = frame.payload[4];
  status.error = frame.payload[5];
  status.fileId = (uint32_t(frame.payload[7]) << 24) |
                  (uint32_t(frame.payload[8]) << 16) |
                  (uint32_t(frame.payload[9]) << 8) | frame.payload[10];
  return true;
}

struct Preview {
  uint16_t width = 0, height = 0, x = 0, y = 0;
  uint8_t power = 2;
};
inline bool validBox(uint16_t width, uint16_t height, uint16_t x, uint16_t y) {
  return width && height && uint32_t(x) + width <= kAreaUnits &&
         uint32_t(y) + height <= kAreaUnits;
}
inline std::vector<uint8_t> previewCommand(const Preview& preview) {
  if (!validBox(preview.width, preview.height, preview.x, preview.y) ||
      !preview.power || preview.power > 100) return {};
  std::vector<uint8_t> data{2};
  append16(data, preview.width);
  append16(data, preview.height);
  append16(data, preview.x);
  append16(data, preview.y);
  data.insert(data.end(), {0x60, 4, preview.power, 0, 0});
  return encode(2, data);
}

inline std::vector<uint8_t> announcePackets(uint16_t count) {
  if (!count || count > kMaxPackets) return {};
  return encode(5, {1, uint8_t(count >> 8), uint8_t(count), 0x20, 0});
}
inline bool parseAnnounceAck(const Frame& frame) {
  // On the captured legacy LP1, the ready reply's rev byte is ZERO.
  // Requiring the newer LDS rev==1 would reject every observed LP1 upload.
  return frame.function == 5 && frame.payload.size() == 5 &&
         frame.payload[0] == 1 && frame.payload[1] == 0 &&
         frame.payload[2] == 0 && frame.payload[3] == 0 &&
         frame.payload[4] == 0;
}
inline std::vector<uint8_t> dataPacket(uint16_t index, const uint8_t* bytes,
                                     size_t useful) {
  if (!bytes || !useful || useful > kPacketPayload || index >= kMaxPackets)
    return {};
  std::vector<uint8_t> data(3 + kPacketPayload, 0);
  data[0] = static_cast<uint8_t>(index >> 8);
  data[1] = static_cast<uint8_t>(index);
  data[2] = static_cast<uint8_t>(useful);
  std::memcpy(data.data() + 3, bytes, useful);
  return encode(0xd0, data);
}
inline bool parsePacketAck(const Frame& frame, uint16_t index, uint8_t useful) {
  return frame.function == 0xd0 && frame.payload.size() == 5 &&
         frame.payload[0] == static_cast<uint8_t>(index >> 8) &&
         frame.payload[1] == static_cast<uint8_t>(index) &&
         frame.payload[2] == useful && frame.payload[3] == 0 &&
         frame.payload[4] == 0;
}

inline std::vector<uint8_t> makeLineHeader(uint16_t width, uint16_t height,
                                        uint32_t fileId, uint32_t lineCount) {
  if (!validBox(width, height, 0, 0) || !lineCount ||
      lineCount > uint32_t(kMaxPackets - 1) * kPacketPayload / 6) return {};
  std::vector<uint8_t> data{0x40};
  append16(data, width);
  append16(data, height);
  append32(data, fileId);
  append32(data, lineCount);
  data.resize(kPacketPayload, 0);
  return data;
}

struct Line { uint16_t x, y, length; };
inline std::array<uint8_t, 6> lineRecord(const Line& line) {
  return {{uint8_t(line.x >> 8), uint8_t(line.x), uint8_t(line.y >> 8),
           uint8_t(line.y), uint8_t(line.length >> 8), uint8_t(line.length)}};
}

// The serpentine convention is inferred from all 342 captured line records:
// even rows use the left boundary; odd rows use the right exclusive boundary.
// Zero is burn; every nonzero input pixel is skip. No grayscale is transmitted.
inline std::vector<Line> bitmapRow(const uint8_t* pixels, uint16_t width,
                                  uint16_t y) {
  if (!pixels || !width || width > kAreaUnits || y >= kAreaUnits) return {};
  std::vector<Line> lines;
  if (!(y & 1)) {
    uint16_t x = 0;
    while (x < width) {
      while (x < width && pixels[x] != 0) ++x;
      const uint16_t begin = x;
      while (x < width && pixels[x] == 0) ++x;
      if (x > begin) lines.push_back({begin, y, uint16_t(x - begin)});
    }
  } else {
    uint16_t x = width;
    while (x > 0) {
      while (x > 0 && pixels[x - 1] != 0) --x;
      const uint16_t end = x;
      while (x > 0 && pixels[x - 1] == 0) --x;
      if (end > x) lines.push_back({end, y, uint16_t(end - x)});
    }
  }
  return lines;
}

struct Print {
  uint32_t fileId = 0;
  uint16_t x = 0, y = 0;
  uint8_t power = 100, wireSpeed = 30, passes = 1;
};
inline std::vector<uint8_t> printCommand(const Print& print) {
  if (print.x >= kAreaUnits || print.y >= kAreaUnits || !print.power ||
      print.power > 100 || !print.wireSpeed || print.wireSpeed > 100 ||
      !print.passes) return {};
  std::vector<uint8_t> data{1, print.power, print.wireSpeed};
  append32(data, print.fileId);
  append16(data, print.x);
  append16(data, print.y);
  // These trailing fields reproduce the captured first-generation job. Their
  // complete semantics are unresolved. Do not substitute an LP2/LP5 command.
  data.insert(data.end(), {0x1a, print.passes, 1, 0, 0, 3});
  return encode(1, data);
}

}  // namespace lp
