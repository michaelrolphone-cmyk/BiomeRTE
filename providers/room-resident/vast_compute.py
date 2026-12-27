"""Owner-selected Vast training execution; local checkpoints are authoritative."""
from __future__ import annotations
import contextlib, datetime, fcntl, hashlib, json, math, os, pathlib, shutil, signal, subprocess, sys, tarfile, tempfile, threading, time, urllib.error, urllib.parse, urllib.request, uuid, zipfile
from pathlib import Path
import vast_watchdog as watchdog
from mflux_jobs import atomic_json,check_id,checkpoints,latest_checkpoint,resume_checkpoint_valid,MODEL,SNAPSHOT,Stopped,export_adapter
FLOOR=1.0
MONTHLY_TARGET=30.0
MONTHLY_BUDGET=MONTHLY_TARGET # legacy display field, not an admission cap
API="https://console.vast.ai/api/"
IMAGE="nvidia/cuda:13.0.0-runtime-ubuntu24.04"
MODEL_ID="filipstrand/Z-Image-Turbo-mflux-4bit"
REMOTE="/workspace/room-lora"
class CloudUnavailable(ValueError):pass
class TransientCloudUnavailable(CloudUnavailable):pass
class ProviderRejected(CloudUnavailable):
    """An explicit provider rejection, not an ambiguous transport failure."""
    def __init__(self,message,status=None):super().__init__(message);self.status=status
VAST_STATUS_INTERVAL=10.0
VAST_BILLING_RESERVE_SECONDS=90.0
class Handoff(Exception):pass
class RentalBusy(CloudUnavailable):pass

def lease_paths(data):
    data=Path(data)
    seen=set()
    for root in (data/"mflux-jobs"/"jobs",data/"Gallery"/".mflux-transforms"/"jobs",data/"mflux-training"/"rented-caption-runs",data/"sensenova-decision"/"runs",data/"quinn-rented"/"runs"):
        for receipt in root.glob("*/vast-lease.json"):
            seen.add(receipt.resolve());yield receipt
    # Every new Lease writes an index entry regardless of purpose or caller.
    # Historical discovery remains compatible and entries cannot escape data.
    for entry in (data/"vast-compute"/"lease-index").glob("*.json"):
        try:
            receipt=(data/json.loads(entry.read_text())["receipt"]).resolve()
            receipt.relative_to(data.resolve())
            if receipt.name=="vast-lease.json" and receipt.is_file() and receipt not in seen:
                seen.add(receipt);yield receipt
        except (OSError,ValueError,KeyError,TypeError):continue


def video_lease(receipt,row):
    """Recognize the video slot including receipts written before purpose was persisted."""
    purpose=row.get("purpose")
    if purpose:return purpose=="video"
    label=str(row.get("label") or "")
    if label.startswith("room-"):return label.startswith("room-video-")
    path=Path(receipt)
    return path.parent.parent.name=="jobs" and path.parent.parent.parent.name==".mflux-transforms"


def admission_peers(settings,own_receipt,purpose):
    """Snapshot only confirmed live liabilities under rental admission lock."""
    peers=[]
    for receipt in lease_paths(settings.data):
        if receipt==own_receipt:continue
        row=json.loads(receipt.read_text())
        if row.get("state")=="released":continue
        if row.get("state")!="active" or not row.get("id") or not row.get("rate") or not row.get("deadline"):
            raise RentalBusy("Previous rental needs a confirmed budget receipt before another allocation")
        if purpose=="video" and video_lease(receipt,row):
            raise RentalBusy("Another video render rental is active; waiting for its release")
        peers.append((receipt,row))
    return peers


def peer_liability(receipt,row):
    return (str(receipt),row.get("id"),row.get("state"),billing_rate(row),float(row.get("networkReserve",0)),row.get("computeState"))


def peer_budget_signature(peers):
    # Deadline may legitimately tighten while protecting the same cohort;
    # identity and actual financial liability must not change silently.
    return sorted(peer_liability(receipt,row) for receipt,row in peers)


class Settings:
    def __init__(self,data):
        self.data=Path(data);self.root=self.data/"vast-compute";self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.path=self.root/"settings.json"
    @contextlib.contextmanager
    def lock(self):
        with (self.root/"settings.lock").open("a") as f:
            fcntl.flock(f,fcntl.LOCK_EX);yield
    def read(self):
        d=json.loads(self.path.read_text()) if self.path.exists() else {}
        return {"target":"local","credit":None,"monthlySpend":None,"reason":"","updated":0,**d,"configured":(self.root/"api-key").is_file(),"balanceFloor":FLOOR,"monthlyBudget":MONTHLY_BUDGET,"monthlyTarget":MONTHLY_TARGET}
    def update(self,**values):
        with self.lock():
            d=self.read();d.update(values,updated=time.time())
            for name in ("configured","balanceFloor","monthlyBudget","monthlyTarget"):d.pop(name,None)
            atomic_json(self.path,d)
        return self.read()
    def select(self,target):
        if target not in ("local","rented"):raise ValueError("Choose Mac or rented GPU")
        if target=="local":return self.update(target="local",reason="Mac selected")
        client=Client(self)
        try:account=client.account()
        except (OSError,ValueError) as error:return self.update(target="local",reason="Vast unavailable: "+str(error))
        if account["credit"]<=FLOOR:
            stop_all_rentals(self,client,"Vast balance at or below $1; all rentals stopped",balance=account["credit"])
            return self.update(target="local",credit=account["credit"],reason="Vast balance at or below $1; Mac selected")
        monthly,month_meta=monthly_report(client,self)
        if not account["canPay"]:return self.update(target="local",credit=account["credit"],monthlySpend=monthly,reason="Vast funding unavailable; Mac selected")
        if shared_stop_fact(self):
            if any(json.loads(p.read_text()).get("state")!="released" for p in lease_paths(self.data)):
                return self.update(target="local",reason="Previous budget stop still releasing rentals")
            # A deliberate owner selection after funding is the only restart.
            (self.root/"budget-stop.json").unlink(missing_ok=True)
        # Selection is an explicit owner retry. Reconcile only completed
        # unconfirmed creates, against the provider's complete fresh list and
        # independent billing receipt; do not repeat the original PUT.
        try:reconcile_unconfirmed(self,client,account)
        except CloudUnavailable as error:return self.update(target="local",credit=account["credit"],monthlySpend=monthly,reason=str(error))
        return self.update(target="rented",credit=account["credit"],monthlySpend=monthly,reason="Rented GPU selected for next training checkpoint",**month_meta)

def redacted_provider_error(body):
    """Retain provider's structured rejection semantics, never its raw response."""
    import re
    try:doc=json.loads(body)
    except (ValueError,UnicodeError,TypeError):return ""
    if not isinstance(doc,dict):return ""
    values=[]
    for group in (doc,doc.get("error") if isinstance(doc.get("error"),dict) else {}):
        for name in ("error_code","code","type","error","message","msg","detail"):
            text=group.get(name)
            if not isinstance(text,str) or not text.strip():continue
            # Request echoes, authentication values, provider URLs and opaque
            # credentials must never become a durable job receipt.
            text=re.sub(r"(?i)\bBearer\s+[^\s,;]+","Bearer [redacted]",text)
            text=re.sub(r"(?i)(?:api[-_ ]?key|access[-_ ]?token|secret|password|authorization|credential)\s*[:=]\s*[^\s,;]+","[credential redacted]",text)
            text=re.sub(r"https?://[^\s,;]+","[URL redacted]",text)
            text=re.sub(r"[A-Za-z0-9_+=/.-]{32,}","[opaque value redacted]",text)
            text=re.sub(r"[\x00-\x1f\x7f]+"," ",text).strip()
            if text and text not in values:values.append(text)
    return "; ".join(values)

