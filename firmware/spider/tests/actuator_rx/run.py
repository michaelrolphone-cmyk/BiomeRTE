"""Exercise real arduinoWebSockets 2.7.1 frame dispatch over a split POSIX stream."""
import argparse
import pathlib
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("vendor_cpp", type=pathlib.Path, help="installed WebSockets/src/WebSockets.cpp")
source = parser.parse_args().vendor_cpp.read_text()
here = pathlib.Path(__file__).resolve().parent
names = ["void WebSockets::clientDisconnect(WSclient_t * client, uint16_t",
         "void WebSockets::handleWebsocket(", "bool WebSockets::handleWebsocketWaitFor(",
         "void WebSockets::handleWebsocketCb(", "void WebSockets::handleWebsocketPayloadCb(",
         "bool WebSockets::readCb("]
with tempfile.TemporaryDirectory() as temp:
    path = pathlib.Path(temp)
    functions = []
    for name in names:
        start = source.index(name)
        functions.append(source[start:source.index("\n}", start) + 2])
    (path / "vendor_methods.inc").write_text("\n".join(functions))
    exe = path / "partial"
    subprocess.run(["c++", "-std=c++17", "-pthread", "-Wall", "-Werror",
                    "-I", str(path), "-I", str(here), "-I", str(here.parents[1] / "src"),
                    str(here / "partial_frame.cpp"), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
