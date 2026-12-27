"""Code-only installation of pinned textile data-plane runtime/bundles."""
import hashlib,io,json,os,pathlib,shutil,sys,tarfile,tempfile
ROOT=pathlib.Path("/workspace/biome-rental-cpu-runtime")
NODE_ARCHIVE="48cc0e21e048790e54c0cf5749c2725005313d652651c40b7a21feb9697aaf75"
NODE_BINARY="904a6d3484241d466989f9df9ba3aab822b1496191bdb28230eb491a55c32a52"
def sha(b):return hashlib.sha256(b).hexdigest()
def install_node(raw):
    if sha(raw)!=NODE_ARCHIVE:raise ValueError("Pinned Node archive mismatch")
    dest=ROOT/"node-v24.22.2-linux-x64";binary=dest/"node"
    if binary.is_file():
        if sha(binary.read_bytes())!=NODE_BINARY:raise ValueError("Existing Node image mismatch")
        return
    if dest.exists():raise ValueError("Unreconciled Node install")
    dest.parent.mkdir(parents=True,exist_ok=True)
    stage=pathlib.Path(tempfile.mkdtemp(prefix=".node-",dir=dest.parent))
    try:
        with tarfile.open(fileobj=io.BytesIO(raw),mode="r:xz") as tf:
            member=tf.getmember("node-v24.22.2-linux-x64/bin/node")
            if not member.isfile():raise ValueError("Unexpected Node member")
            payload=tf.extractfile(member).read()
        if sha(payload)!=NODE_BINARY:raise ValueError("Pinned Node binary mismatch")
        (stage/"node").write_bytes(payload);os.chmod(stage/"node",0o755);os.rename(stage,dest)
    finally:
        if stage.exists():shutil.rmtree(stage)
def install_bundle(raw,digest):
    if len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):raise ValueError("Invalid bundle digest")
    dest=ROOT/"textile"/digest;dest.parent.mkdir(parents=True,exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(raw),mode="r:gz") as tf:
        members=tf.getmembers()
        if any(not m.isfile() for m in members) or len({m.name for m in members})!=len(members):raise ValueError("Bundle contains non-file or duplicate member")
        manifest_bytes=tf.extractfile("manifest.json").read()
        if sha(manifest_bytes)!=digest:raise ValueError("Bundle manifest digest differs")
        manifest=json.loads(manifest_bytes)
        if set(m.name for m in members)!=set(manifest["files"])|{"manifest.json"}:raise ValueError("Bundle membership differs")
        if dest.is_dir():
            if (dest/"manifest.json").read_bytes()!=manifest_bytes or any(sha((dest/n).read_bytes())!=h for n,h in manifest["files"].items()):raise ValueError("Existing bundle differs")
            return
        if dest.exists():raise ValueError("Unreconciled bundle destination")
        stage=pathlib.Path(tempfile.mkdtemp(prefix=".bundle-",dir=dest.parent))
        try:
            for member in members:
                target=(stage/member.name).resolve();target.relative_to(stage.resolve())
                b=tf.extractfile(member).read()
                if member.name!="manifest.json" and sha(b)!=manifest["files"][member.name]:raise ValueError("Bundle file hash differs")
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(b)
            os.rename(stage,dest)
        finally:
            if stage.exists():shutil.rmtree(stage)
if __name__=="__main__":
    os.nice(19)
    # Owner only submits pinned code release artifacts; no media or arbitrary
    # caller input. The trusted SSH adapter checks current lease and headroom.
    raw=sys.stdin.buffer.read()
    if sys.argv[1]=="node":install_node(raw)
    elif sys.argv[1]=="bundle":install_bundle(raw,sys.argv[2])
    else:raise ValueError("Unknown install")
    print(json.dumps({"installed":True,"kind":sys.argv[1]}))