class Client:
    # Vast documents an endpoint-specific minimum interval, without Retry-After.
    # Share pacing across the worker, guardian and owner status readers.
    STATUS_INTERVAL=VAST_STATUS_INTERVAL
    REQUEST_TIMEOUT=20.0
    RETRY_WINDOW=60.0
    def __init__(self,settings):
        self.settings=settings
        self.deadline=None
        self.pacer=settings.root/"api-pacing";self.pacer.mkdir(mode=0o700,exist_ok=True)
    def _endpoint(self,path,method):
        import re
        route=path.split("?",1)[0]
        return method+" "+re.sub(r"/[0-9]+(?=/|$)","/:id",route)
    def _pause(self,seconds,deadline,endpoint):
        if time.time()+seconds>=deadline:
            raise TransientCloudUnavailable("Vast API retry deadline reached for "+endpoint)
        time.sleep(max(0.,seconds))
    @staticmethod
    def _status_snapshot(value):
        # Never cache the instance-scoped credential or raw provider account record.
        fields=("id","label","actual_status","intended_status","cur_state","storage_total_cost","storage_cost","gpu_name","dph_total","gpu_util","gpu_ram","gpu_mem_util","duration","start_date","ssh_host","ssh_port")
        if not isinstance(value.get("instances"),list) or value.get("next_token"):return None
        return {"instances":[{k:r[k] for k in fields if k in r} for r in value["instances"]],"next_token":None}
    def request(self,path,method="GET",data=None,key=None,*,cache_status=False):
        import ssl,certifi,re
        secret=key if key else (self.settings.root/"api-key").read_text().strip()
        endpoint=self._endpoint(path,method)
        # Only read-only calls and an explicitly rejected idempotent DELETE can be
        # repeated. Creation is always reconciled by its unique label instead.
        read_only=method=="GET" or (method=="POST" and path=="v0/bundles/")
        retryable=read_only or method=="DELETE"
        identity=hashlib.sha256(endpoint.encode()).hexdigest()
        state_path=self.pacer/(identity+".json")
        deadline=time.time()+self.RETRY_WINDOW
        if self.deadline is not None and method!="DELETE":deadline=min(deadline,self.deadline)
        while True:
            wait=0.
            with (self.pacer/(identity+".lock")).open("a+") as guard:
                fcntl.flock(guard,fcntl.LOCK_EX)
                now=time.time()
                try:state=json.loads(state_path.read_text())
                except (FileNotFoundError,ValueError):state={}
                interval=max(self.STATUS_INTERVAL,float(state.get("interval",self.STATUS_INTERVAL)))
                if cache_status and path=="v1/instances/" and state.get("snapshot") is not None and now-float(state.get("snapshotAt",0))<interval:
                    return state["snapshot"]
                wait=max(0.,float(state.get("next",0))-now)
                if wait==0:
                    if now>=deadline:raise TransientCloudUnavailable("Vast API retry deadline reached for "+endpoint)
                    req=urllib.request.Request(API+path,headers={"Authorization":"Bearer "+secret,"Content-Type":"application/json"},data=json.dumps(data).encode() if data is not None else None,method=method)
                    try:
                        with urllib.request.urlopen(req,context=ssl.create_default_context(cafile=certifi.where()),timeout=min(self.REQUEST_TIMEOUT,max(.1,deadline-now))) as r:value=json.load(r)
                    except urllib.error.HTTPError as e:
                        # The error text for 429 can identify the provider's endpoint
                        # threshold. Never emit raw headers, query strings or credentials.
                        message="Vast API HTTP "+str(e.code)+" for "+endpoint
                        if e.code==429:
                            try:raw=e.read(512).decode("utf-8",errors="replace")
                            except OSError:raw=""
                            threshold=re.search(r"endpoint threshold=([0-9.]+)",raw)
                            if threshold:message+="; provider threshold="+threshold.group(1)
                            interval*=2
                            state={"interval":interval,"next":time.time()+interval}
                            atomic_json(state_path,state)
                            print(message+"; backing off "+str(interval)+" seconds",file=sys.stderr,flush=True)
                            if not retryable:raise ProviderRejected(message,e.code) from None
                            wait=interval
                        elif e.code>=500 and read_only:
                            wait=max(interval,float(state.get("transientWait",interval))*2)
                            atomic_json(state_path,{"interval":interval,"next":time.time()+wait,"transientWait":wait})
                            print(message+"; retrying read in "+str(wait)+" seconds",file=sys.stderr,flush=True)
                        else:
                            atomic_json(state_path,{"interval":interval,"next":time.time()+interval})
                            if method=="PUT" and path.startswith(("v0/asks/","v0/instances/")) and e.code in (400,401,403,404,409,422):
                                try:detail=redacted_provider_error(e.read())
                                except OSError:detail=""
                                if detail:message+="; provider rejection: "+detail
                                raise ProviderRejected(message,e.code) from None
                            raise CloudUnavailable(message) from None
                    except (OSError,ValueError) as error:
                        message="Vast API connection or response failed for "+endpoint+" ("+type(error).__name__+")"
                        if isinstance(error,urllib.error.URLError) and getattr(error,"reason",None) is not None:
                            message+=": "+type(error.reason).__name__
                        if read_only:
                            wait=max(interval,float(state.get("transientWait",interval))*2)
                            atomic_json(state_path,{"interval":interval,"next":time.time()+wait,"transientWait":wait})
                            print(message+"; retrying read in "+str(wait)+" seconds",file=sys.stderr,flush=True)
                        else:
                            atomic_json(state_path,{"interval":interval,"next":time.time()+interval})
                            raise CloudUnavailable(message) from None
                    else:
                        # Keep learned pacing even after a successful retry. A
                        # status snapshot is used only by readiness watchers, not
                        # by billing or authoritative mutation reconciliation.
                        state={"interval":interval,"next":time.time()+interval}
                        if method=="GET" and path=="v1/instances/":
                            snapshot=self._status_snapshot(value)
                            if snapshot is not None:state.update(snapshot=snapshot,snapshotAt=time.time())
                        atomic_json(state_path,state);return value
                fcntl.flock(guard,fcntl.LOCK_UN)
            self._pause(wait,deadline,endpoint)
    def account(self):
        d=self.request("v0/users/current/")
        try:
            credit=float(d["credit"])+min(0.,float(d.get("balance") or 0))
            spent=abs(float(d.get("total_spend") or 0))
            if not math.isfinite(credit) or not math.isfinite(spent):raise ValueError("nonfinite")
        except (KeyError,TypeError,ValueError):
            raise TransientCloudUnavailable("Vast account balance response was incomplete or invalid") from None
        return dict(credit=credit,spent=spent,canPay=bool(d.get("can_pay")))
    def month_spend(self):
        now=datetime.datetime.now(datetime.timezone.utc);start=now.replace(day=1,hour=0,minute=0,second=0,microsecond=0)
        qs=urllib.parse.urlencode(dict(owner="me",sdate=int(start.timestamp()),edate=int(now.timestamp()),inc_charges="true"))
        d=self.request("v0/users/me/invoices?"+qs)
        if not isinstance(d.get("invoices"),list):raise TransientCloudUnavailable("Monthly billing history unavailable")
        rows=sum(max(0.,float(r["amount"])) for r in d["invoices"] if not r.get("is_credit") and r.get("instance_id") is not None)
        return max(rows,float((d.get("current") or {}).get("charges",0) or 0))
    def instances(self,*,fresh=True):
        rows=[];cursor=None
        while True:
            d=self.request("v1/instances/"+("?" + urllib.parse.urlencode({"after_token":cursor}) if cursor else ""),cache_status=not fresh and cursor is None)
            if not isinstance(d.get("instances"),list):raise CloudUnavailable("Cannot reconcile rental instances")
            rows+=d["instances"];cursor=d.get("next_token")
            if not cursor:return rows
    def quotes(self,disk):
        q=dict(num_gpus={"eq":1},gpu_ram={"gte":24000},cuda_max_good={"gte":13.0},verified={"eq":True},rentable={"eq":True},rented={"eq":False},direct_port_count={"gte":1},disk_space={"gte":disk},cpu_ram={"gte":16000},type="on-demand",order=[["dlperf_per_dphtotal","desc"]],limit=20,allocated_storage=disk)
        rows=self.request("v0/bundles/","POST",q).get("offers",[])
        rows=[r for r in rows if r.get("dph_total",0)>0 and r.get("dlperf_per_dphtotal",0)>0 and r.get("duration",0)>0]
        if not rows:raise CloudUnavailable("No compatible verified CUDA GPU available")
        return sorted(rows,key=lambda r:r["dlperf_per_dphtotal"],reverse=True)
    def quote(self,disk):return self.quotes(disk)[0]
    def profile_quotes(self,disk,policy):
        q=dict(num_gpus={"eq":1},gpu_ram={"gte":policy["minGpuRam"]},cuda_max_good={"gte":policy["minCuda"]},verified={"eq":True},rentable={"eq":True},rented={"eq":False},direct_port_count={"gte":1},disk_space={"gte":disk},cpu_ram={"gte":policy["minCpuRam"]},type="on-demand",order=[["dph_total","asc"]],limit=30,allocated_storage=disk)
        if policy.get("gpuNames") is not None:
            names=policy["gpuNames"]
            if not isinstance(names,list) or any(not isinstance(n,str) or not n for n in names):raise ValueError("GPU names must be a list of provider model names")
            if not names:return []
            q["gpu_name"]={"in":names}
        if policy.get("minComputeCap") is not None:q["compute_cap"]={"gte":policy["minComputeCap"]}
        if policy.get("quoteId") is not None:q["id"]={"eq":policy["quoteId"]}
        rows=self.request("v0/bundles/","POST",q).get("offers",[])
        rows=[r for r in rows if r.get("dph_total",0)>0 and r.get("duration",0)>0
                and (policy.get("gpuNames") is None or r.get("gpu_name") in policy["gpuNames"])
                and (policy.get("quoteId") is None or r["id"]==policy["quoteId"])
                and (policy.get("maxRate") is None or float(r["dph_total"])<=float(policy["maxRate"])+1e-9)]
        if policy.get("selection")=="lowest-rate":return sorted((r for r in rows if compatible_quote(r,policy,disk)),key=lambda r:float(r["dph_total"]))
        return rows
    def destroy(self,instance,instance_key=None):
        try:self.request("v0/instances/"+str(instance)+"/","DELETE",key=instance_key)
        except CloudUnavailable:pass
        return not any(x.get("id")==instance for x in self.instances(fresh=True))

def compatible_quote(row,policy,disk):
    """Validate returned hardware and actual all-in price for a live policy selection."""
    try:
        return (int(row["id"])>0 and math.isfinite(float(row["dph_total"])) and float(row["dph_total"])>0
                and float(row["duration"])>0 and float(row["gpu_ram"])>=policy["minGpuRam"]
                and float(row["cuda_max_good"])>=policy["minCuda"] and float(row["cpu_ram"])>=policy["minCpuRam"]
                and float(row["compute_cap"])>=policy.get("minComputeCap",0)
                and (policy.get("gpuNames") is None or row.get("gpu_name") in policy["gpuNames"])
                and float(row["disk_space"])>=disk and int(row["num_gpus"])==1
                and int(row["direct_port_count"])>=1 and row["rentable"] is True and row["rented"] is False)
    except (KeyError,TypeError,ValueError,OverflowError):return False

def monthly_report(client,settings):
    try:
        month=client.month_spend()
        return month,dict(monthlySpendVerifiedAt=time.time(),monthlySpendStale=False,monthlySpendKnown=True)
    except (OSError,ValueError):
        prior=settings.read()
        return float(prior.get("monthlySpend") or 0.),dict(monthlySpendVerifiedAt=prior.get("monthlySpendVerifiedAt"),monthlySpendStale=True,monthlySpendKnown=prior.get("monthlySpend") is not None)

