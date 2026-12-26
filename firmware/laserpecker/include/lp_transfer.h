#pragma once
#include "lp_protocol.h"
#include <functional>

namespace lp {

// One caller owns this state machine. BLE notifications are queued to that
// caller. Every data packet needs its matching application ACK; a successful
// GATT write alone never completes a packet or a job. No automatic retries.
class Transfer {
 public:
  enum class State { Idle, Preparing, ReadyToAnnounce, Announcing, ReadyToSend, Sending, ReadyToClose, Closing, Complete, Failed };
  using Sender = std::function<bool(const std::vector<uint8_t>&)>;
  using Reader = std::function<std::vector<uint8_t>(uint16_t)>;
  static constexpr uint32_t kAckTimeoutMs = 10000;
  static constexpr uint32_t kPacingMs = 120;

  bool begin(uint16_t packets, uint32_t now, Sender sender, Reader reader) {
    if (active() || packets < 2 || packets > kMaxPackets) return false;
    count_ = packets;
    acknowledged_ = 0;
    index_ = 0;
    sender_ = sender;
    reader_ = reader;
    error_ = "";
    state_ = State::Preparing;
    send(uploadPrepareStop(), now);
    return state_ != State::Failed;
  }

  void receive(const Frame& frame, uint32_t now) {
    if (state_ == State::Preparing && echo(frame, 0x20)) {
      state_ = State::ReadyToAnnounce;
      readyAt_ = now;
    } else if (state_ == State::Announcing && parseAnnounceAck(frame)) {
      state_ = State::ReadyToSend;
      readyAt_ = now;
    } else if (state_ == State::Sending && parsePacketAck(frame, index_, useful_)) {
      ++acknowledged_;
      ++index_;
      if (index_ == count_) {
        state_ = State::ReadyToClose;
      } else {
        state_ = State::ReadyToSend;
      }
      readyAt_ = now;
    } else if (state_ == State::Closing && echo(frame, 0x19)) {
      state_ = State::Complete;
    }
    // Unrelated, stale, malformed and out-of-order ACKs never advance or renew
    // the deadline. A missing exact ACK leaves the outcome unconfirmed.
  }

  void tick(uint32_t now) {
    if (state_ == State::ReadyToAnnounce || state_ == State::ReadyToSend || state_ == State::ReadyToClose) {
      if (uint32_t(now - readyAt_) < kPacingMs) return;
      if (state_ == State::ReadyToAnnounce) {
        state_ = State::Announcing;
        send(announcePackets(count_), now);
      } else if (state_ == State::ReadyToSend) {
        state_ = State::Sending;
        sendPacket(now);
      } else {
        state_ = State::Closing;
        send(uploadExitCommand(), now);
      }
    } else if (active() && uint32_t(now - sentAt_) >= kAckTimeoutMs)
      fail("Timed out awaiting the matching device ACK; transfer not confirmed");
  }
  void abort(const char* reason) { if (active()) fail(reason); }
  bool active() const {
    return state_ >= State::Preparing && state_ <= State::Closing;
  }
  State state() const { return state_; }
  uint16_t acknowledged() const { return acknowledged_; }
  uint16_t packets() const { return count_; }
  const char* error() const { return error_; }

 private:
  static bool echo(const Frame& frame, uint8_t tag) {
    return frame.function == 0xff && frame.payload == std::vector<uint8_t>({tag, 0, 0, 0, 0});
  }
  void fail(const char* reason) { state_ = State::Failed; error_ = reason; }
  void send(const std::vector<uint8_t>& bytes, uint32_t now) {
    sentAt_ = now;
    if (bytes.empty() || !sender_(bytes)) fail("Bluetooth write failed; transfer not confirmed");
  }
  void sendPacket(uint32_t now) {
    auto packet = reader_(index_);
    if (packet.size() != kPacketFrame || packet[3] != 0xd0 ||
        packet[4] != uint8_t(index_ >> 8) || packet[5] != uint8_t(index_)) {
      fail("Staged file could not supply the expected data packet");
      return;
    }
    useful_ = packet[6];
    if (!useful_ || useful_ > kPacketPayload) {
      fail("Invalid data packet payload length");
      return;
    }
    send(packet, now);
  }
  State state_ = State::Idle;
  uint16_t count_ = 0, index_ = 0, acknowledged_ = 0;
  uint8_t useful_ = 0;
  uint32_t sentAt_ = 0, readyAt_ = 0;
  const char* error_ = "";
  Sender sender_;
  Reader reader_;
};
}  // namespace lp
