#include "c3_bno.h"

#include <Arduino.h>
#include <esp_http_server.h>
#include <esp_timer.h>
#include <cstring>

// Keep maintenance I/O outside the sensor sampling and publication tasks.
namespace spider {
namespace {
httpd_handle_t server = nullptr;
const char* token = nullptr;
const char* boot = nullptr;
int64_t nextStartUs = 0;

bool authorized(httpd_req_t* req) {
    constexpr char prefix[] = "Sensor ";
    char header[sizeof(prefix) + 192];
    const size_t tokenSize = strlen(token);
    if (httpd_req_get_hdr_value_len(req, "Authorization") != sizeof(prefix) - 1 + tokenSize ||
        httpd_req_get_hdr_value_str(req, "Authorization", header, sizeof(header)) != ESP_OK ||
        strncmp(header, prefix, sizeof(prefix) - 1) != 0) return false;
    unsigned diff = 0;
    for (size_t i = 0; i < tokenSize; ++i) {
        diff |= header[i + sizeof(prefix) - 1] ^ token[i];
    }
    return diff == 0;
}

esp_err_t handleBno(httpd_req_t* req) {
    httpd_resp_set_type(req, "application/json");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    if (!authorized(req)) {
        httpd_resp_set_status(req, "401 Unauthorized");
        return httpd_resp_sendstr(req, "{\"error\":\"unauthorized\"}");
    }

    JsonDocument reply;
    if (req->method == HTTP_GET) {
        writeC3BnoSnapshot(reply.to<JsonObject>(), esp_timer_get_time());
        reply["boot_id"] = boot;
    } else {
        char body[512];
        if (!req->content_len || req->content_len > sizeof(body)) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"error\":\"invalid_command_size\"}");
        }
        size_t count = 0;
        while (count < req->content_len) {
            int received = httpd_req_recv(req, body + count, req->content_len - count);
            if (received <= 0) return ESP_FAIL;
            count += received;
        }
        JsonDocument input;
        if (deserializeJson(input, body, count, DeserializationOption::NestingLimit(2)) ||
            !input.is<JsonObject>()) {
            httpd_resp_set_status(req, "400 Bad Request");
            return httpd_resp_sendstr(req, "{\"error\":\"invalid_command\"}");
        }
        handleC3BnoCommand(input.as<JsonObjectConst>(), reply.to<JsonObject>());
        httpd_resp_set_status(req, reply["accepted"].as<bool>() ? "202 Accepted" : "409 Conflict");
    }
    if (reply.overflowed()) return ESP_FAIL;
    const size_t size = measureJson(reply);
    String encoded;
    if (!encoded.reserve(size) || serializeJson(reply, encoded) != size) return ESP_FAIL;
    return httpd_resp_send(req, encoded.c_str(), encoded.length());
}
}  // namespace

void startC3BnoHttp(const char* sensorToken, const char* bootId) {
    if (server || esp_timer_get_time() < nextStartUs) return;
    nextStartUs = esp_timer_get_time() + 5000000;
    const size_t length = sensorToken ? strlen(sensorToken) : 0;
    if (length < 32 || length > 192) return;
    // Both strings belong to the boot-lifetime provisioning/identity state.
    token = sensorToken;
    boot = bootId;
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();
    config.max_open_sockets = 2;
    config.max_uri_handlers = 2;
    config.stack_size = 5120;
    config.lru_purge_enable = true;
    config.recv_wait_timeout = 2;
    config.send_wait_timeout = 2;
    httpd_handle_t candidate = nullptr;
    if (httpd_start(&candidate, &config) != ESP_OK) return;
    httpd_uri_t endpoint{};
    endpoint.uri = "/api/bno";
    endpoint.handler = handleBno;
    endpoint.method = HTTP_GET;
    const esp_err_t get = httpd_register_uri_handler(candidate, &endpoint);
    endpoint.method = HTTP_POST;
    if (get != ESP_OK || httpd_register_uri_handler(candidate, &endpoint) != ESP_OK) {
        httpd_stop(candidate);
        return;
    }
    server = candidate;
}
}  // namespace spider