def reconcile_unconfirmed(settings,client,account):
    pending=[]
    for path in lease_paths(settings.data):
        row=json.loads(path.read_text())
        if row.get("state")=="uncertain" and not row.get("id"):pending.append((path,row))
    if not pending:return
    # This list includes provisioned and still-creating contracts. Never
    # clear a live contract. Billing excludes a prior short-lived paid rental;
    # if billing differs, retain the uncertainty for explicit reconciliation.
    live=client.instances(fresh=True)
    labels={row.get("label") for row in live}
    for path,row in pending:
        if row["label"] in labels:
            raise CloudUnavailable("Prior creation now has a provider contract; awaiting its normal teardown")
        if float(account["spent"])>float(row["spendStart"])+1e-9 or float(account["credit"])<float(row["creditStart"])-1e-9:
            raise CloudUnavailable("Prior rental creation remains unconfirmed and billing changed; reconciliation required")
        current=json.loads(path.read_text())
        if current.get("label")!=row["label"] or current.get("state")!="uncertain" or current.get("id"):
            raise CloudUnavailable("Rental receipt changed during reconciliation; refresh before retry")
        current.update(state="released",reconciledAt=time.time(),reconciliation="Owner retry: fresh complete instance list contained no matching contract; billing unchanged; original create response remains unknown")
        atomic_json(path,current)
        # Keep a concise receipt after the released lease is replaced.
        with (path.parent/"vast-create-events.jsonl").open("a") as log:
            log.write(json.dumps({k:current.get(k) for k in ("label","created","state","quoteId","creationError","reconciliation","reconciledAt")})+"\n")

def rebase_checkpoint(source,dest,*,dataset,model,output):
    """Change only machine-specific paths; preserve native weights, iterator, optimizer and metadata."""
    source=Path(source);dest=Path(dest);dest.parent.mkdir(parents=True,exist_ok=True)
    tmp=dest.with_name(dest.name+".stage")
    try:
        with zipfile.ZipFile(source) as old:
            metadata=json.loads(old.read("checkpoint.json"));members=metadata["files"]
            if any(members.get(k) not in old.namelist() for k in ("config","optimizer","iterator","loss","lora_adapter")):raise ValueError("Incomplete native checkpoint")
            if old.testzip() is not None:raise ValueError("Checkpoint CRC failed")
            cfg=json.loads(old.read(members["config"]));manifest=json.loads(old.read("run.json"))
            cfg["data"]=str(dataset);cfg["model_path"]=str(model);cfg["checkpoint"]["output_path"]=str(output)
            manifest["data_root"]=str(dataset);manifest["data_root_relative"]=os.path.relpath(str(dataset),str(dest.parent))
            with zipfile.ZipFile(tmp,"w",zipfile.ZIP_DEFLATED) as new:
                for info in old.infolist():
                    if info.filename==members["config"]:new.writestr(info,json.dumps(cfg,indent=2))
                    elif info.filename=="run.json":new.writestr(info,json.dumps(manifest,indent=2))
                    else:
                        copy=zipfile.ZipInfo(info.filename,info.date_time);copy.compress_type=zipfile.ZIP_STORED
                        with old.open(info) as src,new.open(copy,"w") as dst:shutil.copyfileobj(src,dst,1024*1024)
        os.replace(tmp,dest)
    finally:tmp.unlink(missing_ok=True)

def transfer_bytes(path):
    p=Path(path);return sum(f.stat().st_size for f in p.iterdir() if f.is_file() and f.suffix in (".jpg",".txt"))

def financial_seconds(account,quote,transfer_gb,*,other_rate=0.,other_network=0.):
    allowance=account["credit"]-FLOOR
    network=transfer_gb*max(float(quote.get("inet_up_cost") or 0),float(quote.get("inet_down_cost") or 0))
    # Reserve transfer expense and the complete billing-check retry window.
    rate=float(quote["dph_total"])+other_rate
    seconds=math.floor((allowance-network-other_network)*3600/rate)-int(VAST_BILLING_RESERVE_SECONDS)
    return seconds


def budget_seconds(account,monthly,quote,transfer_gb,*,other_rate=0.,other_network=0.):
    return min(financial_seconds(account,quote,transfer_gb,other_rate=other_rate,other_network=other_network),int(quote["duration"]))

