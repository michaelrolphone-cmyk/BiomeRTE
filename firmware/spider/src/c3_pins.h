#pragma once

// ESP32-C3 SuperMini. Keep strapping, native USB and serial programming pins free.
namespace spider {
namespace c3pins {
constexpr int tofSda = 0, tofScl = 1;
constexpr int imuSck = 4, imuMiso = 5, imuMosi = 6;
constexpr int imuCs = 7, imuInt = 3, imuReset = 10;
}
}
