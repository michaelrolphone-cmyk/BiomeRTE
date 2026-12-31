"""Bounded local requests to the paired device.outputs.stream owner."""
import json
import os
from pathlib import Path
import socket
import stat
import time


CONTRACT = "device.outputs.stream:1"
SOCKET = "leased-drive.sock"


def call_owner(directory, message, deadline=None):
    path = Path(directory) / SOCKET
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("unsafe_drive_socket")
    timeout = min(.20,deadline-time.monotonic()) if deadline is not None else .20
    if timeout <= 0:
        raise ValueError("expired_drive_request")
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(str(path))
        client.sendall(json.dumps(message, allow_nan=False).encode()+b"\n")
        with client.makefile("rb") as stream:
            line = stream.readline(2049)
    if not line.endswith(b"\n") or len(line) > 2048:
        raise ValueError("invalid_drive_owner_reply")
    response = json.loads(line)
    if "error" in response:
        raise ValueError(response["error"])
    return response["result"]