class Lease:
    def __init__(self,settings,path,client=None):
        self.settings=settings;self.path=Path(path);self.client=client or Client(settings)
        self.receipt=self.path/"vast-lease.json";self.stop=threading.Event();self.guardian=None;self.marker=self.path/"vast-budget-stop.json"
    def read(self):
        return json.loads(self.receipt.read_text()) if self.receipt.exists() else None
    def register_receipt(self):
        try:relative=self.receipt.resolve().relative_to(self.settings.data.resolve())
        except ValueError:raise CloudUnavailable("Rental receipt must remain inside owner data")
        index=self.settings.root/"lease-index";index.mkdir(mode=0o700,exist_ok=True)
        entry=index/(hashlib.sha256(str(relative).encode()).hexdigest()+".json")
        if not entry.exists():atomic_json(entry,{"receipt":str(relative)})
    def write(self,row):
        atomic_json(self.receipt,row)
        # Existing legacy receipts remain discoverable even if index storage
        # is temporarily unavailable. New admission registers before spending.
        try:self.register_receipt()
        except (OSError,CloudUnavailable):pass
    def preempt_auxiliary(self,instance,*,resume=False,reserve_bytes=None):
        """Shared primary-priority control, independent of rental purpose."""
        from rental_cpu import Host,primary_preempt
        row=self.read()
        if not row or row.get("state")!="active" or str(row.get("id"))!=str(instance.get("id")) or row.get("label")!=instance.get("label"):
            raise CloudUnavailable("Auxiliary control requires exact active lease identity")
        if reserve_bytes is not None:
            if type(reserve_bytes) is not int or reserve_bytes<0:raise ValueError("Nonnegative primary memory reserve required")
            row["auxPrimaryMemoryReserveBytes"]=reserve_bytes;self.write(row)
        return primary_preempt(self.settings,Host(self.receipt,row,instance),resume=resume)

    def match(self,row,*,fresh=True):return [i for i in self.client.instances(fresh=fresh) if i.get("label")==row["label"]]
    def create(self,job,profile=None):
        # Independent workloads share one serialized financial admission. Only
        # the video render slot is exclusive.
        try:
            with (self.settings.root/"rental-admission.lock").open("a+") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                self.register_receipt()
                return self._create(job,profile)
        except CloudUnavailable:
            fact=shared_stop_fact(self.settings)
            if fact:stop_all_rentals(self.settings,self.client,fact["reason"],balance=fact.get("balance"))
            raise
    def _create(self,job,profile=None):
        if self.read():raise CloudUnavailable("Previous rented instance requires reconciliation")
        if shared_stop_fact(self.settings):raise CloudUnavailable("Vast budget stop is latched; owner must explicitly re-enable rentals after funding")
        purpose="lora" if profile is None or profile.get("trainingDefaults") is True else profile["purpose"]
        # Fail early on unresolved admission/duplicate video slot; refresh
        # again after potentially slow account and offer discovery.
        admission_peers(self.settings,self.receipt,purpose)
        if not (profile or {}).get("independentTarget") and self.settings.read()["target"]!="rented":raise Handoff()
        acct=self.client.account()
        if acct["credit"]<=FLOOR:
            # Admission already serializes with all other creates. Latch the
            # shared stop first; guardians independently sweep the whole cohort.
            latch_stop(self.settings,"Vast balance at or below $1; all rentals stopped",balance=acct["credit"])
            raise CloudUnavailable("Vast balance at or below $1; all rentals stopped")
        if not acct["canPay"]:raise CloudUnavailable("Vast funding unavailable")
        month,month_meta=monthly_report(self.client,self.settings)
        if profile is None or profile.get("trainingDefaults") is True:
            data_bytes=transfer_bytes(self.path/"dataset")
            existing=latest_checkpoint(self.path);parent=self.path/"parent-adapter.safetensors"
            incoming=(existing[1].stat().st_size if existing else parent.stat().st_size if parent.exists() else 0)
            # The tested base/model environment uses ~8 GB downloads; estimate native checkpoint size from measured rank.
            checkpoint_bytes=int(393041548*job["settings"]["rank"]/16)
            remaining=max(1,math.ceil((job["totalSteps"]-(existing[0] if existing else 0))/job["settings"]["checkpointEvery"]))
            network=(8e9+data_bytes+incoming+remaining*checkpoint_bytes)/1e9
            disk=math.ceil((data_bytes+incoming+remaining*checkpoint_bytes)/1e9+35)
        else:
            network,disk=profile["networkGB"],profile["diskGB"]
        policy=(profile or {}).get("quotePolicy")
        quotes=self.client.profile_quotes(disk,policy) if policy else self.client.quotes(disk)
        live_selection=bool(policy and policy.get("selection")=="lowest-rate" and policy.get("quoteId") is None)
        if live_selection:
            # Selection occurs here, after live balance validation and under
            # the same admission lock as the purchase. No stale quote round-trip.
            quotes=sorted((q for q in quotes if compatible_quote(q,policy,disk)),key=lambda q:float(q["dph_total"]))[:1]
            if not quotes:raise CloudUnavailable("No verified compatible GPU offer returned by live selection")
        if not quotes:raise CloudUnavailable("Approved GPU offer is no longer available at its quoted rate; no substitute rented")
        label="room-"+purpose+"-"+job["id"]+"-"+uuid.uuid4().hex[:10]
        row=None
        failed=[]
        for quote in quotes:
            # A peer can finish while account/quote I/O is in progress.
            # Price the actual current cohort, not the earlier snapshot.
            peers=admission_peers(self.settings,self.receipt,purpose)
            signature=peer_budget_signature(peers)
            other_rate=sum(billing_rate(peer) for _,peer in peers)
            other_network=sum(float(peer.get("networkReserve",0)) for _,peer in peers)
            seconds=budget_seconds(acct,month,quote,network,other_rate=other_rate,other_network=other_network)
            if seconds<=0:continue
            if not (profile or {}).get("independentTarget") and self.settings.read()["target"]!="rented":raise Handoff()
            now=time.time();financial_deadline=now+financial_seconds(acct,quote,network,other_rate=other_rate,other_network=other_network)
            session_seconds=(profile or {}).get("sessionSeconds")
            deadline=min(now+seconds,now+session_seconds) if session_seconds is not None else now+seconds
            row=dict(label=label,purpose=purpose,state="creating",id=None,created=now,deadline=deadline,rate=quote["dph_total"],gpu=quote["gpu_name"],quoteId=quote["id"],monthlyStart=month,spendStart=acct["spent"],creditStart=acct["credit"],networkReserve=network*max(float(quote.get("inet_up_cost") or 0),float(quote.get("inet_down_cost") or 0)),month=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m"),controllerPid=os.getpid(),previousRejected=failed[:],**month_meta)
            if live_selection:
                row["quoteDetails"]={k:quote[k] for k in ("gpu_name","gpu_ram","compute_cap","cuda_max_good","cpu_ram","dph_total","inet_up_cost","inet_down_cost","duration","storage_cost","machine_id") if k in quote}
                row["quoteSelection"]="lowest-rate"
            if (profile or {}).get("retainDisk"):
                row.update(retainDisk=True,diskGB=disk,computeState="running",
                           quotedStorageRate=quote.get("storage_total_cost"),quotedStorageCost=quote.get("storage_cost"))
            if profile:
                row["independentTarget"]=bool(profile.get("independentTarget"))
                if profile.get("sessionSeconds") is not None:
                    row["sessionDeadline"]=now+profile["sessionSeconds"]
            if (profile or {}).get("retainDisk"):
                row.update(financialDeadline=financial_deadline)
                row.update(watchdog.initial_fields(row,quote,now))
            if self.stop.is_set() or shared_stop_fact(self.settings):raise CloudUnavailable("Budget guard stopped rental creation")
            if peers:
                # Tighten peer fail-safe timers before spending on a new
                # contract. Existing jobs keep running; only budget deadline
                # is reconciled so the aggregate worst-case stays within cap.
                protect_peers(self.settings,self.client,peers,financial_deadline)
            if peer_budget_signature(admission_peers(self.settings,self.receipt,purpose))!=signature:
                raise RentalBusy("Rental peer cohort changed during budget admission; recalculating")
            self.write(row)
            if self.guardian is None:self.start_guard()

            # A scoped instance-local timer survives disconnection from the Mac.
            onstart='( delay=$(('+str(int(row["deadline"]))+' - $(date +%s))); [ "$delay" -le 0 ] || sleep "$delay"; for n in 1 2 3 4 5; do curl -fsS --max-time 15 -X DELETE -H "Authorization: Bearer $CONTAINER_API_KEY" "https://console.vast.ai/api/v0/instances/$CONTAINER_ID/" >/dev/null 2>&1 && break; sleep 5; done ) </dev/null >/dev/null 2>&1 &'
            if row.get("watchdogVersion")==watchdog.VERSION:onstart=watchdog.onstart(row)
            try:
                if shared_stop_fact(self.settings):
                    row.update(state="released",creationOutcome="not-sent");self.write(row)
                    raise CloudUnavailable("Vast floor stop was recorded; no rental purchase sent")
                response=self.client.request("v0/asks/"+str(quote["id"])+"/","PUT",dict(image=(profile or {}).get("image",IMAGE),disk=disk,label=label,runtype="ssh_direct",cancel_unavail=True,onstart=onstart))
                if response.get("new_contract"):
                    row.update(id=response["new_contract"],state="active",creationOutcome="confirmed")
                elif response.get("success") is False:
                    # Keep a provider error code only; raw response may contain credentials.
                    import re
                    raw=response.get("error_code") or response.get("error") or "rejected"
                    code=raw if isinstance(raw,str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}",raw) else "rejected"
                    raise ProviderRejected("Vast offer rejected: "+code)
                else:row["creationError"]="Vast response did not contain a contract or explicit rejection"
            except ProviderRejected as error:
                row.update(creationError=str(error),creationOutcome="rejected",requestCompletedAt=time.time())
                failed.append(dict(quoteId=quote["id"],status=error.status,error=str(error)))
                self.write(row)
                with (self.path/"vast-create-events.jsonl").open("a") as log:
                    log.write(json.dumps(dict(label=label,quoteId=quote["id"],status=error.status,error=str(error),at=time.time()))+"\n")
                # Offer is definitely unavailable: only then try an already-discovered
                # alternate offer. Never repeat the same mutation or retry rate limits.
                if error.status in (404,409) or (error.status is None and any(word in str(error).lower() for word in ("no_such_ask","unavailable","not_available","offer_not_found","not_rentable"))):
                    continue
                row["state"]="rejected";self.write(row);raise
            except CloudUnavailable as error:
                if row.get("creationOutcome")=="not-sent":raise
                row["creationError"]=str(error)
            # Keep the exact confirmed identity before observing a stop that
            # may have arrived while the provider PUT was in flight.
            if row.get("id"):self.write(row)
            if not row["id"]:
                row.update(state="uncertain",creationOutcome="unconfirmed",requestCompletedAt=time.time());self.write(row)
                found=self.match(row)
                if len(found)==1:row.update(id=found[0]["id"],state="active",creationOutcome="reconciled")
                else:raise CloudUnavailable("Rental creation unconfirmed: "+row.get("creationError","no receipt")+"; no second rental requested")
            self.write(row)
            if self.stop.is_set() or shared_stop_fact(self.settings):raise CloudUnavailable("Budget guard stopped rental creation; confirmed contract will be released")
            return row
        if row:
            row["state"]="rejected";row["previousRejected"]=failed;self.write(row)
            raise CloudUnavailable("All eligible offers rejected: "+(failed[-1]["error"] if failed else "no budget-qualified offer"))
        if peer_budget_signature(admission_peers(self.settings,self.receipt,purpose))!=signature:
            raise RentalBusy("Rental peer cohort changed during pricing; recalculating")
        raise CloudUnavailable("Remaining credit cannot cover safe rental and checkpoint transfer")
    def start_guard(self,*,preserve_marker=False):
        row=self.read();row["controllerPid"]=os.getpid();self.write(row)
        if not preserve_marker:self.marker.unlink(missing_ok=True)
        # Independent process survives worker/service failure; no credential in argv.
        with (self.path/"vast-guardian.log").open("ab") as log:
            self.guardian=subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),"guardian",str(self.settings.data),str(self.path),row["label"]],stdout=log,stderr=log,start_new_session=True)
        def follow():
            while not self.stop.wait(.5):
                if self.marker.exists() or self.guardian.poll() is not None:self.stop.set();return
        threading.Thread(target=follow,daemon=True).start()
    def release(self,*,admission_locked=False):
        row=self.read()
        if not row or row.get("state")=="released":return True
        try:
            self.client.deadline=None # teardown must remain possible after the training budget deadline
            found=self.match(row)
            if not found and row.get("state") in ("creating","uncertain") and not row.get("id") and time.time()<row["deadline"]:
                return False
            for i in found:
                if not self.client.destroy(i["id"]):return False
            # Destroy/verify first, then publish the terminal receipt under
            # admission lock so a new contract cannot price a cohort whose
            # confirmed release changes while its timers are being armed.
            def publish():
                current=self.read()
                if not current or current.get("state")=="released":return True
                if current.get("label")!=row.get("label") or current.get("id")!=row.get("id"):return False
                current["state"]="released";self.write(current);return True
            if admission_locked:return publish()
            with (self.settings.root/"rental-admission.lock").open("a+") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                return publish()
        except Exception:return False
    def finish(self):
        self.stop.set()
        for _ in range(3):
            if self.release():return True
            time.sleep(2)
        return False
    def wait_ready(self,independent=False):
        first=True
        while not self.stop.is_set():
            if not independent and self.settings.read()["target"]=="local":raise Handoff()
            row=self.read();self.client.deadline=row["deadline"]
            found=self.match(row,fresh=first);first=False
            if len(found)!=1:raise CloudUnavailable("Rented instance not available")
            inst=found[0];state=inst.get("actual_status")
            if state in ("exited","unknown","offline"):raise CloudUnavailable("Rented instance "+state)
            if state=="running" and inst.get("ssh_host") and inst.get("ssh_port"):
                return inst
            if time.time()>=row["deadline"]:raise CloudUnavailable("Rental time budget exhausted")
            self.stop.wait(Client.STATUS_INTERVAL)
        raise CloudUnavailable("Rented instance returned to local compute")

def retained_compute_stopped(instance):
    """Vast reports a completed, retained stop as exited/stopped/stopped.
    Never interpret an exited failure or an intended restart as a paused disk."""
    actual=instance.get("actual_status")
    intended=instance.get("intended_status")
    current=instance.get("cur_state")
    if actual=="exited":return intended=="stopped" and current=="stopped"
    return actual=="stopped" and intended in (None,"stopped") and current in (None,"stopped")


