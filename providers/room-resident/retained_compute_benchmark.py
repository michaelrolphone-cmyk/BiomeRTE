"""Explicit compute-only qualification on a pre-existing sleeping contract.

The primary sleep request and accepted stop operation remain untouched. Their
controller will not replay the completed request ID or dispatch inference.
Every provider transition uses its existing serialized financial admission.
"""
from pathlib import Path
import json,time,uuid,os
import vast_compute as vast
import remote_sensenova as nova

def stopped(inst):
    return (inst.get("intended_status")=="stopped" and inst.get("cur_state")=="stopped"
            and inst.get("actual_status") in ("stopped","exited"))

def checked_sleep(path,instance):
    request=nova.control_request(path)
    operation=json.loads((path/"compute-operation.json").read_text())
    if not request or request.get("desired")!="stopped" or request.get("instanceId")!=instance or not request.get("sleepWindow"):
        raise RuntimeError("Exact owner sleep request unavailable")
    if operation.get("id")!=request.get("id") or operation.get("instanceId")!=instance or operation.get("desired")!="stopped" or operation.get("outcome")!="accepted":
        raise RuntimeError("Prior stop is unconfirmed; no compute-only qualification")
    return request,operation

class Benchmark:
    def __init__(self,data,session,instance,operation):
        self.data=Path(data);self.path=nova.sessions(self.data)/nova.check_id(session)
        self.settings=vast.Settings(self.data);self.lease=vast.Lease(self.settings,self.path)
        self.instance=instance;self.operation=nova.check_id(operation)
        self.root=self.path/"benchmark-controls"/self.operation
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.sleep,self.stop=checked_sleep(self.path,instance)
        self.check()
    def check(self):
        row=self.lease.read()
        if not row or row.get("state")!="active" or row.get("id")!=self.instance or not row.get("retainDisk") or vast.shared_stop_fact(self.settings) or (self.path/"stop").exists():
            raise RuntimeError("Retained contract no longer authorized")
        if checked_sleep(self.path,self.instance)!=(self.sleep,self.stop):
            raise RuntimeError("Owner sleep control changed")
        try:os.kill(int(row["controllerPid"]),0)
        except (OSError,KeyError,ValueError):raise RuntimeError("Primary controller custody unavailable")
    def transition(self,desired):
        self.check()
        old=nova.exact_instance(self.lease)
        if desired=="running" and not stopped(old):raise RuntimeError("Compute-only start requires positively stopped provider")
        if desired=="stopped" and stopped(old):nova.save_compute_state(self.lease,old,"stopped");return old
        opdir=self.root/desired;opdir.mkdir(exist_ok=True)
        request_path=opdir/"request.json"
        if request_path.exists():request=json.loads(request_path.read_text())
        else:
            request=dict(schema=1,id=uuid.uuid4().hex,desired=desired,instanceId=self.instance,requestedAt=time.time())
            vast.atomic_json(request_path,request)
        nova.change_compute(self.lease,opdir,request,old,self.check)
        # Observe the same exact operation. Never issue another PUT on loss.
        until=time.monotonic()+180
        while time.monotonic()<until:
            self.check();inst=nova.exact_instance(self.lease)
            ready=(inst.get("actual_status")=="running" and inst.get("intended_status")=="running" and inst.get("ssh_host") and inst.get("ssh_port")) if desired=="running" else stopped(inst)
            if ready:
                nova.save_compute_state(self.lease,inst,desired)
                vast.atomic_json(opdir/"verified.json",dict(instanceId=self.instance,desired=desired,verifiedAt=time.time()))
                return inst
            time.sleep(vast.Client.STATUS_INTERVAL)
        raise RuntimeError("Provider transition still unconfirmed; reconcile same receipt")
