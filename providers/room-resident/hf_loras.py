"""Owner-selected public Hugging Face adapter imports. Never load remote code."""
from __future__ import annotations
import contextlib,fcntl,hashlib,json,math,os,re,subprocess,sys,time
from pathlib import Path,PurePosixPath
from urllib.parse import urlparse,unquote,quote
from mflux_jobs import atomic_json,check_id,executable

def parse_link(value):
    if not isinstance(value,str):raise ValueError("Paste a Hugging Face model or safetensors link")
    u=urlparse(value.strip())
    if u.scheme!="https" or u.netloc.lower()!="huggingface.co":raise ValueError("Use an HTTPS huggingface.co model link")
    parts=[unquote(x) for x in u.path.strip("/").split("/")]
    if len(parts)<2 or not all(re.fullmatch(r"[A-Za-z0-9_.-]+",x) and x not in (".","..") for x in parts[:2]):
        raise ValueError("Missing Hugging Face model repository")
    repo="/".join(parts[:2]); rev="main"; filename=None; prefix=""
    if len(parts)>2:
        if parts[2] not in ("tree","blob","resolve") or len(parts)<4:raise ValueError("Choose a model repository, folder or file")
        rev=parts[3]
        if not rev or rev in (".",".."):raise ValueError("Missing repository revision")
        rest="/".join(parts[4:])
        if rest and (PurePosixPath(rest).is_absolute() or any(x in (".","..") for x in rest.split("/"))):raise ValueError("Invalid repository file path")
        if parts[2] in ("blob","resolve"):
            if not rest.lower().endswith(".safetensors"):raise ValueError("Choose a .safetensors adapter file")
            filename=rest
        else:prefix=rest.rstrip("/")+"/" if rest else ""
    return repo,rev,filename,prefix

def browse(value):
    from huggingface_hub import HfApi
    repo,rev,filename,prefix=parse_link(value)
    info=HfApi().model_info(repo,revision=rev,files_metadata=True,token=False)
    files=[]
    for f in info.siblings:
        n=f.rfilename
        if not n.lower().endswith(".safetensors") or not n.startswith(prefix) or filename and n!=filename:continue
        lfs=getattr(f,"lfs",None)
        files.append(dict(filename=n,bytes=f.size,sha256=getattr(lfs,"sha256",None),
            url="https://huggingface.co/"+repo+"/resolve/"+quote(info.sha,safe="")+"/"+quote(n,safe="/")))
    if filename and not files:raise ValueError("Adapter was not found at this revision")
    return dict(repo=repo,revision=info.sha,files=files)

def python():
    return str(Path(executable("mflux-generate-z-image-turbo")).resolve().parent/"python")

