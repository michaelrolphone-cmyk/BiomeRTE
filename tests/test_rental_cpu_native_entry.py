import hashlib,json,os,pathlib,sys,tempfile,time,unittest
from biomerte.worker import Worker
from tests.test_runtime import Runtime

ROOM=pathlib.Path(__file__).resolve().parents[1]/"providers"/"room-resident"
sys.path.insert(0,str(ROOM))
import rental_cpu as cpu

class RentalCPUEntry(unittest.TestCase):
    setUp=Runtime.setUp
    call=Runtime.call
    def test_native_submit_claim_eviction_and_exact_result(self):
        provider="rental-cpu-fixture"
        resource="rental.cpu.fixture"
        self.call("cap.define",cpu.definition())
        offer=dict(provider=provider,contract=cpu.CONTRACT,resource=resource,state="ready",service="rental-cpu",
                   capacity=2,lease_class="long_command",configuration={"execution_custody":True,"reservation_policy":{"release_after_result":True}})
        self.call("cap.offer",offer)
        code="print(42)"
        inputs=dict(program=code,program_sha256=hashlib.sha256(code.encode()).hexdigest(),input={},memory_bytes=1024,pids=2,output_bytes=1024)
        operation="cpu-fixture-operation"
        self.call("cap.submit",dict(contract=cpu.CONTRACT,resource=resource,operation=operation,inputs=inputs))
        # Use real adapter entry/custody logic against a neutral substitute for
        # provider host transport; no rented workload or credentials are used.
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        script=pathlib.Path(directory.name)/"adapter.py"
        script.write_text("""
import json,sys,os,pathlib,time,functools
sys.path.insert(0,sys.argv[1])
import rental_cpu as c, vast_compute as v
data=pathlib.Path(sys.argv[2]);s=v.Settings(data);s.update(credit=20)
hosts=[]
for key in ('one','two'):
 p=data/key;p.mkdir(exist_ok=True)
 l=v.Lease(s,p);row=dict(id=key,label='room-'+key,state='active',deadline=time.time()+60,controllerPid=os.getpid());l.write(row)
 hosts.append(c.Host(l.receipt,row,dict(id=key,label=row['label'],ssh_host='neutral.invalid',ssh_port=22)))
calls=[]
def attempt(s,h,op,inputs,progress):
 calls.append(h.key)
 if len(calls)==1:return dict(outcome='preempted',quiescent=True)
 return dict(outcome='succeeded',quiescent=True,result={'answer':42})
original=c.execute
c.execute=functools.partial(original,inventory_fn=lambda s:hosts,probe_fn=lambda s,h:dict(cpu=2,memory=100000),attempt_fn=attempt,commit_fn=lambda *a:True,sleep=lambda n:None)
print(c.canonical(c.custody_execute(s,json.load(sys.stdin))))
""")
        class Remote:
            site,realm,node="site","site",provider
            def call(self2,name,args,rid=None):return self.call(name,args)
        adapter=dict(offer,argv=[sys.executable,"-B",str(script),str(ROOM),directory.name])
        adapter.pop("provider")
        w=Worker(str(pathlib.Path(directory.name)/"native-worker.sqlite"),Remote(),[adapter],None)
        self.addCleanup(w.db.close)
        for _ in range(6):
            w.once()
            result=self.call("cap.status",{"operation":operation})
            if result.get("state")=="succeeded":break
        self.assertEqual(result["state"],"succeeded")
        self.assertEqual(result["result"]["result"],{"value":{"answer":42}})
        self.assertEqual(result["result"]["evidence"]["attempts"],2)
        repeated=self.call("cap.submit",dict(contract=cpu.CONTRACT,resource=resource,operation=operation,inputs=inputs))
        self.assertEqual(repeated["id"],operation)
        self.assertEqual(self.call("cap.status",{"operation":operation})["result"],result["result"])
