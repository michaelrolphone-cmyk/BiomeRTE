"""Optional code-only stage for a pinned variational helper. Never executes it."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

ROOT = Path("/workspace/biome-rental-cpu-runtime")


def install(stream, bundle, digest):
    if not all(re.fullmatch(r"[a-f0-9]{64}", x) for x in (bundle, digest)):
        raise ValueError("Invalid release digest")
    manifest = (ROOT / "textile" / bundle / "manifest.json").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != bundle:
        raise ValueError("Mismatched owner manifest")
    doc = json.loads(manifest)
    cuda = doc["cuda"]
    q = cuda["qualification"]
    if (cuda["protocol"] != "variational-v2" or q["protocol"] != cuda["protocol"]
            or cuda["sha256"] != digest or q["sha256"] != digest
            or cuda["kernel"] != doc["kernel"] or q["kernel"] != doc["kernel"]):
        raise ValueError("Unqualified solver binding")
    folder = ROOT / "gpu"
    folder.mkdir(mode=0o700, exist_ok=True)
    mode = folder.lstat().st_mode
    if not stat.S_ISDIR(mode) or mode & 0o022:
        raise ValueError("Unsafe device installation folder")
    target = folder / digest
    with tempfile.NamedTemporaryFile(dir=folder) as tmp:
        h = hashlib.sha256()
        for block in iter(lambda: stream.read(1 << 20), b""):
            tmp.write(block)
            h.update(block)
        if h.hexdigest() != digest:
            raise ValueError("Device artifact changed")
        tmp.flush()
        os.fchmod(tmp.fileno(), 0o500)
        os.fsync(tmp.fileno())
        # Commit with no replacement, including concurrent installation.
        try:
            os.link(tmp.name, target)
        except FileExistsError:
            mode = target.lstat().st_mode
            if not stat.S_ISREG(mode) or mode & 0o022 or not mode & 0o111:
                raise ValueError("Unsafe cached artifact")
            with target.open("rb") as cached:
                h = hashlib.sha256()
                for block in iter(lambda: cached.read(1 << 20), b""):
                    h.update(block)
                if h.hexdigest() != digest:
                    raise ValueError("Existing device artifact differs")


if __name__ == "__main__":
    os.nice(19)
    install(sys.stdin.buffer, *sys.argv[1:])
    print(json.dumps(dict(installed=True, sha256=sys.argv[2])))
