"""Measure a child command on macOS. GPU and memory pressure include other users."""
import json
import math
import os
import re
import resource
import subprocess
import sys
import time


def sample():
    raw = subprocess.check_output(['ioreg', '-r', '-c', 'AGXAccelerator', '-l'], text=True)
    gpu = {k: int(v) for k, v in re.findall(r'"((?:Device|Renderer|Tiler) Utilization %)"=(\d+)', raw)}
    raw = subprocess.check_output(['vm_stat'], text=True)
    page = int(re.search(r'page size of (\d+)', raw)[1])
    for key in ['Pages free', 'Pages occupied by compressor', 'Pages wired down']:
        gpu[key + ' MiB'] = int(re.search(key + r':\s+(\d+)', raw)[1]) * page / 2**20
    return gpu


def ranks(xs):
    xs = sorted(xs)
    return [xs[math.ceil(q * len(xs)) - 1] for q in (.5, .95, .99, 1)]


if __name__ == '__main__':
    if sys.platform != 'darwin' or len(sys.argv) < 2:
        sys.exit('Run on macOS with a command, e.g. python3 benchmarks/textile_mac.py node benchmarks/textile_strokes.mjs')
    start = time.monotonic()
    idle = sample()
    load = os.getloadavg()
    proc = subprocess.Popen(sys.argv[1:])
    samples = []
    try:
        while proc.poll() is None:
            samples.append(sample())
            try:
                proc.wait(timeout=.4)
            except subprocess.TimeoutExpired:
                pass
    finally:
        proc.wait()
    # Child resource use includes the brief ioreg/vm_stat subprocesses.
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    print(json.dumps(dict(wallS=time.monotonic()-start, cpuS=usage.ru_utime+usage.ru_stime,
                          maxChildRssMiB=usage.ru_maxrss/2**20, load=load, before=idle,
                          samples=len(samples), order='median p95 p99 max',
                          system={k: ranks([row[k] for row in samples]) for k in idle
                                  if samples and all(k in row for row in samples)})), file=sys.stderr)
    sys.exit(proc.returncode)
