import asyncio,threading,time,types,unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from biomerte.managed_execution import ManagedExecution
from biomerte.store import Fault

class Store:
    @contextmanager
    def effect_guard(self,require_effect):
        yield dict(changed=True,critical=False,keys=set(),stream_keys=set())

class DurableSubmissionQueue(unittest.IsolatedAsyncioTestCase):
    def setup_execution(self,limit=2):
        e=ManagedExecution.__new__(ManagedExecution)
        e.daemon=types.SimpleNamespace(config={"admission_band_limits":{"submission":limit}},_admission=types.SimpleNamespace(limit=limit),
            require_effect=lambda:None,authority=types.SimpleNamespace(checkpoint_is_dirty=lambda:False))
        e.store=Store();e.writer=ThreadPoolExecutor(max_workers=1)
        e.queue=asyncio.Queue();e.keys={};e.pending_submissions={};e.writer_task=None;e.transaction_finished=None
        e.required_witness=lambda keys:0
        self.witness=[]
        def dirty(witness,keys,stream_keys):self.witness.append(witness);return len(self.witness)
        e.dirty=dirty
        self.addCleanup(e.writer.shutdown,wait=True)
        return e
    def message(self,operation="job",signature="signed"):
        return {"binding":{"service_id":"controller"},"envelope":{"id":operation,"operation":"cap.submit",
            "arguments":{"operation":operation,"contract":"host.rental.cpu.run:1","inputs":{}},
            "auth":{"actor":"owner","signature":signature}}}
    async def test_disconnected_submission_retained_once_after_deadline_and_witness_required(self):
        e=self.setup_execution();gate=threading.Event();calls=[]
        first=asyncio.create_task(e.write(None,lambda:gate.wait(3) or {}))
        await asyncio.sleep(.02)
        m=self.message()
        def submit():calls.append("submit");return {"id":"job","state":"queued"}
        abandoned=asyncio.create_task(e.write(("resource","cpu"),submit,message=m,deadline=time.monotonic()+.01))
        await asyncio.sleep(.03);abandoned.cancel()
        with self.assertRaises(asyncio.CancelledError):await abandoned
        duplicate=asyncio.create_task(e.write(("resource","cpu"),submit,message=m,deadline=time.monotonic()-.01))
        ordinary=asyncio.create_task(e.write(None,lambda:calls.append("ordinary") or {},message={"envelope":{"operation":"cap.offer"}},deadline=time.monotonic()-.01))
        await asyncio.sleep(.02);gate.set()
        await first
        result,sequence,witness=await duplicate
        self.assertEqual(calls,["submit"]);self.assertTrue(witness);self.assertEqual(result["id"],"job")
        with self.assertRaises(Fault):await ordinary
        self.assertEqual(e.pending_submissions,{})
    async def test_bounded_pending_and_distinct_signature_not_coalesced(self):
        e=self.setup_execution(limit=1);gate=threading.Event()
        first=asyncio.create_task(e.write(None,lambda:gate.wait(3) or {}))
        await asyncio.sleep(.02)
        m=self.message()
        one=asyncio.create_task(e.write(None,lambda:{"id":"job"},message=m,deadline=time.monotonic()-.01))
        await asyncio.sleep(.02)
        with self.assertRaises(Fault) as error:
            await e.write(None,lambda:{"id":"other"},message=self.message("other"),deadline=time.monotonic()-.01)
        self.assertEqual(error.exception.status,429)
        with self.assertRaises(Fault):
            await e.write(None,lambda:{"id":"job"},message=self.message(signature="different"),deadline=time.monotonic()-.01)
        gate.set();await first;await one
        self.assertEqual(e.pending_submissions,{})
    async def test_authorization_and_effect_guard_still_required(self):
        e=self.setup_execution()
        def denied():raise Fault("Not authorized",403)
        with self.assertRaises(Fault) as error:
            await e.write(None,denied,message=self.message(),deadline=time.monotonic()-.01)
        self.assertEqual(error.exception.status,403);self.assertEqual(self.witness,[])
        e.daemon.require_effect=lambda:(_ for _ in ()).throw(Fault("Stale grant",409))
        with self.assertRaises(Fault):
            await e.write(None,lambda:{"id":"job"},message=self.message("job2"),deadline=time.monotonic()-.01)
        self.assertEqual(self.witness,[])
