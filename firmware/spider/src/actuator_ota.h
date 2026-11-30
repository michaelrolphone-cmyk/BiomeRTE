#pragma once

#if __has_include("actuator_ota_config.h")
#include "actuator_ota_config.h"
#include <ArduinoOTA.h>
#include <BearSSLHelpers.h>
#include <Updater.h>
#define SPIDER_SIGNED_OTA 1

inline void configureOta(void (*prepare)(), void (*recover)()) {
    static BearSSL::PublicKey publicKey(otaPublicKey);
    static BearSSL::HashSHA256 hash;
    static BearSSL::SigningVerifier verifier(&publicKey);
    Update.installSignature(&hash, &verifier);
    ArduinoOTA.setHostname(otaHostname);
    ArduinoOTA.setPasswordHash(otaPasswordHash);
    ArduinoOTA.onStart(prepare);
    ArduinoOTA.onError([recover](ota_error_t error) {
        if (error == OTA_CONNECT_ERROR || error == OTA_RECEIVE_ERROR) {
            if (Update.isRunning()) Update.end();
        }
        recover();
    });
}
#elif __has_include("actuator_config.h")
#error Prepare the enrolled wireless build with tools/actuator_ota.py configure before compiling.
#endif
