#include <Arduino.h>
#include <ArduinoJson.h>
#include <LittleFS.h>
#include <NimBLEDevice.h>
#include <Preferences.h>
#include <Update.h>
#include <WebServer.h>
#include <WiFi.h>
#include <atomic>
#include <mbedtls/sha256.h>
#include "lp_protocol.h"
#include "lp_transfer.h"
#include "web_ui.h"

namespace {
WebServer web(80);
Preferences prefs;
NimBLEClient* ble = nullptr;
NimBLERemoteCharacteristic* writer = nullptr;
lp::Decoder decoder;
lp::Transfer transfer;
String password, apName, peer, profile, lastError, operation = "disconnected";
String gattDescription = "[]";
uint16_t softwareVersion = 0;
uint32_t hardwareVersion = 0, connectionEpoch = 0;
bool legacyProfile = false, experimental = false, haveStatus = false;
bool filesystemReady = false, staging = false, otaRunning = false;
bool scanRequested = false, queryRequested = false, connectRequested = false;
String connectAddress;
uint8_t connectAddressType = 0;
uint32_t wifiChangeAt = 0, rebootAt = 0, statusAt = 0;
lp::Status deviceStatus;
enum class Query { None, Version, Status };
Query pendingQuery = Query::None;
uint32_t queryAt = 0, lastPollAt = 0;
enum class Action { None, Preview, Start, Stop };
Action pendingAction = Action::None;
uint32_t actionAt = 0;
bool actionQueued = false, awaitingStopAck = false;
std::vector<uint8_t> queuedActionFrame;
std::atomic<bool> disconnected{false};
std::atomic<bool> intentionalDisconnect{false};
std::atomic<uint32_t> rxOverflow{0};
struct RxChunk { uint16_t size; uint8_t bytes[256]; };
struct Device { char address[18]; char name[64]; uint8_t type; int rssi; };
QueueHandle_t rxQueue, scanQueue;
std::vector<Device> devices;
struct Event { uint32_t ms; String direction, hex; };
std::array<Event, 24> events;
size_t eventNext = 0, eventCount = 0;

struct Job {
  bool valid = false, uploaded = false;
  uint16_t width = 0, height = 0, x = 0, y = 0, packets = 0;
  uint32_t id = 0, lines = 0, uploadedEpoch = 0;
} job;
File stagingFile, transferFile;
String uploadError, otaError;
size_t uploadBytes = 0;
bool uploadOwned = false, uploadEnded = false;
bool otaStarted = false, otaFinished = false;
size_t otaBytes = 0;
uint16_t transferRow = 0;
size_t transferLine = 0;
std::vector<lp::Line> rowLines;
std::array<uint8_t, lp::kAreaUnits> rowPixels;

bool connected() { return ble && ble->isConnected() && writer; }
bool supported() {
  // Firmware 2.9.x belongs to LP1 Plus. Never select it by a name substring.
  return connected() && legacyProfile &&
         ((softwareVersion >= 100 && softwareVersion < 150) ||
          (softwareVersion >= 200 && softwareVersion < 290));
}
String model() {
  if (softwareVersion >= 100 && softwareVersion < 150) return "LaserPecker LP1";
  if (softwareVersion >= 200 && softwareVersion < 290) return "LaserPecker LP1 Pro family";
  if (softwareVersion >= 290 && softwareVersion < 300) return "LaserPecker LP1 Plus (unsupported)";
  return softwareVersion ? "Unqualified model" : "Awaiting firmware reply";
}
bool recentStatus() { return haveStatus && uint32_t(millis() - statusAt) <= 5000; }
bool idle() { return recentStatus() && deviceStatus.mode == 6 && deviceStatus.error == 0; }
bool busy() {
  return transfer.active() || staging || otaRunning || connectRequested ||
         pendingAction != Action::None || wifiChangeAt != 0 || rebootAt != 0;
}

void record(const char* direction, const uint8_t* bytes, size_t length) {
  Event& event = events[eventNext];
  event.ms = millis();
  event.direction = direction;
  event.hex = "";
  event.hex.reserve(length * 2);
  static const char digits[] = "0123456789abcdef";
  for (size_t i = 0; i < length; ++i) {
    event.hex += digits[bytes[i] >> 4];
    event.hex += digits[bytes[i] & 15];
  }
  eventNext = (eventNext + 1) % events.size();
  if (eventCount < events.size()) ++eventCount;
}
bool sendFrame(const std::vector<uint8_t>& frame) {
  if (!connected() || frame.empty()) return false;
  if (frame.size() + 3 > ble->getMTU()) {
    lastError = "Negotiated Bluetooth MTU is too small for this command";
    return false;
  }
  record("tx", frame.data(), frame.size());
  // The original capture uses write-without-response. Application ACKs, not
  // ATT success, decide whether a transfer advances.
  const bool withResponse = !writer->canWriteNoResponse();
  return writer->writeValue(frame.data(), frame.size(), withResponse);
}
void query(Query kind) {
  if (!connected() || pendingQuery != Query::None || transfer.active() || awaitingStopAck) return;
  pendingQuery = kind;
  queryAt = lastPollAt = millis();
  if (!sendFrame(kind == Query::Version ? lp::versionQuery() : lp::statusQuery())) {
    pendingQuery = Query::None;
    lastError = "Could not send the device query";
  }
}
void notify(NimBLERemoteCharacteristic*, uint8_t* data, size_t length, bool) {
  RxChunk chunk{};
  if (length > sizeof(chunk.bytes)) { ++rxOverflow; return; }
  chunk.size = length;
  memcpy(chunk.bytes, data, length);
  if (xQueueSend(rxQueue, &chunk, 0) != pdTRUE) ++rxOverflow;
}
class ClientCallbacks : public NimBLEClientCallbacks {
  void onDisconnect(NimBLEClient*, int) override {
    if (!intentionalDisconnect.exchange(false)) disconnected = true;
  }
} clientCallbacks;
void disconnectDevice() {
  if (!ble || !ble->isConnected()) return;
  intentionalDisconnect = true;
  if (!ble->disconnect()) intentionalDisconnect = false;
}
class ScanCallbacks : public NimBLEScanCallbacks {
  void onResult(const NimBLEAdvertisedDevice* found) override {
    String name(found->getName().c_str()), lower = name;
    lower.toLowerCase();
    if (lower.indexOf("laser") < 0 && lower.indexOf("pecker") < 0 &&
        lower.indexOf("lp1") < 0 &&
        !found->isAdvertisingService(NimBLEUUID(lp::kService))) return;
    Device device{};
    strlcpy(device.address, found->getAddress().toString().c_str(), sizeof(device.address));
    strlcpy(device.name, name.c_str(), sizeof(device.name));
    device.type = found->getAddress().getType();
    device.rssi = found->getRSSI();
    xQueueSend(scanQueue, &device, 0);
  }
} scanCallbacks;

void clearConnection() {
  transfer.abort("Bluetooth disconnected; transfer not confirmed");
  transferFile.close();
  writer = nullptr;
  haveStatus = false;
  softwareVersion = 0;
  hardwareVersion = 0;
  legacyProfile = false;
  experimental = false;
  job.uploaded = false;
  pendingQuery = Query::None;
  pendingAction = Action::None;
  actionQueued = awaitingStopAck = false;
  queuedActionFrame.clear();
  decoder.clear();
  xQueueReset(rxQueue);
  operation = "disconnected";
}
void connectDevice() {
  connectRequested = false;
  NimBLEDevice::getScan()->stop();
  disconnectDevice();
  clearConnection();
  disconnected = false;
  peer = connectAddress;
  profile = "";
  lastError = "";
  operation = "connecting";
  ++connectionEpoch;
  if (!ble->connect(NimBLEAddress(connectAddress.c_str(), connectAddressType))) {
    operation = "disconnected";
    lastError = "Connection failed; close the LaserPecker phone app and try again";
    return;
  }
  // Capture the actual GATT layout for commissioning instead of guessing the
  // LP1 Pro's service from the advertised name.
  JsonDocument gatt;
  JsonArray services = gatt.to<JsonArray>();
  size_t serviceCount = 0;
  for (auto* service : ble->getServices(true)) {
    if (++serviceCount > 24) break;
    JsonObject object = services.add<JsonObject>();
    object["uuid"] = service->getUUID().toString();
    JsonArray chars = object["characteristics"].to<JsonArray>();
    size_t charCount = 0;
    for (auto* characteristic : service->getCharacteristics(true)) {
      if (++charCount > 32) break;
      JsonObject c = chars.add<JsonObject>();
      c["uuid"] = characteristic->getUUID().toString();
      c["write"] = characteristic->canWrite();
      c["write_without_response"] = characteristic->canWriteNoResponse();
      c["notify"] = characteristic->canNotify();
    }
  }
  gattDescription = "";
  serializeJson(gatt, gattDescription);
  struct Profile { const char* service; const char* tx; const char* rx; const char* name; bool legacy; };
  static const Profile profiles[] = {
    {"1000", "1001", "1002", "LP1 legacy (1000/1001/1002)", true},
    {"49535343-fe7d-4ae5-8fa9-9fafd205e455", "49535343-8841-43f4-a8d4-ecbe34729bb3", "49535343-1e4d-4bd9-ba61-23c647249616", "ISSC (diagnostics only)", false},
    {"fff0", "fff2", "fff1", "FFF0 (diagnostics only)", false},
    {"abf0", "abf3", "abf4", "ABF0 (diagnostics only)", false}
  };
  for (const auto& candidate : profiles) {
    auto* service = ble->getService(candidate.service);
    if (!service) continue;
    auto* tx = service->getCharacteristic(candidate.tx);
    auto* rx = service->getCharacteristic(candidate.rx);
    if (!tx || !rx || !(tx->canWrite() || tx->canWriteNoResponse()) || !rx->canNotify()) continue;
    if (!rx->subscribe(true, notify)) continue;
    writer = tx;
    profile = candidate.name;
    legacyProfile = candidate.legacy;
    break;
  }
  if (!writer) {
    lastError = "No supported Bluetooth UART profile; download /api/gatt for commissioning";
    disconnectDevice();
    operation = "unsupported profile";
    return;
  }
  operation = "connected; querying firmware";
  query(Query::Version);
}

void processFrame(const lp::Frame& frame) {
  const uint32_t now = millis();
  transfer.receive(frame, now);
  if (awaitingStopAck && frame.function == 0xff &&
      frame.payload == std::vector<uint8_t>({uint8_t(legacyProfile ? 0x16 : 0), 0, 0, 0, 0})) {
    awaitingStopAck = false;
    actionAt = now;
    queryRequested = true;
  }
  if (pendingQuery == Query::Version && lp::parseVersion(frame, softwareVersion, hardwareVersion)) {
    pendingQuery = Query::None;
    operation = "connected";
    queryRequested = true;
  } else if (pendingQuery == Query::Status && lp::parseStatus(frame, deviceStatus)) {
    pendingQuery = Query::None;
    statusAt = now;
    haveStatus = true;
    if (!actionQueued && pendingAction == Action::Start && deviceStatus.mode == 1 && deviceStatus.fileId == job.id) {
      pendingAction = Action::None;
      operation = "engraving";
    } else if (!actionQueued && pendingAction == Action::Preview && deviceStatus.mode == 2) {
      pendingAction = Action::None;
      operation = "previewing";
    } else if (!awaitingStopAck && pendingAction == Action::Stop && deviceStatus.mode == 6) {
      pendingAction = Action::None;
      actionQueued = awaitingStopAck = false;
      queuedActionFrame.clear();
      operation = "stopped (device status)";
    } else if (pendingAction == Action::None && !transfer.active()) {
      if (deviceStatus.mode == 1) operation = "engraving";
      else if (deviceStatus.mode == 2) operation = "previewing";
      else if (deviceStatus.mode == 6) operation = "idle (device status)";
      else operation = "device state " + String(deviceStatus.mode);
    }
    if (deviceStatus.error) {
      lastError = "LaserPecker reports device error " + String(deviceStatus.error);
      pendingAction = Action::None;
      actionQueued = awaitingStopAck = false;
      queuedActionFrame.clear();
      operation = "device error";
    }
  }
}

bool authenticated(bool mutation = false) {
  if (!web.authenticate("admin", password.c_str())) {
    web.requestAuthentication();
    return false;
  }
  if (mutation && web.header("X-LP-Request") != "1") {
    web.send(403, "application/json", "{\"error\":\"X-LP-Request: 1 header required\"}");
    return false;
  }
  web.sendHeader("Cache-Control", "no-store");
  return true;
}
void jsonReply(const JsonDocument& document, int code = 200) {
  String body;
  serializeJson(document, body);
  web.send(code, "application/json", body);
}
void errorReply(int code, const String& message) {
  JsonDocument document;
  document["error"] = message;
  jsonReply(document, code);
}
void accepted(const char* message = "accepted") {
  JsonDocument document;
  document["ok"] = true;
  document["message"] = message;
  jsonReply(document, 202);
}
bool integer(const char* name, uint32_t minimum, uint32_t maximum, uint32_t& output) {
  if (!web.hasArg(name)) return false;
  const String value = web.arg(name);
  if (!value.length() || value.length() > 10) return false;
  uint64_t number = 0;
  for (size_t i = 0; i < value.length(); ++i) {
    if (value[i] < '0' || value[i] > '9') return false;
    number = number * 10 + uint8_t(value[i] - '0');
    if (number > maximum) return false;
  }
  if (number < minimum) return false;
  output = number;
  return true;
}
bool commandReady(bool experiment, bool allowPreview = false) {
  if (!supported()) { errorReply(409, "An LP1-family firmware reply on the legacy Bluetooth service is required"); return false; }
  if (busy()) { errorReply(409, "Another operation is in progress"); return false; }
  if (experiment && !experimental) { errorReply(409, "Enable experimental job commands for this connection first"); return false; }
  if (!idle() && !(allowPreview && recentStatus() && deviceStatus.mode == 2 && !deviceStatus.error)) {
    errorReply(409, "A fresh idle device status is required; use Stop or Query first"); return false;
  }
  return true;
}

void sendStatus() {
  if (!authenticated()) return;
  JsonDocument document;
  document["connected"] = connected();
  document["peer"] = peer;
  document["profile"] = profile;
  document["firmware"] = softwareVersion;
  document["hardware"] = hardwareVersion;
  document["model"] = model();
  document["legacy_supported"] = supported();
  document["experimental"] = experimental;
  document["busy"] = busy();
  document["action_pending"] = pendingAction != Action::None;
  document["transferring"] = transfer.active();
  document["mode"] = haveStatus ? int(deviceStatus.mode) : -1;
  document["work_state"] = haveStatus ? int(deviceStatus.workState) : -1;
  document["progress"] = haveStatus ? int(deviceStatus.progress) : 0;
  document["error"] = haveStatus ? int(deviceStatus.error) : 0;
  document["status_age_ms"] = haveStatus ? int64_t(uint32_t(millis() - statusAt)) : -1;
  document["operation"] = operation;
  document["operation_progress"] = transfer.packets() ? (100u * transfer.acknowledged() / transfer.packets()) : 0;
  document["last_error"] = lastError;
  document["mtu"] = connected() ? ble->getMTU() : 0;
  document["hardware_verified"] = false;
  document["build"] = LP_BUILD_VERSION;
  document["bad_frames"] = decoder.badFrames();
  document["free_heap"] = ESP.getFreeHeap();
  JsonObject j = document["job"].to<JsonObject>();
  j["valid"] = job.valid;
  j["uploaded"] = job.uploaded && job.uploadedEpoch == connectionEpoch;
  j["width_px"] = job.width;
  j["height_px"] = job.height;
  j["x_tenths"] = job.x;
  j["y_tenths"] = job.y;
  j["id"] = job.id;
  j["lines"] = job.lines;
  j["packets"] = job.packets;
  JsonObject wifi = document["wifi"].to<JsonObject>();
  wifi["ssid"] = WiFi.SSID();
  wifi["ip"] = WiFi.isConnected() ? WiFi.localIP().toString() : WiFi.softAPIP().toString();
  wifi["ap"] = apName;
  JsonArray history = document["events"].to<JsonArray>();
  for (size_t i = 0; i < eventCount; ++i) {
    const auto& e = events[(eventNext + events.size() - eventCount + i) % events.size()];
    auto event = history.add<JsonObject>();
    event["ms"] = e.ms;
    event["direction"] = e.direction;
    event["hex"] = e.hex;
  }
  jsonReply(document);
}

void finishStaging() {
  if (!authenticated(true)) return;
  if (!uploadOwned) {
    errorReply(400, uploadError.length() ? uploadError : "Exactly one raster file is required");
    uploadError = "";
    return;
  }
  uploadOwned = false;
  stagingFile.close();
  if (!uploadError.length() && (!staging || !uploadEnded || uploadBytes != uint32_t(job.width) * job.height))
    uploadError = "Raster byte count does not match its dimensions";
  staging = false;
  if (uploadError.length()) { LittleFS.remove("/stage.raw"); errorReply(400, uploadError); return; }
  File input = LittleFS.open("/stage.raw", "r");
  if (!input) { errorReply(500, "Cannot reopen staged raster"); return; }
  mbedtls_sha256_context sha;
  mbedtls_sha256_init(&sha);
  mbedtls_sha256_starts_ret(&sha, 0);
  const uint8_t metadata[] = {0x40, uint8_t(job.width >> 8), uint8_t(job.width), uint8_t(job.height >> 8), uint8_t(job.height), uint8_t(job.x >> 8), uint8_t(job.x), uint8_t(job.y >> 8), uint8_t(job.y)};
  mbedtls_sha256_update_ret(&sha, metadata, sizeof(metadata));
  job.lines = 0;
  for (uint16_t y = 0; y < job.height; ++y) {
    if (input.read(rowPixels.data(), job.width) != job.width) { uploadError = "Staged raster is truncated"; break; }
    mbedtls_sha256_update_ret(&sha, rowPixels.data(), job.width);
    job.lines += lp::bitmapRow(rowPixels.data(), job.width, y).size();
    yield();
  }
  uint8_t digest[32];
  mbedtls_sha256_finish_ret(&sha, digest);
  mbedtls_sha256_free(&sha);
  input.close();
  const uint32_t packets = 1 + (job.lines * 6 + lp::kPacketPayload - 1) / lp::kPacketPayload;
  if (!job.lines) uploadError = "The image is empty; no black runs to engrave";
  else if (packets > lp::kMaxPackets) uploadError = "Run data exceeds the LP1 file capacity; reduce image size or use threshold conversion";
  if (uploadError.length()) { LittleFS.remove("/stage.raw"); errorReply(400, uploadError); return; }
  job.id = (uint32_t(digest[0]) << 24) | (uint32_t(digest[1]) << 16) | (uint32_t(digest[2]) << 8) | digest[3];
  if (!job.id) job.id = 1;
  job.packets = packets;
  job.valid = true;
  job.uploaded = false;
  operation = "image saved on ESP32";
  lastError = "";
  accepted("Image saved on ESP32; transfer and engraving are separate actions");
}
void uploadRaster() {
  auto& upload = web.upload();
  if (upload.status == UPLOAD_FILE_START) {
    if (uploadOwned) { uploadError = "Only one raster file is allowed per request"; return; }
    uploadError = "";
    uploadEnded = false;
    if (!web.authenticate("admin", password.c_str()) || web.header("X-LP-Request") != "1") { uploadError = "Unauthorized upload"; return; }
    if (busy() || (connected() && !idle())) { uploadError = "Device must be idle before replacing the staged image"; return; }
    uint32_t width, height, x, y;
    if (!integer("width", 1, 1000, width) || !integer("height", 1, 1000, height) ||
        !integer("x", 0, 999, x) || !integer("y", 0, 999, y) ||
        !lp::validBox(width, height, x, y)) { uploadError = "Invalid image dimensions or placement"; return; }
    if (!filesystemReady) { uploadError = "Job storage is unavailable"; return; }
    job = Job{};
    job.width = width; job.height = height; job.x = x; job.y = y;
    LittleFS.remove("/stage.raw");
    uploadOwned = true;
    stagingFile = LittleFS.open("/stage.raw", "w");
    if (!stagingFile) { uploadError = "Cannot create staged raster"; return; }
    staging = true;
    uploadBytes = 0;
  } else if (upload.status == UPLOAD_FILE_WRITE && uploadError.isEmpty()) {
    if (!staging || uploadBytes + upload.currentSize > uint32_t(job.width) * job.height) {
      uploadError = "Raster is larger than its dimensions";
      return;
    }
    for (size_t i = 0; i < upload.currentSize; ++i) {
      if (upload.buf[i] != 0 && upload.buf[i] != 255) { uploadError = "Raster must contain only black (0) and white (255) pixels"; return; }
    }
    if (stagingFile.write(upload.buf, upload.currentSize) != upload.currentSize) uploadError = "Not enough free storage for this image";
    uploadBytes += upload.currentSize;
  } else if (upload.status == UPLOAD_FILE_END) {
    stagingFile.close();
    if (uploadOwned) uploadEnded = true;
  } else if (upload.status == UPLOAD_FILE_ABORTED) {
    if (uploadOwned) {
      stagingFile.close();
      staging = false;
      job.valid = false;
      LittleFS.remove("/stage.raw");
    }
    uploadOwned = false;
    uploadError = "Image upload interrupted";
  }
}

std::vector<uint8_t> readPacket(uint16_t index) {
  if (index == 0) {
    const auto header = lp::makeLineHeader(job.width, job.height, job.id, job.lines);
    return lp::dataPacket(0, header.data(), header.size());
  }
  std::array<uint8_t, lp::kPacketPayload> payload{};
  size_t used = 0;
  while (used < payload.size()) {
    if (transferLine >= rowLines.size()) {
      if (transferRow >= job.height) break;
      if (transferFile.read(rowPixels.data(), job.width) != job.width) return {};
      rowLines = lp::bitmapRow(rowPixels.data(), job.width, transferRow++);
      transferLine = 0;
      if (rowLines.empty()) continue;
    }
    const auto record = lp::lineRecord(rowLines[transferLine++]);
    memcpy(payload.data() + used, record.data(), record.size());
    used += record.size();
  }
  return lp::dataPacket(index, payload.data(), used);
}

void setupRoutes() {
  const char* headers[] = {"X-LP-Request"};
  web.collectHeaders(headers, 1);
  web.on("/", HTTP_GET, [] {
    if (!authenticated()) return;
    web.sendHeader("X-Content-Type-Options", "nosniff");
    web.sendHeader("X-Frame-Options", "DENY");
    web.send_P(200, "text/html", WEB_UI);
  });
  web.on("/api/status", HTTP_GET, sendStatus);
  web.on("/api/gatt", HTTP_GET, [] { if (authenticated()) web.send(200, "application/json", gattDescription); });
  web.on("/api/scan", HTTP_POST, [] {
    if (!authenticated(true)) return;
    if (connected() || busy()) { errorReply(409, "Disconnect before scanning"); return; }
    devices.clear();
    xQueueReset(scanQueue);
    scanRequested = true;
    accepted("Bluetooth scan requested");
  });
  web.on("/api/devices", HTTP_GET, [] {
    if (!authenticated()) return;
    JsonDocument document;
    document["scanning"] = scanRequested || NimBLEDevice::getScan()->isScanning();
    JsonArray list = document["devices"].to<JsonArray>();
    for (const auto& d : devices) {
      auto item = list.add<JsonObject>();
      item["address"] = d.address; item["address_type"] = d.type;
      item["name"] = d.name; item["rssi"] = d.rssi;
    }
    jsonReply(document);
  });
  web.on("/api/connect", HTTP_POST, [] {
    if (!authenticated(true)) return;
    if (connected() || busy()) { errorReply(409, "Disconnect the current session first"); return; }
    uint32_t type;
    if (!integer("address_type", 0, 3, type)) { errorReply(400, "Invalid Bluetooth address type"); return; }
    for (const auto& d : devices) {
      if (web.arg("address") == d.address && type == d.type) {
        connectAddress = d.address;
        connectAddressType = d.type;
        connectRequested = true;
        accepted("Connection requested");
        return;
      }
    }
    errorReply(400, "Choose a device from the current scan");
  });
  web.on("/api/disconnect", HTTP_POST, [] {
    if (!authenticated(true)) return;
    if (busy() || (supported() && recentStatus() && deviceStatus.mode != 6)) { errorReply(409, "Use Stop and wait for idle before disconnecting"); return; }
    const bool unknown = connected() && !idle();
    disconnectDevice();
    clearConnection();
    if (unknown) lastError = "Disconnected with device state unknown; disconnect does not stop the laser";
    accepted(unknown ? "Disconnected; machine state is unconfirmed" : "Disconnected");
  });
  web.on("/api/query", HTTP_POST, [] {
    if (!authenticated(true)) return;
    if (!connected()) { errorReply(409, "Connect to the laser first"); return; }
    if (transfer.active() || otaRunning || awaitingStopAck) { errorReply(409, "Wait for the current operation"); return; }
    queryRequested = true;
    accepted("Query requested");
  });
  web.on("/api/experimental", HTTP_POST, [] {
    if (!authenticated(true)) return;
    if (!supported()) { errorReply(409, "A first-generation legacy service and firmware reply are required"); return; }
    if (busy()) { errorReply(409, "Wait for the current operation"); return; }
    uint32_t enabled;
    if (!integer("enabled", 0, 1, enabled)) { errorReply(400, "enabled must be 0 or 1"); return; }
    experimental = enabled;
    accepted();
  });
  web.on("/api/preview", HTTP_POST, [] {
    if (!authenticated(true) || !commandReady(false, true)) return;
    uint32_t width, height, x, y, power;
    if (!integer("width_tenths", 1, 1000, width) || !integer("height_tenths", 1, 1000, height) ||
        !integer("x_tenths", 0, 999, x) || !integer("y_tenths", 0, 999, y) ||
        !integer("power", 1, 5, power) || !lp::validBox(width, height, x, y)) {
      errorReply(400, "Preview must fit within 100 x 100 mm and use power 1-5"); return;
    }
    lp::Preview p; p.width = width; p.height = height; p.x = x; p.y = y; p.power = power;
    queuedActionFrame = lp::previewCommand(p);
    actionQueued = true;
    pendingAction = Action::Preview; actionAt = millis();
    operation = "preview queued"; lastError = "";
    accepted("Preview requested; check framing on the workpiece");
  });
  web.on("/api/stop", HTTP_POST, [] {
    if (!authenticated(true)) return;
    if (!connected()) { errorReply(409, "Bluetooth is disconnected; a wireless stop cannot reach the laser"); return; }
    const bool wasTransferring = transfer.active();
    transfer.abort("Transfer cancelled by Stop");
    transferFile.close();
    if (wasTransferring) job.uploaded = false;
    pendingAction = Action::None;
    awaitingStopAck = false;
    actionQueued = false;
    queuedActionFrame.clear();
    pendingQuery = Query::None;
    queryRequested = false;
    haveStatus = false;
    decoder.clear();
    // The legacy stop is only emitted to the legacy service. Modern profiles
    // get their documented all-zero stop payload.
    const auto frame = legacyProfile ? lp::stopCommand() : lp::encode(0xff, {0, 0, 0, 0, 0});
    if (!sendFrame(frame)) { errorReply(502, "Stop write failed; stopped state is unconfirmed"); return; }
    pendingAction = Action::Stop; actionAt = millis();
    awaitingStopAck = true;
    operation = "stop sent; awaiting acknowledgement and device status";
    accepted("Stop sent; waiting for the device to report idle");
  });
  web.on("/api/job", HTTP_POST, finishStaging, uploadRaster);
  web.on("/api/transfer", HTTP_POST, [] {
    if (!authenticated(true) || !commandReady(true)) return;
    if (!job.valid) { errorReply(409, "Save an image on the ESP32 first"); return; }
    if (ble->getMTU() < lp::kUploadMtu) { errorReply(409, "LP1 upload needs ATT MTU >=228; reconnect to negotiate it"); return; }
    transferFile = LittleFS.open("/stage.raw", "r");
    if (!transferFile || transferFile.size() != uint32_t(job.width) * job.height) { errorReply(500, "Staged file is missing or truncated"); return; }
    transferRow = 0; transferLine = 0; rowLines.clear();
    job.uploaded = false;
    pendingQuery = Query::None;
    queryRequested = false;
    decoder.clear();
    operation = "transferring to laser";
    lastError = "";
    if (!transfer.begin(job.packets, millis(), sendFrame, readPacket)) {
      transferFile.close(); lastError = transfer.error(); errorReply(502, lastError); return;
    }
    accepted("Transfer started; engraving requires a separate Start");
  });
  web.on("/api/start", HTTP_POST, [] {
    if (!authenticated(true) || !commandReady(true)) return;
    if (!job.valid || !job.uploaded || job.uploadedEpoch != connectionEpoch) { errorReply(409, "Transfer this image in the current Bluetooth session first"); return; }
    uint32_t power, depth, passes;
    if (!integer("power", 1, 100, power) || !integer("depth", 1, 100, depth) || !integer("passes", 1, 255, passes)) {
      errorReply(400, "Power/depth must be 1-100; passes must be 1-255"); return;
    }
    lp::Print print; print.fileId = job.id; print.x = job.x; print.y = job.y;
    print.power = power; print.wireSpeed = 101 - depth; print.passes = passes;
    queuedActionFrame = lp::printCommand(print);
    actionQueued = true;
    pendingAction = Action::Start; actionAt = millis();
    operation = "start queued"; lastError = "";
    accepted("Start requested once; device status must confirm engraving");
  });
  web.on("/api/wifi", HTTP_POST, [] {
    if (!authenticated(true)) return;
    if (busy() || (connected() && !idle())) { errorReply(409, "Device must be idle before changing Wi-Fi"); return; }
    const String ssid = web.arg("ssid"), secret = web.arg("password");
    if (!ssid.length() || ssid.length() > 32 || secret.length() > 63) { errorReply(400, "Invalid Wi-Fi SSID or password length"); return; }
    prefs.putString("ssid", ssid); prefs.putString("wifi_pass", secret);
    wifiChangeAt = millis() + 1000;
    accepted("Wi-Fi settings saved; the setup access point stays available");
  });
  web.on("/api/update", HTTP_POST, [] {
    if (!authenticated(true)) return;
    const bool received = otaStarted && otaFinished && otaBytes > 0 && !otaError.length() && !Update.hasError();
    otaRunning = false;
    otaStarted = otaFinished = false;
    if (!received || connected() || transfer.active() || pendingAction != Action::None) {
      Update.abort();
      errorReply(400, otaError.length() ? otaError : "A complete valid firmware file and a disconnected laser are required");
      return;
    }
    // Only commit the boot partition after the whole HTTP request has been
    // validated. A second file or a truncated upload must not install it.
    if (!Update.end(true)) { Update.abort(); errorReply(400, "Firmware verification failed"); return; }
    accepted("Firmware verified and installed; rebooting");
    rebootAt = millis() + 1000;
  }, [] {
    auto& upload = web.upload();
    if (upload.status == UPLOAD_FILE_START) {
      if (otaStarted) { otaError = "Only one firmware file is allowed per request"; Update.abort(); return; }
      otaError = "";
      otaFinished = false;
      otaBytes = 0;
      if (!web.authenticate("admin", password.c_str()) || web.header("X-LP-Request") != "1") { otaError = "Unauthorized firmware upload"; return; }
      if (busy() || connected()) { otaError = "Disconnect the laser before updating firmware"; return; }
      otaRunning = true;
      otaStarted = true;
      if (!Update.begin(UPDATE_SIZE_UNKNOWN)) { otaError = Update.errorString(); Update.abort(); }
    } else if (upload.status == UPLOAD_FILE_WRITE && otaError.isEmpty()) {
      if (!otaRunning || Update.write(upload.buf, upload.currentSize) != upload.currentSize) { otaError = "Firmware write failed"; Update.abort(); }
      else otaBytes += upload.currentSize;
    } else if (upload.status == UPLOAD_FILE_END && otaError.isEmpty()) {
      if (!otaRunning || !otaBytes) { otaError = "Firmware upload is empty"; Update.abort(); }
      else otaFinished = true;
    } else if (upload.status == UPLOAD_FILE_ABORTED) {
      Update.abort(); otaRunning = false; otaStarted = otaFinished = false; otaError = "Firmware upload interrupted";
    }
  });
  web.onNotFound([] { errorReply(404, "Unknown endpoint"); });
  web.begin();
}

void printSetup() {
  Serial.printf("\nLaserPecker bridge %s\nWi-Fi: %s\nPassword: %s\nBrowser: http://192.168.4.1\nLogin: admin / same password\nType info and Enter to print these settings again.\n", LP_BUILD_VERSION, apName.c_str(), password.c_str());
}

void handleSerial() {
  static char line[17];
  static size_t length = 0;
  // Bound each loop slice; serial noise cannot starve BLE or HTTP processing.
  for (unsigned count = 0; count < 32 && Serial.available(); ++count) {
    const char ch = Serial.read();
    if (ch == '\n' || ch == '\r') {
      line[length] = 0;
      if (!strcmp(line, "info") || !strcmp(line, "?")) printSetup();
      length = 0;
    } else if (length < sizeof(line) - 1) {
      line[length++] = ch;
    } else {
      length = 0;
    }
  }
}
}  // namespace

