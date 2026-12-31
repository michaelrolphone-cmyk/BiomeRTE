"""Exercise the ESP8266 sender under socket pressure with the native C++ compiler."""
import pathlib
import subprocess
import tempfile
import unittest


class ActuatorTransmissionTest(unittest.TestCase):
    def test_whole_frame_or_drop_with_stalled_peer(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        fixture = root / 'firmware/spider/tests/native/actuator_tx.cpp'
        with tempfile.TemporaryDirectory() as directory:
            build = pathlib.Path(directory)
            # The fixture supplies minimal core SDK types and an injectable
            # atomic send queue. Compile the real firmware header against them.
            for header in ['ArduinoJson.h', 'WebSocketsClient.h', 'lwip/tcp.h', 'include/ClientContext.h']:
                path = build / header
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            binary = build / 'actuator-tx'
            subprocess.run(['c++', '-std=c++11', '-Wall', '-Wextra', '-Werror', '-pedantic',
                            '-I', directory, str(fixture), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=5)
