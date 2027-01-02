"""Private durable prepared-study spool; never a semantic memory source."""
import base64
import hashlib
import json
import os
import re
import tempfile
import threading
import time
import zlib
from pathlib import Path

_NAME=re.compile(r"[0-9a-f]{64}\.(?:meta|payload|coverage)")
def _json(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def _digest(x):return hashlib.sha256(x).hexdigest()
def _id(handle,section,key):return _digest(_json([handle,section,key]))
def _atomic(path,raw):
    fd,tmp=tempfile.mkstemp(prefix=".study-prepared-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
        fd=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

class PreparedStore:
    def __init__(self,data):
        self.root=Path(data)/"tiktok-study-prepared"
        if self.root.is_symlink():raise ValueError("Unexpected prepared cache link")
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.root.stat().st_uid!=os.getuid() or self.root.stat().st_mode & 0o077:
            raise PermissionError("Prepared cache must be private")
        self.lock=threading.RLock()
        self.ordinal=max([time.time_ns(),*(x.get("ordinal",0) for x in self.records())])
    def _path(self,ident,extension):
        if not re.fullmatch(r"[0-9a-f]{64}",ident):raise ValueError("Invalid prepared identity")
        p=self.root/(ident+"."+extension)
        if p.is_symlink():raise ValueError("Unexpected prepared cache link")
        return p
    def records(self,handle=None,section=None):
        rows=[]
        with self.lock:
            for path in self.root.glob("*.meta"):
                if not _NAME.fullmatch(path.name) or path.is_symlink():continue
                try:
                    r=json.loads(path.read_bytes())
                    if (path.stem!=_id(r["handle"],r["section"],r["key"])
                            or r.get("id")!=path.stem or type(r.get("ordinal")) is not int
                            or type(r.get("bytes")) is not int or r["bytes"]<0
                            or not re.fullmatch(r"[0-9a-f]{64}",r.get("digest",""))):continue
                    if (handle is None or r["handle"]==handle) and (section is None or r["section"]==section):
                        rows.append(r)
                except (OSError,ValueError,KeyError,TypeError):continue
        return sorted(rows,key=lambda r:r["ordinal"])
    def cleanup(self):
        # Only this spool's own uncommitted payloads and atomic temp files.
        with self.lock:
            ids={_id(r["handle"],r["section"],r["key"]) for r in self.records()}
            for p in self.root.iterdir():
                if p.is_symlink():continue
                if (p.name.startswith(".study-prepared-") or
                    _NAME.fullmatch(p.name) and p.suffix==".payload" and p.stem not in ids):
                    p.unlink(missing_ok=True)
    def put(self,handle,section,item,identity):
        if "_audioCapture" in item:raise ValueError("Raw PCM cannot enter prepared cache")
        key=item["key"];ident=_id(handle,section,key)
        raw=zlib.compress(_json(item),1)
        with self.lock:
            self.ordinal+=1
            meta=dict(handle=handle,section=section,key=key,ordinal=self.ordinal,digest=_digest(raw),
                      bytes=len(raw),capturedAt=item.get("capturedAt"),id=ident)
            if identity:
                meta["cover"]=base64.b64encode(identity[0]).decode()
                meta["variation"]=identity[1]
            payload=self._path(ident,"payload");index=self._path(ident,"meta")
            if index.exists():raise ValueError("Prepared identity already exists")
            try:
                _atomic(payload,raw)
                _atomic(index,_json(meta))
            except BaseException:
                index.unlink(missing_ok=True);payload.unlink(missing_ok=True)
                raise
            return meta
    def load(self,meta):
        ident=_id(meta["handle"],meta["section"],meta["key"])
        with self.lock:
            raw=self._path(ident,"payload").read_bytes()
            if len(raw)!=meta["bytes"] or _digest(raw)!=meta["digest"]:raise ValueError("Prepared source digest mismatch")
        try:item=json.loads(zlib.decompress(raw))
        except zlib.error as exc:raise ValueError("Prepared payload corruption") from exc
        if item["key"]!=meta["key"] or "_audioCapture" in item:raise ValueError("Prepared source identity mismatch")
        identity=(base64.b64decode(meta["cover"],validate=True),meta["variation"]) if "cover" in meta else None
        return item,identity
    def remove(self,meta):
        ident=_id(meta["handle"],meta["section"],meta["key"])
        with self.lock:
            self._path(ident,"meta").unlink(missing_ok=True)
            self._path(ident,"payload").unlink(missing_ok=True)
    def coverage(self,handle,section):
        p=self._path(_id(handle,section,"coverage"),"coverage")
        try:
            row=json.loads(p.read_bytes())
            if (row.get("handle")!=handle or row.get("section")!=section or row.get("status") not in ("complete","private","unavailable")
                    or not isinstance(row.get("keys"),list) or any(not isinstance(x,str) for x in row["keys"])):
                return None
            return row
        except (OSError,ValueError,TypeError):return None
    def set_coverage(self,handle,section,status,keys,evidence=None):
        row=dict(handle=handle,section=section,status=status,keys=sorted(keys),observedAt=time.time())
        if evidence is not None:row["observationEvidence"]=evidence
        with self.lock:
            _atomic(self._path(_id(handle,section,"coverage"),"coverage"),_json(row))
    def clear_coverage(self,handle,section):
        with self.lock:self._path(_id(handle,section,"coverage"),"coverage").unlink(missing_ok=True)
    def remove_handle(self,handle):
        with self.lock:
            for row in self.records(handle):self.remove(row)
            for section in ("posts","likes","reposts","following"):self.clear_coverage(handle,section)
    def clear(self):
        with self.lock:
            for p in self.root.iterdir():
                if not p.is_symlink() and (_NAME.fullmatch(p.name) or p.name.startswith(".study-prepared-")):
                    p.unlink(missing_ok=True)


def prepare_media_item(service,item,check):
    """Finish the existing playback capture before any Qwen semantic work."""
    check()
    captured=item.pop("_audioCapture",None)
    if captured is not None:
        import tiktok_study_audio as audio
        item["audio"]=audio.transcribe(captured,Path.home()/".local/share/biome-room/auxiliary-speech/v1.9.6",check)
    import tiktok_study_notes as notes
    notes.prepare_visual_ocr(item,check)
    check()
    return item