class Library:
    def __init__(self,data):
        self.root=Path(data)/"mflux-imported-loras";self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.processes={}
    def folder(self,key):return self.root/check_id(key)
    def read(self,key):
        try:return json.loads((self.folder(key)/"manifest.json").read_text())
        except OSError:raise ValueError("Imported LoRA not found")
    def listing(self):
        out=[]
        for p in sorted(self.root.glob("*/manifest.json")):
            try:
                j=self.read(p.parent.name)
                if j["status"] in ("queued","downloading"):self.ensure(j["id"])
                out.append(j)
            except (ValueError,KeyError,OSError):continue
        return out
    def discover(self,url):
        parse_link(url)
        a=subprocess.run([python(),str(Path(__file__).resolve()),"browse",url],capture_output=True,text=True)
        if a.returncode:raise ValueError(a.stderr.strip().splitlines()[-1] if a.stderr.strip() else "Hugging Face lookup failed")
        return json.loads(a.stdout)
    def queue(self,url):
        repo,rev,name,_=parse_link(url)
        if not name:raise ValueError("Select one adapter from the repository")
        b=self.discover(url);f=b["files"][0]
        key=hashlib.sha256(json.dumps([b["repo"],b["revision"],f["filename"]]).encode()).hexdigest()[:32]
        folder=self.folder(key);folder.mkdir(mode=0o700,exist_ok=True)
        if (folder/"manifest.json").is_file():
            j=self.read(key)
            if j["status"] in ("ready","queued","downloading"):
                if j["status"]!="ready":self.ensure(key)
                return j
        with (folder/"lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            meta=folder/"manifest.json"
            if not meta.exists():
                j=dict(id=key,repo=b["repo"],revision=b["revision"],filename=f["filename"],url=f["url"],bytes=f["bytes"],
                    expectedSha256=f["sha256"],status="queued",stage="Queued for download",created=time.time(),error="")
                atomic_json(meta,j)
            else:
                j=self.read(key)
                if j["status"]=="failed":
                    j.update(status="queued",stage="Retrying download",error="");atomic_json(meta,j)
        if j["status"]!="ready":self.ensure(key)
        return j
    def ensure(self,key):
        old=self.processes.get(key)
        if old and old.poll() is None:return
        folder=self.folder(key)
        with (folder/"run.log").open("ab") as log:
            self.processes[key]=subprocess.Popen([python(),str(Path(__file__).resolve()),"download",str(self.root),key],
                 stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    def selection(self,values):
        if values is None:values=[]
        if not isinstance(values,list):raise ValueError("Choose imported adapters and their strengths")
        out=[]
        for val in values:
            if not isinstance(val,dict):raise ValueError("Choose imported adapters and their strengths")
            j=self.read(val.get("id"));scale=val.get("scale",1.)
            if type(scale) not in (float,int) or not math.isfinite(scale):raise ValueError("LoRA strength must be a finite number")
            if j["status"]!="ready" or not (self.folder(j["id"])/"adapter.safetensors").is_file():raise ValueError("Selected adapter download is not complete")
            out.append(dict(id=j["id"],scale=scale,repo=j["repo"],revision=j["revision"],filename=j["filename"],sha256=j["sha256"]))
        return out
    def normalize_stack(self,rows):
        if not isinstance(rows,list):raise ValueError("Choose ordered LoRA layers")
        out=[]
        for row in rows:
            if not isinstance(row,dict):raise ValueError("Choose an adapter layer")
            kind=row.get("kind");scale=adapter_weight(row.get("scale",1.));enabled=row.get("enabled",True)
            if type(enabled)!=bool:raise ValueError("Choose whether the layer is enabled")
            v=dict(kind=kind,scale=scale,enabled=enabled)
            if kind=="primary":
                # A primary slot represents the default model or explicit checkpoint test.
                pass
            elif kind=="trained":
                model=row.get("model")
                if not isinstance(model,str) or ":" not in model:raise ValueError("Choose a trained adapter")
                if enabled:
                    from auto_media_pipeline import adapter_spec
                    if not adapter_spec(self.root.parent,model):raise ValueError("Choose an available trained adapter")
                v["model"]=model
            elif kind=="imported":
                v["id"]=check_id(row.get("id"))
                token=row.get("trigger","")
                if not isinstance(token,str):raise ValueError("Imported adapter trigger must be text")
                if token.strip():v["trigger"]=token.strip()
                if enabled:self.selection([dict(id=v["id"],scale=scale)])
            else:raise ValueError("Choose a recognized adapter layer")
            out.append(v)
        if sum(v["kind"]=="primary" for v in out)>1:raise ValueError("The default-model slot may appear once")
        return out

    def reconcile_stack(self,rows,selection,weight):
        # Older API clients may still update their legacy imported selection;
        # preserve the positions of unchanged rows and append newly selected imports.
        imported={v["id"]:v["scale"] for v in selection};seen=set();out=[]
        for row in rows:
            row=dict(row)
            if row["kind"]=="primary":row["scale"]=weight
            elif row["kind"]=="imported":
                uid=row["id"]
                if uid in imported:row.update(scale=imported[uid],enabled=True);seen.add(uid)
                else:row["enabled"]=False
            out.append(row)
        out.extend(dict(kind="imported",id=uid,scale=scale,enabled=True) for uid,scale in imported.items() if uid not in seen)
        return out

    def resolve_stack(self,selection,weight,*,settings=None,imported_override=True):
        settings=self.settings() if settings is None else settings
        if "adapterStack" not in settings:return None
        rows=self.reconcile_stack(settings["adapterStack"],selection,weight) if imported_override else settings["adapterStack"]
        from auto_media_pipeline import adapter_spec
        from mflux_jobs import Jobs,checkpoints
        trainer=Jobs(self.root.parent);resolved=[]
        for row in rows:
            if not row.get("enabled",True):continue
            kind=row["kind"];out=dict(kind=kind,scale=row["scale"])
            if kind=="imported":
                out["id"]=row["id"]
                if row.get("trigger"):out["trigger"]=row["trigger"]
            elif kind=="trained":
                spec=adapter_spec(self.root.parent,row["model"])
                run=spec.get("lora") or spec.get("checkpointTrain")
                if not run:raise ValueError("Trained adapter not available")
                out.update(model=row["model"],runId=run,checkpointStep=spec.get("checkpointStep"),trigger=trainer.read(run).get("trigger",""),file=f"{len(resolved):06d}.safetensors")
                if out["checkpointStep"] is not None and not any(x[0]==out["checkpointStep"] for x in checkpoints(trainer.folder(run))):raise ValueError("Saved adapter checkpoint unavailable")
            resolved.append(out)
        return resolved

    def snapshot_stack(self,stack,path):
        if stack is None:return
        from mflux_jobs import Jobs,checkpoints,extract_checkpoint_adapter
        trainer=Jobs(self.root.parent);folder=path/"trained-loras"
        for row in stack:
            if row["kind"]!="trained":continue
            folder.mkdir(exist_ok=True)
            dst=folder/row["file"]
            if dst.exists():continue
            if row["checkpointStep"] is None:os.link(trainer.adapter(row["runId"]),dst)
            else:
                saved=next((x for x in checkpoints(trainer.folder(row["runId"])) if x[0]==row["checkpointStep"]),None)
                if saved is None:raise ValueError("Saved adapter checkpoint unavailable")
                extract_checkpoint_adapter(saved,dst)

    def settings(self):
        path=self.root/"transform-settings.json"
        if not path.is_file():return dict(importedLoras=[],trainedAdapterWeight=1.,defaultModel="auto")
        result=json.loads(path.read_text())
        result.setdefault("trainedAdapterWeight",1.)
        result.setdefault("defaultModel","auto")
        return result
    def save_settings(self,spec):
        with (self.root/"settings.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            result=self.settings()
            if "importedLoras" in spec:
                if not isinstance(spec["importedLoras"],list):raise ValueError("Choose imported adapters and strengths")
                chosen=self.selection(spec["importedLoras"])
                result["importedLoras"]=[dict(id=v["id"],scale=v["scale"]) for v in chosen]
            if "trainedAdapterWeight" in spec:
                result["trainedAdapterWeight"]=adapter_weight(spec["trainedAdapterWeight"])
            if "defaultModel" in spec:
                value=spec["defaultModel"]
                if not isinstance(value,str):raise ValueError("Choose a default model")
                result["defaultModel"]=value
            if "adapterStack" in spec:
                rows=self.normalize_stack(spec["adapterStack"])
                result["adapterStack"]=rows
                result["importedLoras"]=[dict(id=v["id"],scale=v["scale"]) for v in rows if v["kind"]=="imported" and v["enabled"]]
                primary=next((v for v in rows if v["kind"]=="primary"),None)
                if primary:result["trainedAdapterWeight"]=primary["scale"]
            elif "adapterStack" in result and ("importedLoras" in spec or "trainedAdapterWeight" in spec):
                result["adapterStack"]=self.reconcile_stack(result["adapterStack"],result["importedLoras"],result["trainedAdapterWeight"])
            if ("defaultModel" in spec or "adapterStack" in spec) and primary_enabled(result):
                from auto_media_pipeline import adapter_spec
                adapter_spec(self.root.parent,result["defaultModel"])
            atomic_json(self.root/"transform-settings.json",result)
        return result
    def snapshot(self,selection,path):
        if not selection:return
        folder=path/"imported-loras";folder.mkdir(exist_ok=True)
        for v in selection:
            src=self.folder(v["id"])/"adapter.safetensors";dst=folder/(v["id"]+".safetensors")
            if not dst.exists():os.link(src,dst)

def adapter_weight(value):
    if type(value) not in (int,float) or not math.isfinite(value):raise ValueError("Trained adapter weight must be a finite number")
    return value

def primary_enabled(settings):
    stack=settings.get("adapterStack")
    return stack is None or any(r["kind"]=="primary" and r.get("enabled",True) and r["scale"]!=0 for r in stack)


def combined_trigger(primary,stack):
    if stack is None:return primary
    tokens=[]
    for row in stack:
        if row["scale"]==0:continue
        token=primary if row["kind"]=="primary" else row.get("trigger","")
        if token and token not in tokens:tokens.append(token)
    return ", ".join(tokens)

def layers(folder,job,primary=None):
    stack=job.get("adapterStack")
    if stack is not None:
        rows=[]
        for v in stack:
            kind=v["kind"]
            if kind=="primary":
                if primary:rows.append((str(primary),adapter_weight(v["scale"])))
                continue
            if kind=="imported":f=folder/"imported-loras"/(check_id(v["id"])+".safetensors")
            elif kind=="trained":
                name=v["file"]
                if not re.fullmatch(r"\d+\.safetensors",name):raise ValueError("Invalid queued trained adapter filename")
                f=folder/"trained-loras"/name
            else:raise ValueError("Invalid queued adapter layer")
            if not f.is_file():raise ValueError("Queued LoRA snapshot is missing")
            rows.append((str(f),adapter_weight(v["scale"])))
        return rows
    rows=[(str(primary),adapter_weight(job.get("trainedAdapterWeight",1.)))] if primary else []
    for v in job.get("importedLoras",[]):
        f=folder/"imported-loras"/(check_id(v["id"])+".safetensors")
        if not f.is_file():raise ValueError("Queued imported LoRA is missing")
        rows.append((str(f),v["scale"]))
    return rows

def download(root,key):
    from huggingface_hub import hf_hub_download
    from safetensors import safe_open
    folder=Path(root)/check_id(key);meta=folder/"manifest.json"
    with (folder/"lock").open("a") as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        j=json.loads(meta.read_text())
        if j["status"]=="ready":return
        j.update(status="downloading",stage="Downloading selected safetensors file",error="");atomic_json(meta,j)
        try:
            f=Path(hf_hub_download(j["repo"],j["filename"],revision=j["revision"],token=False,local_dir=folder/"download"))
            if j.get("bytes") is not None and f.stat().st_size!=j["bytes"]:raise ValueError("Downloaded size differs from Hugging Face metadata")
            h=hashlib.sha256()
            with f.open("rb") as fp:
                for block in iter(lambda:fp.read(1024*1024),b""):h.update(block)
            digest=h.hexdigest()
            if j.get("expectedSha256") and digest!=j["expectedSha256"]:raise ValueError("Downloaded checksum differs from Hugging Face metadata")
            # Validate the tensor container, not the model name; MFLUX's native
            # loader verifies compatibility and will fail rather than silently ignore it.
            with safe_open(str(f),framework="np") as handle:
                if not list(handle.keys()):raise ValueError("No tensors in adapter file")
            os.replace(f,folder/"adapter.safetensors")
            j.update(status="ready",stage="Downloaded; compatibility checked when applied",sha256=digest,bytes=(folder/"adapter.safetensors").stat().st_size,error="")
        except Exception as exc:j.update(status="failed",stage="Download failed",error=str(exc))
        atomic_json(meta,j)

if __name__=="__main__":
    if sys.argv[1]=="browse":print(json.dumps(browse(sys.argv[2])))
    else:download(sys.argv[2],sys.argv[3])