def protect_peers(settings,client,peers,deadline):
    instances={r["id"]:r for r in client.instances(fresh=True)}
    # Validate the entire priced cohort before modifying any fail-safe timer.
    # A successful release during provider I/O requires repricing, not keeping
    # its stale rate while quietly skipping the released receipt.
    for receipt,previous in peers:
        current=json.loads(receipt.read_text())
        if peer_liability(receipt,current)!=peer_liability(receipt,previous):
            raise RentalBusy("Peer rental receipt changed during budget admission; recalculating")
        if current["id"] not in instances:raise RentalBusy("Cannot confirm peer rental")
    for receipt,previous in peers:
        current=json.loads(receipt.read_text())
        if peer_liability(receipt,current)!=peer_liability(receipt,previous):
            raise RentalBusy("Peer rental receipt changed during budget admission; recalculating")
        limit=min(float(current["deadline"]),float(deadline))
        if limit>=float(current["deadline"]):continue
        instance=instances.get(current["id"])
        if not instance:raise RentalBusy("Cannot confirm peer rental")
        if current.get("computeState")=="stopped" and instance and retained_compute_stopped(instance):
            # A retained disk has no live SSH endpoint. Its local guardian
            # remains responsible for the storage bill; arm the revised
            # remote fail-safe when that same contract resumes.
            current["deadline"]=limit;current["parallelBudgetProtectedAt"]=time.time()
            atomic_json(receipt,current);continue
        if current.get("watchdogVersion")==watchdog.VERSION:
            renewable_watchdog_update(Lease(settings,receipt.parent,client),instance,limit)
        else:arm_instance_cutoff(settings,instance,limit)
        current=json.loads(receipt.read_text())
        if peer_liability(receipt,current)!=peer_liability(receipt,previous):
            raise RentalBusy("Peer rental changed while protecting cutoff; recalculating")
        current["deadline"]=min(float(current["deadline"]),limit);current["parallelBudgetProtectedAt"]=time.time()
        atomic_json(receipt,current)

def renewable_watchdog_update(lease,instance,new_deadline):
    """Caller serializes with rental admission. Persist mutation intent, then
    reconcile exact remote state before any retry. Never renew terminal state."""
    row=lease.read()
    if row.get("watchdogVersion")!=watchdog.VERSION or row.get("id")!=instance.get("id") or row.get("state")!="active":
        raise CloudUnavailable("Not the active renewable watchdog contract")
    if shared_stop_fact(lease.settings) or lease.marker.exists():raise CloudUnavailable("Shared budget stop already recorded")
    ssh=ssh_args(instance,lease.settings)
    try:actual=watchdog.parse_status(run_ssh(ssh,watchdog.status_command(row)),row)
    except (ValueError,OSError,subprocess.SubprocessError) as error:raise CloudUnavailable("Cannot authenticate renewable watchdog state") from error
    if not isinstance(actual,dict):raise CloudUnavailable("Renewable watchdog not ready: "+actual)
    pending=row.get("watchdogPending")
    expected=dict(generation=row["watchdogGeneration"],deadline=row["watchdogDeadline"])
    if pending and actual==pending:
        row.update(watchdogGeneration=actual["generation"],watchdogDeadline=actual["deadline"])
        row.pop("watchdogPending",None);lease.write(row);pending=None;expected=actual
    if actual!=expected:raise CloudUnavailable("Renewable watchdog state differs from durable receipt")
    target=min(int(new_deadline),row["watchdogCeiling"])
    if target<=time.time() or target>row["watchdogCeiling"]:raise CloudUnavailable("Financial watchdog deadline already due")
    if target==actual["deadline"]:
        row.update(deadline=float(target));row.pop("watchdogPending",None);lease.write(row);return row
    if pending and pending["deadline"]!=target:
        # The previous PUT-like SSH mutation was not applied; it is safe to
        # supersede only after exact authenticated remote state comparison.
        pending=None
    req=pending or watchdog.desired(row,target)
    row["watchdogPending"]=req;lease.write(row)
    if shared_stop_fact(lease.settings) or lease.marker.exists():raise CloudUnavailable("Shared budget stop already recorded")
    answer=run_ssh(ssh,watchdog.update_command(row,req)).decode().strip()
    if answer!=f"updated {req['generation']} {req['deadline']}":raise CloudUnavailable("Renewable watchdog update not confirmed")
    row=lease.read()
    if row.get("state")!="active" or row.get("id")!=instance["id"]:raise CloudUnavailable("Rental changed during watchdog update")
    row.update(watchdogGeneration=req["generation"],watchdogDeadline=req["deadline"],deadline=float(req["deadline"]),
               watchdogVerifiedAt=time.time())
    row.pop("watchdogPending",None);lease.write(row);return row


def renewable_forecast(settings,row,credit,verified_at):
    current=combined_budget(settings,row,{})
    # Balance observation ages during admission serialization. Apply known
    # aggregate-rate spend before deriving the next safe expiry.
    now=time.time();rate=current["rate"];net=current["networkReserve"]
    remaining=credit-max(0.,now-verified_at)*rate/3600
    raw=watchdog.financial_forecast(remaining,rate,net,now,FLOOR,VAST_BILLING_RESERVE_SECONDS)
    effective=min(float(row["providerDeadline"]),float(row.get("sessionDeadline",row["providerDeadline"])),raw)
    return raw,effective


def renewable_financial_limit(settings,row,credit,verified_at):
    return renewable_forecast(settings,row,credit,verified_at)[1]