void setup() {
  Serial.begin(115200);
  prefs.begin("lp1-bridge", false);
  password = prefs.getString("admin_pass", "");
  if (password.length() < 12) {
    char generated[17];
    snprintf(generated, sizeof(generated), "%08lx%08lx", (unsigned long)esp_random(), (unsigned long)esp_random());
    password = generated;
    prefs.putString("admin_pass", password);
  }
  char suffix[7];
  snprintf(suffix, sizeof(suffix), "%06lx", (unsigned long)(ESP.getEfuseMac() & 0xffffff));
  apName = "LP1-Bridge-" + String(suffix);
  WiFi.mode(WIFI_AP_STA);
  WiFi.setSleep(false);
  WiFi.softAP(apName.c_str(), password.c_str());
  const String ssid = prefs.getString("ssid", "");
  if (ssid.length()) WiFi.begin(ssid.c_str(), prefs.getString("wifi_pass", "").c_str());
  printSetup();
  // This partition contains only disposable staged jobs. Never persist a job
  // as armed or uploaded across boot, reset or firmware update.
  filesystemReady = LittleFS.begin(true);
  if (filesystemReady) LittleFS.remove("/stage.raw");
  else lastError = "Could not mount job storage";
  rxQueue = xQueueCreate(16, sizeof(RxChunk));
  scanQueue = xQueueCreate(32, sizeof(Device));
  if (!rxQueue || !scanQueue) { Serial.println("Queue allocation failed"); ESP.restart(); }
  NimBLEDevice::init("LP1-Bridge");
  NimBLEDevice::setMTU(247);
  auto* scan = NimBLEDevice::getScan();
  scan->setScanCallbacks(&scanCallbacks, false);
  scan->setActiveScan(true);
  scan->setMaxResults(0);
  ble = NimBLEDevice::createClient();
  ble->setClientCallbacks(&clientCallbacks, false);
  ble->setConnectTimeout(5000);
  ble->setConnectionParams(24, 40, 0, 400);
  setupRoutes();
}

