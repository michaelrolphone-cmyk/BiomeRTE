"""Apply the deployed Spider BNO085 SPI/deadline fixes to the C3 library copy.

Reference: RiscRTE-System-Apps a7ce86d, firmware/esp32cam-rear-lidar/patch_bno_library.py.
The postimages below are the exact bytes produced by that reviewed patch.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile


# SparkFun_BNO08x_Arduino_Library v1.0.6: pristine Git blob, then patched SHA256.
FILES = {
    "SparkFun_BNO08x_Arduino_Library.cpp": (
        "3a5c6adc07551b755aea475e4fb02d41b8144376",
        "22ab76b50ec9486f3a5664d1bb3cf051be7f38006e51d7907bb7ec0f0039d284"),
    "sh2.c": ("d2f00f0b00d2d80efa78f10ac58e2500aa55fb4c",
              "80005fb4a925a1b8f6cea74a3fda85ab0a321078eaab748fddae638a938283b4"),
    "shtp.c": ("503b5eb5d3b001862987b90cbfad68648054543e",
               "04e117237b31e8c23d14497a7281c2cdf69275b8580cdbf31a038a9994b9fbf9"),
}


def apply(libdeps, patch):
    sources = list(Path(libdeps).glob("*/src/SparkFun_BNO08x_Arduino_Library.cpp"))
    if len(sources) != 1:
        raise ValueError("Expected one pinned SparkFun BNO08x 1.0.6 library")
    root = sources[0].parent
    with tempfile.TemporaryDirectory() as directory:
        staging = Path(directory)
        (staging / "src").mkdir()
        pending = []
        for name, (original, patched) in FILES.items():
            data = (root / name).read_bytes()
            if hashlib.sha256(data).hexdigest() == patched:
                continue
            blob = b"blob " + str(len(data)).encode() + b"\0" + data
            if hashlib.sha1(blob).hexdigest() != original:
                raise ValueError("Unreviewed BNO dependency bytes: " + name)
            (staging / "src" / name).write_bytes(data)
            pending.append(name)
        if not pending:
            return
        includes = ["--include=src/" + name for name in pending]
        subprocess.run(["git", "apply", "--no-index", *includes, str(patch.resolve())],
                       cwd=staging, check=True)
        for name in pending:
            if hashlib.sha256((staging / "src" / name).read_bytes()).hexdigest() != FILES[name][1]:
                raise ValueError("BNO dependency patch postimage mismatch: " + name)
        for name in pending:
            with tempfile.NamedTemporaryFile(dir=root, delete=False) as tmp:
                tmp.write((staging / "src" / name).read_bytes())
            os.replace(tmp.name, root / name)


if "Import" in globals():
    Import("env")
    apply(Path(env.subst("$PROJECT_LIBDEPS_DIR")) / env.subst("$PIOENV"),
          Path(env.subst("$PROJECT_DIR")) / "patches/sparkfun-bno08x-1.0.6-spi.patch")
elif __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("libdeps", type=Path)
    apply(parser.parse_args().libdeps, Path(__file__).parent / "patches/sparkfun-bno08x-1.0.6-spi.patch")
