"""Hash and verify the physical deployment without copying a model or credentials."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from execution_sources import stage, ROOT
from execution_graphics import CHROME_GPU_ARGS
from textile_session_install import NODE_BINARY,NODE_ARCHIVE
from textile_session_guard import SOLVER_PROTOCOL
from execution_host import FORMAT
from rental_cpu import identity


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest():
    with stage() as (root,files,source):
        hashes={name:digest(root/name) for name in files}
        if identity(hashes)!=source:
            raise RuntimeError('Staged physical archive changed')
        # Import from the archive alone with no checkout path, development
        # environment, user site, authority data or Mac bootstrap modules.
        subprocess.run([sys.executable,'-B','-s','execution_host.py','--help'],
                       cwd=root,env={'HOME':str(root),'LANG':'C.UTF-8'},check=True,
                       stdout=subprocess.DEVNULL)
    component=['package-lock.json','package.json','textile_gpu.mjs','textile_session_worker.mjs',
               'deploy/execution-nvidia.Dockerfile','benchmarks/metal_shell_source.py',
               'benchmarks/metal_precision.py','web/index.html','web/room.css']
    for pattern in ['native/textile_gpu/*','web/*.js','benchmarks/execution_*.py']:
        component.extend(str(p.relative_to(ROOT)) for p in ROOT.glob(pattern)
                         if p.is_file() and p.name!='execution_manifest.py')
    inputs={name:digest(ROOT/name) for name in sorted(set(component))}
    return dict(source_sha256=source,staged_files=hashes,staged_count=len(files),
                additional_input_sha256=inputs,contract=FORMAT,
                director=['python3','-B','-u','server.py','--execution-host'],
                installer=['python3','-B','install_mac.py','--execution-host'],
                journal='execution/authority.sqlite', trials='execution/trials.json',
                local=dict(numerical='CPU',browser='Chrome',dependencies=json.loads(
                        (ROOT/'package.json').read_text())['dependencies']),
                remote=dict(protocol=SOLVER_PROTOCOL,catalog='vast-compute/textile-session-runtime',
                            node='v24.22.2-linux-x64',node_binary_sha256=NODE_BINARY,
                            node_archive_sha256=NODE_ARCHIVE,graphics_flags=CHROME_GPU_ARGS,
                            driver_capabilities=['compute','utility','graphics'],
                            additional_ram_bytes=4<<30,additional_vram_bytes=2<<30,
                            minimum_primary_vram_bytes=16<<30,additional_pids=512,cpu=2,
                            primary='existing-running-only'))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--check',type=Path,help='Compare the staged deployment and every additional input')
    opts=p.parse_args()
    record=manifest()
    if opts.check:
        pinned=json.loads(opts.check.read_text())
        expected=pinned['deployment']
        for name,value in pinned.get('supplemental_files',{}).items():
            path=(ROOT/name).resolve()
            if not path.is_relative_to(ROOT/'deploy') or digest(path)!=value:
                raise SystemExit('Different deployment recipe: '+name)
        if expected!=record:
            changed=[k for k in sorted(set(expected)|set(record)) if record.get(k)!=expected.get(k)]
            raise SystemExit('Different deployment fields: '+', '.join(changed))
        print('Verified',record['source_sha256'],record['staged_count'],'staged files')
    else:
        print(json.dumps(record,indent=2,sort_keys=True))


if __name__=='__main__':
    main()