void loop() {
  handleSerial();
  web.handleClient();
  uint32_t now = millis();
  if (disconnected.exchange(false)) {
    const bool potentiallyActive = transfer.active() || pendingAction != Action::None ||
                                   !recentStatus() || deviceStatus.mode != 6;
    clearConnection();
    lastError = potentiallyActive ? "Bluetooth lost; the laser may still be operating. Check the machine directly." : "Bluetooth disconnected";
  }
  if (rxOverflow.exchange(0)) {
    transfer.abort("Bluetooth notification queue overflow; transfer not confirmed");
    decoder.clear();
    pendingQuery = Query::None;
    haveStatus = false;
    lastError = "Bluetooth notification overflow; device state needs a fresh query";
  }
  RxChunk chunk;
  while (xQueueReceive(rxQueue, &chunk, 0) == pdTRUE) {
    record("rx", chunk.bytes, chunk.size);
    decoder.feed(chunk.bytes, chunk.size);
    lp::Frame frame;
    while (decoder.next(frame)) processFrame(frame);
  }
  Device found;
  while (xQueueReceive(scanQueue, &found, 0) == pdTRUE) {
    bool updated = false;
    for (auto& d : devices) if (!strcmp(d.address, found.address) && d.type == found.type) { d = found; updated = true; break; }
    if (!updated && devices.size() < 32) devices.push_back(found);
  }
  if (scanRequested) {
    scanRequested = false;
    NimBLEDevice::getScan()->start(5000, false, true);
  }
  if (connectRequested) connectDevice();
  // Notifications and the blocking BLE connect can create newer timestamps.
  // Refresh before unsigned elapsed-time arithmetic, including after ACKs.
  now = millis();
  transfer.tick(now);
  if (transfer.state() == lp::Transfer::State::Complete && transferFile) {
    transferFile.close();
    job.uploaded = true; job.uploadedEpoch = connectionEpoch;
    operation = "transfer acknowledged; ready for explicit Start";
    queryRequested = true;
  } else if (transfer.state() == lp::Transfer::State::Failed && transferFile) {
    transferFile.close();
    job.uploaded = false;
    lastError = transfer.error();
    operation = "transfer not confirmed";
    // End the packet protocol after failure. Never restart or resume it.
    if (connected()) sendFrame(lp::stopCommand());
    queryRequested = true;
  }
  if (pendingQuery != Query::None && uint32_t(now - queryAt) >= 4000) {
    pendingQuery = Query::None;
    haveStatus = false;
    lastError = "Device query timed out; Bluetooth connection alone does not confirm protocol compatibility";
  }
  if (pendingAction != Action::None && uint32_t(now - actionAt) >= 6000) {
    pendingAction = Action::None;
    actionQueued = awaitingStopAck = false;
    queuedActionFrame.clear();
    operation = "command outcome unconfirmed";
    lastError = "The device did not report the requested state; no command was retried";
  }
  if (actionQueued && pendingQuery == Query::None) {
    const bool ready = supported() && (idle() || (pendingAction == Action::Preview && recentStatus() && deviceStatus.mode == 2 && !deviceStatus.error)) &&
                       (pendingAction != Action::Start || (experimental && job.uploaded && job.uploadedEpoch == connectionEpoch));
    actionQueued = false;
    if (!ready || !sendFrame(queuedActionFrame)) {
      pendingAction = Action::None;
      operation = "command not sent";
      lastError = "Device state changed or Bluetooth write failed; command was not retried";
    } else {
      actionAt = millis();
      haveStatus = false;
      operation = pendingAction == Action::Start ? "start sent; awaiting device status" : "preview sent; awaiting device status";
      queryRequested = true;
    }
    queuedActionFrame.clear();
  }
  if (connected() && !transfer.active() && !staging && !otaRunning && !awaitingStopAck && pendingQuery == Query::None &&
      (queryRequested || uint32_t(now - lastPollAt) >= 1000)) {
    queryRequested = false;
    query(softwareVersion ? Query::Status : Query::Version);
  }
  if (wifiChangeAt && int32_t(now - wifiChangeAt) >= 0) {
    wifiChangeAt = 0;
    WiFi.begin(prefs.getString("ssid", "").c_str(), prefs.getString("wifi_pass", "").c_str());
  }
  if (rebootAt && int32_t(now - rebootAt) >= 0) ESP.restart();
  delay(2);
}
