"""Run the real common native Worker with explicit partial Metal kernels.

This benchmark never installs or selects a production backend.
"""
import argparse
import hashlib
import json
import os
import pathlib
import platform
import re
import subprocess
import tempfile
import metal_shell_source

ROOT=pathlib.Path(__file__).resolve().parents[1]

def run(fixture,case=None,timeout=300):
    if platform.system()!='Darwin':raise RuntimeError('Requires actual Mac Metal hardware')
    src=metal_shell_source.source()
    with tempfile.TemporaryDirectory() as tmp:
        p=pathlib.Path(tmp);binary=p/'solver'
        (p/'metal_shell_source_blob.hpp').write_text('static constexpr const char* biomeMetalSource=R"METAL('+src+')METAL";\n')
        subprocess.run(['c++','-O2','-std=c++17','-ffp-contract=off','-fobjc-arc','-framework','Foundation','-framework','Metal',
                        '-I',str(p),'native/textile_gpu/solver_metal.mm','-o',str(binary)],cwd=ROOT,check=True)
        with subprocess.Popen([binary],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as worker:
            fd=(worker.stdout.fileno(),worker.stdin.fileno())
            env=dict(os.environ,TEXTILE_GPU_DEVICE='metal',TEXTILE_GPU_POLICY='benchmark',TEXTILE_GPU_PROTOCOL='variational-v2',
                     TEXTILE_GPU_READ_FD=str(fd[0]),TEXTILE_GPU_WRITE_FD=str(fd[1]))
            node=os.environ.get('NODE','node')
            args=[node,'benchmarks/device-'+fixture+'.mjs']
            if case is not None:args+=['--case',str(case)]
            try:
                result=subprocess.run(args,cwd=ROOT,env=env,pass_fds=fd,capture_output=True,text=True,timeout=timeout)
            except subprocess.TimeoutExpired:
                # Only this disposable benchmark subprocess owns the GPU
                # worker. Do not wait blindly for a long in-flight interval.
                worker.terminate();raise
            worker.stdin.close()
            status=worker.wait(timeout=5);detail=worker.stderr.read().decode()
            if result.returncode or status:raise RuntimeError(result.stderr+detail)
        report=json.loads(result.stdout)
        stats=report.get('device') or report['stats']
        if fixture in ('coupled','occupancy','fine','skin','rigid','fresh-order') and not stats.get('metalFullIntervals'):raise RuntimeError('No complete numerical device interval receipt')
        if stats['device']!='metal' or stats['faults'] or (stats['fallbacks'] and fixture!='box') or not stats['metalDescents'] or stats['deviceIntervals']:
            raise RuntimeError('No genuine partial Metal runtime receipt')
        batch=re.search(r'Metal runtime batches=(\d+) wholeTrials=(\d+) sweeps=(\d+)(?: receipts=(\d+))?',detail)
        return dict(fixture=fixture,shaderSha256=hashlib.sha256(src.encode()).hexdigest(),metalDevice=detail.splitlines()[0],runtimeBatches=dict(zip(("commands","wholeTrials","sweeps","receipts"),(int(v or 0) for v in batch.groups()))) if batch else None,report=report)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--fixture',choices=['outer','coupled','box','occupancy','rigid','cut','fine','skin','gate-failure','fresh-order'],default='coupled')
    ap.add_argument('--case',type=int);ap.add_argument('--timeout',type=float,default=300)
    args=ap.parse_args();print(json.dumps(run(args.fixture,args.case,args.timeout),indent=2))

if __name__=='__main__':main()
