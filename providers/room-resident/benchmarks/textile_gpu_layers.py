"""Run the same host comparison on layered moving contact."""
from textile_gpu_session import ROOT, NODE, run, sha, require
from pathlib import Path
import json
import subprocess
import sys

device, executable = sys.argv[1:3]
require(device in ("metal", "cuda", "portable"), "Explicit device required")
binary = Path(executable).resolve()
fixture = "benchmarks/textile_gpu_layers.mjs"
raw = json.loads(subprocess.check_output([NODE, fixture], cwd=ROOT))
rows = []
for arm in ("cpu", device, device, "cpu", "auto"):
    result = run(raw, device if arm == "auto" else arm, binary, "auto" if arm == "auto" else "benchmark")
    require(not rows or result["hashes"] == rows[0]["hashes"], "Changed physical outcome")
    rows.append(result)
files = ["web/textile_contact.js", "textile_gpu.mjs", "textile_session_worker.mjs",
         "benchmarks/textile_gpu_session.py", fixture, "benchmarks/textile_gpu_layers.py"]
print(json.dumps(dict(results=rows, binary=sha(binary.read_bytes()),
                      files={f: sha((ROOT/f).read_bytes()) for f in files},
                      vertices=raw["vertices"], faces=raw["faces"], frames=len(raw["inputs"]))))
