#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
compiler=(javac)
if ! command -v javac >/dev/null; then compiler=(java -m jdk.compiler/com.sun.tools.javac.Main); fi
"${compiler[@]}" -encoding UTF-8 -d "$work" src/org/biomerte/room/{RoomTransport,Receipt}.java test/TransportTest.java test/Probe.java
java -cp "$work" org.biomerte.room.TransportTest
python3 -B test/roundtrip.py "$work"
