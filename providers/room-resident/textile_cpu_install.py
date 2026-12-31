"""Build a staged exact Mac CPU catalog; never mutate the running release.

Use a reviewed provider source tree. Installation of its source and
SHA-identified catalog is a separate managed activation.
"""
import argparse,hashlib,json,os,pathlib,platform,re,shutil,subprocess,tempfile

def sha(raw):return hashlib.sha256(raw).hexdigest()
def closure(source):
    roots={"textile_cpu_local.py","textile_local_service.py","textile_session.py","textile_session_service.py",
           "textile_gpu.mjs","textile_session_worker.mjs","web/textile_local_trial.js","package.json",
           "node_modules/three/package.json","node_modules/three/build/three.module.js","node_modules/three/build/three.core.js"}
    roots|={str(p.relative_to(source)) for p in (source/"native/textile_gpu").iterdir() if p.is_file() and p.suffix in (".hpp",".cpp")}
    done=set()
    while roots-done:
        name=(roots-done).pop();p=source/name
        if not p.is_file():raise ValueError("Missing exact CPU source "+name)
        if p.suffix in (".js",".mjs") and not name.startswith("node_modules/"):
            for ref in re.findall(r"""(?:\bfrom\s*|\bimport\s*(?:\(\s*)?)["'](\.{1,2}/[^"']+)["']""",p.read_text()):
                dep=os.path.normpath(str(pathlib.Path(name).parent/ref))
                if dep.startswith("../"):raise ValueError("Numerical source escapes provider")
                roots.add(dep)
        done.add(name)
    return {n:sha((source/n).read_bytes()) for n in sorted(done)}
def stage(source,output,memory,checkpoints,source_commit=None):
    source=source.resolve();output=output.resolve()
    if output.exists():raise ValueError("Staged catalog already exists")
    if platform.system()!="Darwin" or platform.machine()!="arm64":raise ValueError("Mac arm64 CPU build required")
    if type(memory) is not int or memory<=0 or type(checkpoints) is not int or checkpoints<=0:raise ValueError("Existing physical resource envelope required")
    if source_commit is not None and not re.fullmatch("[a-f0-9]{40}",source_commit):raise ValueError("Exact source commit required")
    node=pathlib.Path(shutil.which("node") or "/opt/homebrew/bin/node").resolve()
    files=closure(source);kernel=sha(json.dumps(files,sort_keys=True,separators=(",",":")).encode())
    output.mkdir(mode=0o700,parents=True);(output/"cpu").mkdir(mode=0o700)
    with tempfile.TemporaryDirectory() as td:
        binary=pathlib.Path(td)/"worker"
        subprocess.run(["c++","-O3","-std=c++17","-ffp-contract=off","native/textile_gpu/solver.cpp","-o",str(binary)],cwd=source,check=True)
        ident=sha(binary.read_bytes());shutil.copy2(binary,output/"cpu"/ident);(output/"cpu"/ident).chmod(0o755)
    if closure(source)!=files:raise RuntimeError("CPU numerical source changed during build")
    spec=dict(protocol="variational-v2",precision="binary64",platform=platform.system(),architecture=platform.machine(),
              sha256=ident,source_sha256=files["native/textile_gpu/solver.cpp"],node_path=str(node),
              node_sha256=sha(node.read_bytes()),buffer_bytes=memory//4)
    manifest=json.dumps(dict(schema=1,kernel=kernel,files=files,cpu=spec),sort_keys=True,separators=(",",":")).encode()
    (output/"manifest.json").write_bytes(manifest)
    release=dict(schema=1,kernel=kernel,bundle=sha(manifest),memory_bytes=memory,checkpoint_frames=checkpoints,source_commit=source_commit)
    (output/"release.json").write_text(json.dumps(release,sort_keys=True,separators=(",",":")))
    return dict(**release,binary=ident,files=len(files),path=str(output))
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--source",type=pathlib.Path,required=True);p.add_argument("--output",type=pathlib.Path,required=True)
    p.add_argument("--memory-bytes",type=int,required=True);p.add_argument("--checkpoint-frames",type=int,required=True);p.add_argument("--source-commit")
    a=p.parse_args();print(json.dumps(stage(a.source,a.output,a.memory_bytes,a.checkpoint_frames,a.source_commit)))
