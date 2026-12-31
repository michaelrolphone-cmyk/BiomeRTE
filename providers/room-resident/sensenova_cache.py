"""Public SenseNova build-cache identity and destination activation.

Only public, pinned native binaries and their original stage receipts are
eligible. No environment, credentials, user inputs or qualification receipts.
"""
import hashlib,json,os,platform,re,shutil,subprocess,sys
from pathlib import Path

RUNTIME_REV="6320962c3725325120cf174a84d2b77f2eb7ddbe"
MODEL_REV="24011ff4d5b20d55bdca65e3febbade836070d24"
BUILD_FILES={
 "native-cuda-build":("sensenova-decision-infer","upstream/build/cuda/bin/sensenova-decision-infer"),
 "native-verifier-build":("biome-verify-gguf","upstream/build/cuda/bin/biome-verify-gguf"),
}
# The same literal executes on a previously deployed source and current target.
FINGERPRINT_CODE=r'''
import json,platform,subprocess
def out(*a):
 return subprocess.check_output(a,text=True).strip()
cc=out("nvidia-smi","--query-gpu=compute_cap","--format=csv,noheader").splitlines()[0].replace(".","")
packages={}
for package in ("libc6","libstdc++6","libgomp1","cuda-cudart-12-8","libcublas-12-8"):
 p=subprocess.run(["dpkg-query","-W","-f=${Version}",package],capture_output=True,text=True)
 packages[package]=p.stdout.strip() if p.returncode==0 else None
print(json.dumps({"cc":cc,"nvcc":out("nvcc","--version"),"cxx":out("c++","--version").splitlines()[0],"arch":platform.machine(),"glibc":out("getconf","GNU_LIBC_VERSION"),"nativeTarget":out("c++","-march=native","-Q","--help=target","-x","c++","-c","/dev/null","-o","/dev/null"),"packages":packages},sort_keys=True))
'''
def canonical(x):return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
def digest(path):
 with Path(path).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def fingerprint():
 return json.loads(subprocess.check_output([sys.executable,"-c",FINGERPRINT_CODE],text=True))
def identity_key(identity):
 if not isinstance(identity,dict) or set(identity)!={"cc","nvcc","cxx","arch","glibc","nativeTarget","packages"}:raise ValueError("Invalid public build ABI identity")
 if not re.fullmatch(r"\d+",str(identity["cc"])) or any(not isinstance(identity[k],str) or not identity[k] for k in ("nvcc","cxx","arch","glibc","nativeTarget")):raise ValueError("Incomplete public build ABI identity")
 if not isinstance(identity["packages"],dict):raise ValueError("Invalid public ABI package evidence")
 return hashlib.sha256(canonical({"runtime":RUNTIME_REV,"identity":identity})).hexdigest()

def verify_build(folder,manifest,identity=None):
 folder=Path(folder)
 if manifest.get("schema")!=1 or manifest.get("runtimeRevision")!=RUNTIME_REV or manifest.get("key")!=identity_key(manifest["identity"]):raise ValueError("Public build cache identity mismatch")
 if identity is not None and manifest["identity"]!=identity:raise ValueError("Public native ABI differs")
 rows=manifest.get("artifacts")
 expected={name for stage,(name,_) in BUILD_FILES.items()} | {stage+".ok.json" for stage in BUILD_FILES}
 if not isinstance(rows,dict) or set(rows)!=expected:raise ValueError("Unexpected public native cache members")
 for name,row in rows.items():
  f=folder/name
  if f.is_symlink() or not f.is_file() or f.stat().st_size!=row["size"] or digest(f)!=row["sha256"]:raise ValueError("Public build artifact does not match manifest: "+name)
 for stage,(name,relative) in BUILD_FILES.items():
  marker=json.loads((folder/(stage+".ok.json")).read_text())
  if marker.get("schema")!=1 or marker.get("stage")!=stage or marker.get("outputs")!={relative:rows[name]["sha256"]}:raise ValueError("Native verification stage receipt differs: "+stage)
 return manifest

def activate(root,identity):
 """Exact ABI selection after prerequisites. Native Journal independently checks recipe/signature."""
 root=Path(root);key=identity_key(identity);folder=root/"public-cache"/"builds"/key
 receipt=folder/"manifest.json"
 if not receipt.is_file():return False
 manifest=verify_build(folder,json.loads(receipt.read_text()),identity)
 for stage,(name,relative) in BUILD_FILES.items():
  for src,dst in ((folder/name,root/relative),(folder/(stage+".ok.json"),root/"stages"/(stage+".ok.json"))):
   dst.parent.mkdir(parents=True,exist_ok=True)
   # A retained original stage is always preferable to a cache restore. The
   # Journal verifies both and will rebuild if signatures no longer match.
   if dst.exists():continue
   tmp=dst.with_name(dst.name+".cache-part")
   shutil.copy2(src,tmp)
   if digest(tmp)!=digest(src):raise ValueError("Native cache activation byte mismatch")
   if src.name==name:tmp.chmod(0o700)
   os.replace(tmp,dst)
 return True