def reconcile_renewable_financial_deadline(lease,credit,verified_at):
    """Renew only from an actual verified balance; a stopped disk is still
    guarded locally, with its last physical remote deadline retained separately."""
    with (lease.settings.root/"rental-admission.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        row=lease.read()
        if not row or row.get("watchdogVersion")!=watchdog.VERSION or row.get("state")!="active" or shared_stop_fact(lease.settings):return
        raw,limit=renewable_forecast(lease.settings,row,credit,verified_at)
        if limit<=time.time():return # existing hard floor/reserve path owns teardown
        # Renew on material change using the EXISTING billing reserve window,
        # not every 10-second balance read; tightening always takes precedence.
        if not row.get("watchdogPending") and row["deadline"]<=limit<=row["deadline"]+VAST_BILLING_RESERVE_SECONDS:return
        if row.get("computeState")=="stopped":
            # No SSH to a stopped container. Keep the remote installed expiry
            # separately; resume is never sent if it has already expired.
            row.update(deadline=limit,financialDeadline=raw if math.isfinite(raw) else None,financialVerifiedAt=verified_at);lease.write(row);return
        if row.get("computeState")!="running":return
        session_file=lease.path/"session.json"
        if not session_file.exists():return
        session=json.loads(session_file.read_text());conn=session.get("connection")
        if session.get("instanceId")!=row["id"] or not conn:return
        instance=dict(conn,id=row["id"])
        updated=renewable_watchdog_update(lease,instance,limit)
        updated.update(financialVerifiedAt=verified_at,financialDeadline=raw if math.isfinite(raw) else None);lease.write(updated)


def arm_instance_cutoff(settings,instance,limit):
    if not instance.get("ssh_host") or not instance.get("ssh_port"):raise RentalBusy("Cannot confirm peer budget timer")
    # The instance-local scoped key is never copied to the Mac or logged.
    expiry=int(limit)
    shell='delay=$(( '+str(expiry)+' - $(date +%s) )); [ "$delay" -le 0 ] || sleep "$delay"; for n in 1 2 3 4 5; do curl -fsS --max-time 15 -X DELETE -H "Authorization: Bearer $CONTAINER_API_KEY" "https://console.vast.ai/api/v0/instances/$CONTAINER_ID/" >/dev/null 2>&1 && break; sleep 5; done'
    import shlex
    command="CONTAINER_ID="+shlex.quote(str(instance["id"]))+"; if [ -z \"$CONTAINER_API_KEY\" ]; then CONTAINER_API_KEY=$(tr '\\000' '\\n' </proc/1/environ | sed -n 's/^CONTAINER_API_KEY=//p' | head -n1); fi; export CONTAINER_ID CONTAINER_API_KEY; test -n \"$CONTAINER_API_KEY\" && (nohup sh -c "+shlex.quote(shell)+" </dev/null >/dev/null 2>&1 & echo armed)"
    if run_ssh(ssh_args(instance,settings),command).strip()!=b"armed":
        raise CloudUnavailable("Could not arm combined budget cutoff on the existing rental")


def ssh_args(inst,settings):
    key=Path.home()/".ssh/id_ed25519_vast_room";hosts=Path.home()/".ssh/known_hosts_vast_room"
    return ["/usr/bin/ssh","-i",str(key),"-o","IdentitiesOnly=yes","-o","BatchMode=yes","-o","StrictHostKeyChecking=accept-new","-o","UserKnownHostsFile="+str(hosts),"-o","ConnectTimeout=12","-p",str(inst["ssh_port"]),"root@"+inst["ssh_host"]]

def run_ssh(ssh,command,*,data=None,timeout=30):
    r=subprocess.run(ssh+[command],input=data,capture_output=True,timeout=timeout)
    if r.returncode:raise CloudUnavailable("Rented GPU SSH command failed: "+r.stderr.decode(errors="replace")[-300:])
    return r.stdout

def build_training_bundle(path,remote,archive,check,runtime_policy=None):
    """Package the immutable job once, with no unrelated files or credentials."""
    import re
    path=Path(path);archive=Path(archive)
    files=[]
    for f in sorted((path/"dataset").iterdir()):
        if f.is_file() and f.suffix in (".jpg",".txt"):
            if not re.fullmatch(r"[a-f0-9]{32}_\d+\.(jpg|txt)",f.name):raise ValueError("Invalid dataset file")
            files.append((f,"dataset/"+f.name))
    checkpoint=latest_checkpoint(path)
    model=remote+"/model"
    cfg=json.loads((path/"train.json").read_text());cfg.update(data=remote+"/dataset",model_path=model);cfg["checkpoint"]["output_path"]=remote+"/output"
    with tempfile.TemporaryDirectory(dir=path) as tmp:
        tmp=Path(tmp);(tmp/"train.json").write_text(json.dumps(cfg))
        (tmp/"runtime-policy.json").write_text(json.dumps(runtime_policy or {}))
        entries=files+[(tmp/"train.json","train.json"),(tmp/"runtime-policy.json","runtime-policy.json")]
        if (path/"parent-adapter.safetensors").is_file():entries.append((path/"parent-adapter.safetensors","parent-adapter.safetensors"))
        if checkpoint:
            f=tmp/"resume.zip";rebase_checkpoint(checkpoint[1],f,dataset=remote+"/dataset",model=model,output=remote+"/output");entries.append((f,"resume.zip"))
        for name in ("mflux_checkpoint_runner.py","mflux_cuda_runtime.py","mflux_training_runtime.py","mflux_warm_start.py","mflux_jobs.py","vast_bootstrap.sh"):
            entries.append((Path(__file__).with_name(name),"bootstrap.sh" if name=="vast_bootstrap.sh" else name))
        with tarfile.open(archive,"w") as bundle:
            for file,name in entries:
                check()
                bundle.add(file,arcname=name,recursive=False)
    with archive.open("rb") as stream:
        digest=hashlib.file_digest(stream,"sha256").hexdigest()
    return len(files),archive.stat().st_size,digest

def upload_training_bundle(ssh,archive,remote,lease,check,progress,digest):
    """Use one SSH channel for all files; verify every byte before extraction."""
    import shlex
    archive=Path(archive);total=archive.stat().st_size
    directory=shlex.quote(remote);part=shlex.quote(remote+"/training-bundle.tar.part")
    # A receipt is published only following complete hash verification and extraction.
    command=("cat > "+part+" && actual=$(sha256sum < "+part+") && test \"${actual%% *}\" = "+shlex.quote(digest)+
             " && tar -xf "+part+" -C "+directory+" && rm -f "+part)
    with archive.open("rb",buffering=0) as stream:
        child=subprocess.Popen(ssh+[command],stdin=stream,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        last=-1
        try:
            while child.poll() is None:
                check()
                if lease.stop.wait(.5):raise CloudUnavailable("Rental ended during bundled transfer")
                sent=min(total,stream.tell())
                if sent!=last:
                    progress(sent,total,False);last=sent
            _,error=child.communicate()
            if child.returncode:raise CloudUnavailable("Rented GPU bundle transfer or verification failed: "+error.decode(errors="replace")[-250:])
        finally:
            if child.poll() is None:child.terminate();child.wait()
    progress(total,total,True)


class NativeTrainerFailed(CloudUnavailable):
    pass


def retry_training_ssh(ssh,command,lease):
    """A temporary connection loss cannot discard paid checkpoint work."""
    while not lease.stop.is_set():
        try:return run_ssh(ssh,command)
        except (CloudUnavailable,OSError,subprocess.TimeoutExpired):lease.stop.wait(2)
    raise CloudUnavailable("Rental ended at its guardian while awaiting checkpoint connection")


def fetch_checkpoint(ssh,remote,dest,lease):
    """Transfer an immutable native ZIP with durable resumable bytes and SHA."""
    import shlex
    dest=Path(dest);dest.parent.mkdir(exist_ok=True,parents=True)
    tmp=dest.with_suffix(".partial");meta=dest.with_suffix(".partial.json")
    quoted=shlex.quote(remote)
    raw=retry_training_ssh(ssh,"if test -f "+quoted+"; then stat -c %s "+quoted+"; sha256sum < "+quoted+"; else echo MISSING; fi",lease)
    if raw.strip()==b"MISSING":raise ValueError("Remote native checkpoint file is missing")
    rows=raw.decode().splitlines()
    if len(rows)!=2:raise ValueError("Invalid remote checkpoint metadata")
    total=int(rows[0]);digest=rows[1].split()[0]
    if total<=0 or not __import__('re').fullmatch(r"[0-9a-f]{64}",digest):raise ValueError("Invalid remote checkpoint identity")
    record=dict(file=remote,bytes=total,sha256=digest)
    previous=json.loads(meta.read_text()) if meta.is_file() else None
    if previous!=record or (tmp.exists() and tmp.stat().st_size>total):tmp.unlink(missing_ok=True)
    atomic_json(meta,record)
    while not lease.stop.is_set():
        offset=tmp.stat().st_size if tmp.exists() else 0
        if offset==total:break
        if shutil.disk_usage(tmp.parent).free<total-offset:raise OSError("Not enough Mac disk space to receive native checkpoint")
        with tmp.open("ab") as f:
            child=subprocess.Popen(ssh+["tail -c +"+str(offset+1)+" "+quoted],stdout=f,stderr=subprocess.DEVNULL)
            while child.poll() is None:
                if lease.stop.wait(.5):
                    child.terminate();child.wait();raise CloudUnavailable("Rental ended during checkpoint transfer; partial bytes retained")
        if tmp.stat().st_size>total:raise ValueError("Remote checkpoint changed during transfer")
        if child.returncode or tmp.stat().st_size<total:lease.stop.wait(2)
    if not tmp.is_file() or tmp.stat().st_size!=total:raise CloudUnavailable("Rental ended during checkpoint transfer; partial bytes retained")
    with tmp.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest()!=digest:raise ValueError("Transferred checkpoint SHA256 failed")
    with zipfile.ZipFile(tmp) as z:
        if z.testzip() is not None:raise ValueError("Transferred checkpoint CRC failed")
    os.replace(tmp,dest);meta.unlink(missing_ok=True)


def store_remote_checkpoint(jobs,key,path,ssh,rp,step,lease):
    """A native checkpoint is admitted only after transfer and exact validation."""
    target=path/"output-cloud"/"checkpoints"/f"{step:07d}_checkpoint.zip"
    original=path/f"remote-checkpoint-{step:07d}.zip"
    fetch_checkpoint(ssh,rp,original,lease)
    local=json.loads((path/"train.json").read_text())
    incoming=target.with_name(target.stem+".incoming.zip")
    try:
        with zipfile.ZipFile(original) as z:
            checkpoint_meta=json.loads(z.read("checkpoint.json"));actual=json.loads(z.read(checkpoint_meta["files"]["config"]))
            for k in ("model","quantize","max_resolution","training_loop","optimizer","lora_layers"):
                if actual.get(k)!=local.get(k):raise ValueError("Remote checkpoint differs from frozen training configuration: "+k)
        rebase_checkpoint(original,incoming,dataset=local["data"],model=local["model_path"],output=local["checkpoint"]["output_path"])
        if not resume_checkpoint_valid((step,incoming,None),path):raise ValueError("Mac cannot validate transferred checkpoint")
        os.replace(incoming,target)
    finally:incoming.unlink(missing_ok=True)
    original.unlink(missing_ok=True)
    jobs.change(key,stepsCompleted=step)


def terminal_checkpoint_candidates(ssh,remote,lease,after,total):
    """Recover a complete ZIP if the native process died before receipt append."""
    import re,shlex
    raw=retry_training_ssh(ssh,"for f in "+shlex.quote(remote)+"/output*/checkpoints/*_checkpoint.zip; do test ! -f \"$f\" || printf '%s\\n' \"$f\"; done",lease)
    result=[]
    for name in raw.decode(errors="replace").splitlines():
        m=re.fullmatch(re.escape(remote)+r"/output[^/]*/checkpoints/(\d+)_checkpoint.zip",name)
        if m and after<int(m[1])<=total:result.append((int(m[1]),name))
    return sorted(result,reverse=True)

def restart_training_runtime(ssh,remote,checkpoint,policy):
    """Restart only the native trainer on its existing verified lease."""
    import re,shlex
    from mflux_training_runtime import validate_policy
    if not re.fullmatch(re.escape(remote)+r"/output[^/]*/checkpoints/\d+_checkpoint.zip",checkpoint):
        raise ValueError("Unexpected remote checkpoint path")
    policy=validate_policy(policy)
    # No bootstrap, package/model download, checkpoint copy or lease creation.
    command='export HF_HOME="$PWD/hf"; export PATH="$HOME/.local/bin:$PATH"; env/bin/python mflux_checkpoint_runner.py --root "$PWD" --resume '+shlex.quote(checkpoint)+' --cache-root "$PWD/encoded-cache-v1" --runtime-policy "$PWD/runtime-policy.json"; rc=$?; echo "$rc" > done'
    receipt=run_ssh(ssh,"cd "+shlex.quote(remote)+" && test -f mflux_training_runtime.py && test -f "+shlex.quote(checkpoint)+" && test -f done && cat > runtime-policy.json.tmp && mv runtime-policy.json.tmp runtime-policy.json && rm -f yield done && (nohup sh -c "+shlex.quote(command)+" >> run.log 2>&1 </dev/null &) && echo restarted",data=json.dumps(policy).encode())
    if receipt.strip()!=b"restarted":raise CloudUnavailable("Native trainer restart was not confirmed")

def training_rental_profile(job):
    """Optional owner selection overlays, never replaces, native training sizing."""
    selection=job.get("rentalProfile") or {}
    independent=job.get("preferredBackend")=="rented"
    if not selection and not independent:return None
    profile={"trainingDefaults":True}
    if independent:
        profile["independentTarget"]=True
    if selection.get("gpuName"):
        profile["quotePolicy"]={"gpuNames":[selection["gpuName"]],"minGpuRam":24000,"minCuda":13.0,"minCpuRam":16000,"selection":"lowest-rate"}
    return profile


def guarded_remote(jobs,job):
    """Execute the exact frozen training job on a rentable GPU; return at a native boundary."""
    from mflux_jobs import training_backend
    settings=Settings(jobs.data);path=jobs.folder(job["id"]);lease=Lease(settings,path);key=job["id"];inst=None
    def requested_backend(live=None):
        return training_backend(live if live is not None else jobs.read(key),settings.read()["target"])
    try:
        row=lease.read()
        if row and row.get("state")=="released":lease.receipt.unlink();row=None
        if row:
            # Reconcile a surviving rental, never create a second paid instance.
            if not row.get("id") or len(lease.match(row))!=1:raise CloudUnavailable("Previous rental receipt cannot be reconciled")
        else:
            jobs.change(key,status="waiting",executionBackend="rented",stage="Selecting budget-qualified rented GPU")
            while row is None:
                if jobs.read(key).get("stopRequested"):raise Stopped()
                if requested_backend()=="local":raise Handoff()
                try:
                    profile=training_rental_profile(jobs.read(key))
                    row=lease.create(job,profile) if profile else lease.create(job)
                except RentalBusy as error:
                    # A priced peer may be temporarily absent from the provider
                    # snapshot. No create PUT has been sent for this attempt.
                    detail=str(error)
                    stage=("Waiting to confirm an existing rental’s budget; no new rental started"
                           if detail in ("Cannot confirm peer rental","Cannot confirm peer budget timer")
                           else "Waiting for rental admission; no new rental started")
                    jobs.change(key,status="waiting",executionBackend="rented",stage=stage,
                                lastRentalAdmissionWait=dict(reason=detail,at=time.time(),newRentalStarted=False))
                    lease.stop.wait(5)
        if lease.guardian is None:lease.start_guard()
        inst=lease.wait_ready(independent=True) if jobs.read(key).get("preferredBackend")=="rented" else lease.wait_ready();ssh=ssh_args(inst,settings)
        jobs.change(key,status="running",executionBackend="rented",stage="Rented GPU: "+row["gpu"]+" · preparing training")
        remote=REMOTE+"/"+key
        while not lease.stop.is_set():
            if requested_backend()=="local":raise Handoff()
            if jobs.read(key).get("stopRequested"):raise Stopped()
            try:run_ssh(ssh,"mkdir -p "+remote+"/dataset "+remote+"/output");break
            except (CloudUnavailable,subprocess.TimeoutExpired):lease.stop.wait(2)
        else:raise CloudUnavailable("Rented GPU ended before SSH became ready")
        started=run_ssh(ssh,"test -f "+remote+"/launch.lock && echo yes || true").strip()==b"yes"
        applied_policy=dict(jobs.read(key).get("cudaRuntime") or {});runtime_supported=True
        if not started:
            def check_transfer():
                if jobs.read(key).get("stopRequested"):raise Stopped()
                if requested_backend()=="local":raise Handoff()
                if lease.stop.is_set():raise CloudUnavailable("Rental ended during preparation")
            with tempfile.TemporaryDirectory(dir=path) as tmp:
                archive=Path(tmp)/"training-bundle.tar"
                count,total,digest=build_training_bundle(path,remote,archive,check_transfer,runtime_policy=applied_policy)
                def progress(sent,total,verified):
                    phase="Transfer verified; starting setup" if verified else "Uploading training bundle: "+str(round(sent*100/total,1))+"% ("+str(round(sent/1048576,1))+"/"+str(round(total/1048576,1))+" MiB)"
                    jobs.change(key,stage=phase,transport=dict(files=count,bytesSent=sent,bytesTotal=total,verified=verified))
                progress(0,total,False)
                upload_training_bundle(ssh,archive,remote,lease,check_transfer,progress,digest)
            if requested_backend()=="local":raise Handoff()
            if jobs.read(key).get("stopRequested"):raise Stopped()
            run_ssh(ssh,"cd "+remote+" && (set -C; : > launch.lock) && (nohup bash bootstrap.sh > run.log 2>&1 </dev/null &); echo started")
        else:
            runtime_receipt=run_ssh(ssh,"cd "+remote+" && if [ -f mflux_training_runtime.py ]; then cat runtime-policy.json; else echo legacy; fi").strip()
            runtime_supported=runtime_receipt!=b"legacy"
            applied_policy=json.loads(runtime_receipt) if runtime_supported else {}
        release_applied=(jobs.read(key).get("trainingTelemetry") or {}).get("runtimeRelease") if started else None
        jobs.change(key,cudaRuntimeApplied=applied_policy)
        def request_boundary():
            while not lease.stop.wait(.5):
                if jobs.read(key).get("stopRequested") or requested_backend()=="local":
                    try:run_ssh(ssh,"touch "+remote+"/yield");return
                    except Exception:pass
        threading.Thread(target=request_boundary,daemon=True).start()
        last_step=latest_checkpoint(path)[0] if latest_checkpoint(path) else -1
        requested=False;runtime_yield=False;last_remote_checkpoint=None;verified_remote=set()
        while not lease.stop.is_set():
            live=jobs.read(key)
            want_stop=live.get("stopRequested") or requested_backend(live)=="local"
            if want_stop and not requested:
                run_ssh(ssh,"touch "+remote+"/yield");requested=True
                jobs.change(key,stage="Rented GPU yielding at next saved checkpoint")
            release_request=live.get("cudaRuntimeRelease") or {}
            release_pending=release_request.get("leaseId")==row.get("id") and release_request.get("release")!=release_applied
            if runtime_supported and not want_stop and (dict(live.get("cudaRuntime") or {})!=applied_policy or release_pending) and not runtime_yield:
                run_ssh(ssh,"touch "+remote+"/yield");runtime_yield=True
                jobs.change(key,stage="Applying CUDA runtime policy at next saved checkpoint")
            raw=retry_training_ssh(ssh,"cd "+remote+" && (tail -c 50000 run.log 2>/dev/null || true); printf '\\nROOM_RECEIPTS\\n'; (cat receipts.jsonl 2>/dev/null || true); printf '\\nROOM_EXIT\\n'; (cat done 2>/dev/null || true)",lease)
            log,receipts=raw.rsplit(b"\nROOM_RECEIPTS\n",1);receipts,exit_code=receipts.rsplit(b"\nROOM_EXIT\n",1)
            # Show actual native progress without treating it as a saved checkpoint.
            (path/"remote-run.log").write_bytes(log)
            import re
            telemetry=re.findall(rb"ROOM_TRAINING_TELEMETRY ([^\r\n]+)",log)
            if telemetry:
                try:jobs.change(key,trainingTelemetry=json.loads(telemetry[-1]),trainingTelemetryLeaseId=row.get("id"))
                except (ValueError,TypeError):pass
            progress=[int(n) for n,t in re.findall(rb"(\d+)\s*/\s*(\d+)\s*\[",log) if int(t)==job["totalSteps"]]
            if progress:jobs.change(key,remoteStepsCompleted=max(progress))
            for line in receipts.splitlines():
                r=json.loads(line);step=int(r["step"])
                rp=r["file"]
                matched=re.fullmatch(re.escape(remote)+r"/output[^/]*/checkpoints/(\d+)_checkpoint.zip",rp)
                if not matched or int(matched[1])!=step or not 0<=step<=job["totalSteps"]:raise ValueError("Unexpected remote checkpoint identity")
                if step<last_step or (step,rp) in verified_remote:continue
                store_remote_checkpoint(jobs,key,path,ssh,rp,step,lease)
                verified_remote.add((step,rp))
                last_step=step;last_remote_checkpoint=rp
            if exit_code.strip():
                code=int(exit_code.strip())
                if code not in (0,75) or (code==0 and last_step<job["totalSteps"]):
                    detail=log.decode(errors="replace").splitlines()
                    failure=next((line.strip() for line in reversed(detail) if re.match(r"^[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception): ",line.strip())), "")
                    if code!=0:jobs.change(key,remoteTrainingFailure=dict(leaseId=row.get("id"),exitCode=code,savedStep=last_step,attemptedStep=max(progress or [0]),reason=failure))
                    recovery=[]
                    for step,rp in terminal_checkpoint_candidates(ssh,remote,lease,last_step,job["totalSteps"]):
                        try:store_remote_checkpoint(jobs,key,path,ssh,rp,step,lease)
                        except (ValueError,KeyError,OSError,zipfile.BadZipFile) as error:
                            recovery.append(dict(step=step,errorType=type(error).__name__,reason=str(error)))
                            continue
                        last_step=step;last_remote_checkpoint=rp
                        recovery.append(dict(step=step,verified=True));break
                    if recovery:jobs.change(key,remoteCheckpointRecovery=recovery)
                    if code!=0:jobs.change(key,remoteTrainingFailure=dict(leaseId=row.get("id"),exitCode=code,savedStep=last_step,attemptedStep=max(progress or [0]),reason=failure))
                if last_step>=job["totalSteps"]:
                    steps=export_adapter(path,job["totalSteps"]);jobs.change(key,status="complete",stage="Final rented-GPU adapter saved on Mac",stepsCompleted=steps);return
                if code==75 and runtime_yield and not requested:
                    live=jobs.read(key)
                    if live.get("stopRequested"):raise Stopped()
                    if requested_backend()=="local":raise Handoff()
                    if not last_remote_checkpoint:raise CloudUnavailable("Runtime change lacks a verified native checkpoint")
                    desired_policy=dict(live.get("cudaRuntime") or {})
                    restart_training_runtime(ssh,remote,last_remote_checkpoint,desired_policy)
                    applied_policy=desired_policy;runtime_yield=False
                    applied_release=live.get("cudaRuntimeRelease") or {}
                    if applied_release.get("leaseId")==row.get("id"):release_applied=applied_release.get("release")
                    jobs.change(key,cudaRuntimeApplied=applied_policy,stage="Resumed same rented GPU at verified checkpoint")
                    continue
                if code==75:
                    if jobs.read(key).get("stopRequested"):raise Stopped()
                    raise Handoff()
                failure=jobs.read(key).get("remoteTrainingFailure") or {}
                raise NativeTrainerFailed("Rented GPU trainer exited with code "+str(code)+((": "+failure["reason"]) if failure.get("reason") else ""))
            lease.stop.wait(2)
        raise CloudUnavailable("Rented training stopped at budget guard")
    finally:
        if not lease.finish():jobs.change(key,rentalTeardownPending=True)

def shared_stop_fact(settings):
    file=settings.root/"budget-stop.json"
    return json.loads(file.read_text()) if file.is_file() else None

def latch_stop(settings,reason,*,balance=None):
    with (settings.root/"budget-stop.lock").open("a+") as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        fact=shared_stop_fact(settings)
        if not fact:
            fact=dict(eventId=uuid.uuid4().hex,reason=reason,at=time.time(),balance=balance,releaseStatus="pending")
            atomic_json(settings.root/"budget-stop.json",fact)
            settings.update(target="local",reason=reason,budgetStoppedAt=fact["at"],budgetStopReason=reason)
        for receipt in lease_paths(settings.data):
            row=json.loads(receipt.read_text())
            if row.get("state")!="released":
                atomic_json(receipt.parent/"vast-budget-stop.json",fact)
        return fact

def stop_all_rentals(settings,client,reason,*,balance=None):
    fact=latch_stop(settings,reason,balance=balance)
    # Serialize whole-cohort destruction with admission; the latch already
    # prevents another purchase while release is in progress.
    with (settings.root/"rental-admission.lock").open("a+") as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        states=[]
        for receipt in lease_paths(settings.data):
            row=json.loads(receipt.read_text())
            if row.get("state")!="released":
                Lease(settings,receipt.parent,client).release(admission_locked=True)
            current=json.loads(receipt.read_text())
            states.append(dict(label=current["label"],state=current.get("state")))
        with (settings.root/"budget-stop.lock").open("a+") as guard:
            fcntl.flock(guard,fcntl.LOCK_EX)
            current=shared_stop_fact(settings)
            if current and current["eventId"]==fact["eventId"]:
                current.update(releaseStatus="released" if all(x["state"]=="released" for x in states) else "pending",leases=states,lastSweepAt=time.time())
                atomic_json(settings.root/"budget-stop.json",current);fact=current
    return fact

def billing_rate(row):
    # The provider confirms that compute is released before using the
    # storage-only hourly figure. Unknown stopped pricing is not free.
    original=max(0.,float(row.get("rate",0) or 0))
    if row.get("computeState")=="stopped" and row.get("storageHourly") is not None:
        value=float(row["storageHourly"])
        if math.isfinite(value) and value>=0:return value
    return max(original,float(row.get("storageEstimate",0) or 0))


def combined_budget(settings,row,verified):
    peers=[row];label=row["label"]
    for path in lease_paths(settings.data):
        other=json.loads(path.read_text())
        if other.get("label")!=label and other.get("state") in ("active","creating","uncertain"):
            peers.append(other)
    rate=sum(billing_rate(p) for p in peers)
    network=sum(max(0.,float(p.get("networkReserve",0) or 0)) for p in peers)
    rate=max(rate,verified.get("peakRate",0.));network=max(network,verified.get("peakNetwork",0.))
    verified.update(peakRate=rate,peakNetwork=network)
    return dict(row,rate=rate,networkReserve=network)

def estimated_budget(row,verified,now):
    """A last verified balance plus known time-based spend; keep transfer reserve."""
    elapsed=max(0.,now-verified["at"])
    rate=max(0.,float(row.get("rate",0) or 0))
    compute=elapsed*rate/3600
    network=max(0.,float(row.get("networkReserve",0) or 0))
    reserve=network+rate*VAST_BILLING_RESERVE_SECONDS/3600
    return dict(credit=verified["credit"]-compute,monthlySpend=verified["monthly"]+compute,
                estimatedCompute=compute,reserved=reserve,
                safe=(verified["credit"]-compute-reserve>FLOOR and now<row["deadline"]))

def lease_expiry_reason(row):
    explicit=row.get("sessionDeadline")
    provider=row.get("providerDeadline")
    if explicit is not None and explicit<=row["deadline"]+1e-6:return "Approved rented session ended"
    if provider is not None and int(provider)<=row["deadline"]+1:return "Vast provider contract reached its own expiry"
    return None


def guardian(data,path,label):
    settings=Settings(data);lease=Lease(settings,path);row=lease.read()
    if not row or row["label"]!=label:return
    verified=dict(at=row.get("created",time.time()),credit=float(row.get("creditStart",settings.read().get("credit") or FLOOR)),monthly=float(row["monthlyStart"]))
    reason=None;delayed=False;shared=False;planned=False
    while not reason:
        row=lease.read()
        if not row or row["label"]!=label or row.get("state")=="released":return
        stop_fact=shared_stop_fact(settings)
        if stop_fact:
            reason=stop_fact["reason"];shared=True;break
        try:os.kill(int(row["controllerPid"]),0)
        except OSError:
            reason="Vast controller no longer running; releasing rental";break
        now=time.time()
        if now>=row["deadline"]:
            planned_reason=lease_expiry_reason(row)
            planned=bool(planned_reason)
            reason=planned_reason or "Vast reserved rental cost exhausted; stopping rented activity"
            shared=not planned;break
        # Use the last verified balance as the anchor for a conservative local
        # clock/rate estimate. During a temporary billing outage, it is the
        # budget forecast, not the network error, that governs teardown.
        budget_row=combined_budget(settings,row,verified)
        estimate=estimated_budget(budget_row,verified,now)
        if delayed and not estimate["safe"]:
            reason="Estimated Vast spend approaching balance floor; stopping rented activity";shared=True;break
        lease.client.deadline=row["deadline"]
        rate=max(0.,float(budget_row.get("rate",0) or 0))
        if rate>0:
            available=verified["credit"]-FLOOR-estimate["reserved"]
            lease.client.deadline=min(row["deadline"],verified["at"]+max(0.,available)*3600/rate)
        try:
            acct=lease.client.account()
            if acct["credit"]<=FLOOR:
                verified.update(at=time.time(),credit=acct["credit"])
                reason="Vast balance at or below $1; all rentals stopped";shared=True
                latch_stop(settings,reason,balance=acct["credit"])
                settings.update(credit=acct["credit"],billingVerifiedAt=verified["at"])
                break
            month=row["monthlyStart"]+max(0.,acct["spent"]-row["spendStart"])
            month_meta=dict(monthlySpendVerifiedAt=row.get("monthlySpendVerifiedAt"),monthlySpendStale=row.get("monthlySpendStale",False),monthlySpendKnown=row.get("monthlySpendKnown",True))
            if datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")!=row["month"]:
                month,month_meta=monthly_report(lease.client,settings)
            verified=dict(at=time.time(),credit=acct["credit"],monthly=month)
            estimate=estimated_budget(combined_budget(settings,row,verified),verified,verified["at"])
            patch=dict(credit=acct["credit"],monthlySpend=month,billingVerifiedAt=verified["at"],
                       estimatedCredit=estimate["credit"],estimatedMonthlySpend=estimate["monthlySpend"],billingDelayed=False,**month_meta)
            if delayed and settings.read()["target"]=="rented":patch["reason"]="Vast billing connection recovered; rented GPU continues"
            settings.update(**patch);delayed=False
            if time.time()>=row["deadline"] and lease_expiry_reason(row):
                reason=lease_expiry_reason(row);planned=True;shared=False
            elif acct["credit"]<=FLOOR or not estimate["safe"]:
                reason="Vast balance floor or reserved transfer cost exhausted; stopping rented activity";shared=True
            elif row.get("retainDisk"):
                if row.get("watchdogVersion")==watchdog.VERSION:
                    try:reconcile_renewable_financial_deadline(lease,acct["credit"],verified["at"])
                    except (CloudUnavailable,OSError,subprocess.SubprocessError,ValueError) as error:
                        # The previous remote deadline remains in force. A
                        # temporary transport failure is not a new budget fact.
                        print("renewable watchdog reconciliation pending: "+type(error).__name__,file=sys.stderr,flush=True)
                    row=lease.read()
                # Read-only proof that this precise replacement guardian is
                # alive and actually enforcing verified credit and deadline.
                atomic_json(Path(path)/"guardian-ready.json",dict(guardianPid=os.getpid(),controllerPid=row["controllerPid"],instanceId=row["id"],
                                label=row["label"],deadline=row["deadline"],credit=acct["credit"],verifiedAt=verified["at"]))
        except TransientCloudUnavailable as error:
            now=time.time();estimate=estimated_budget(combined_budget(settings,row,verified),verified,now)
            if now>=row["deadline"] and lease_expiry_reason(row) and estimate["credit"]-estimate["reserved"]>FLOOR:
                reason=lease_expiry_reason(row);planned=True;shared=False
            elif not estimate["safe"]:
                reason="Estimated Vast spend approaching balance floor during billing outage; stopping rented activity";shared=True
            else:
                delayed=True
                patch=dict(estimatedCredit=estimate["credit"],estimatedMonthlySpend=estimate["monthlySpend"],billingVerifiedAt=verified["at"],billingDelayed=True)
                if settings.read()["target"]=="rented":patch["reason"]="Vast billing read delayed; continuing within verified spend reserve"
                settings.update(**patch)
                print("billing read delayed; estimated credit "+str(round(estimate["credit"],4))+": "+str(error),file=sys.stderr,flush=True)
        except Exception as error:
            reason="Vast controller or billing receipt unavailable; continuing on Mac: "+str(error)
        if not reason:time.sleep(VAST_STATUS_INTERVAL)
    if shared:stop_all_rentals(settings,lease.client,reason,balance=verified.get("credit"))
    # A per-lease failure never changes the owner's global target; its
    # controller observes this marker and releases/falls back independently.
    atomic_json(lease.marker,dict(label=label,reason=reason))
    while True:
        if shared:
            fact=stop_all_rentals(settings,lease.client,reason,balance=verified.get("credit"))
            if fact.get("releaseStatus")=="released" and lease.release():return
        else:
            row=lease.read()
            if not row or row["label"]!=label or row.get("state")=="released":return
            if lease.release():return
        time.sleep(5)


if __name__=="__main__" and len(sys.argv)==5 and sys.argv[1]=="guardian":
    guardian(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
