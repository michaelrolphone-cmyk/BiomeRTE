import os,sys,time,threading,unittest
from types import SimpleNamespace
from unittest.mock import patch
from textile_local_service import LocalPhysicalSessions
from textile_session import NativePhysicalRejected, SessionUnavailable

class OwnedChannel:
    def __init__(self): self.interrupted=threading.Event();self.closed=False
    def interrupt(self): self.interrupted.set()
    def close(self): self.closed=True;self.interrupt()
class Candidate:
    body_frame=7
    state_hash="valid-parent"
    def __init__(self): self.channel=OwnedChannel()
    def propose_local(self,q,**kwargs):
        if not self.channel.interrupted.wait(2): raise AssertionError("Deadline did not stop candidate")
        raise SessionUnavailable("Session disconnected")
    def close(self): self.channel.close()

class ConvergenceBudget(unittest.TestCase):
    def test_owned_candidate_expires_as_numerical_rejection(self):
        candidate=Candidate()
        service=LocalPhysicalSessions(lambda a,b:candidate,memory_bytes=1024)
        service.session,service.key=candidate,"s"
        t=time.monotonic()
        with patch.dict(os.environ,{"ROOM_INTERACTIVE_SOLVER_SECONDS":"0.05"}):
            result=service.call({"session":"s","kind":"local-physical-propose","previousBodyFrame":7,"previousHash":"valid-parent","input":{}},lambda q:True)
        self.assertEqual(result["mode"],"numerical-rejected")
        self.assertTrue(result["detail"]["convergenceExhausted"])
        self.assertEqual(result["detail"]["acceptedSeconds"],0)
        self.assertEqual(candidate.state_hash,"valid-parent")
        self.assertTrue(candidate.channel.interrupted.is_set())
        self.assertTrue(candidate.channel.closed)
        self.assertLess(time.monotonic()-t,1)
    def test_expired_exact_input_does_not_open_again(self):
        candidate=Candidate();opened=[]
        service=LocalPhysicalSessions(lambda a,b:(opened.append(1) or candidate),memory_bytes=1024)
        q={"session":"s","kind":"local-physical-propose","previousBodyFrame":7,"previousHash":None,"asset":{"localPhysical":True},"input":{"dt":0.03,"bodyFrame":"one"},"owner":{"roomRevision":8}}
        # Opening the fresh asset leaves the same current accepted parent.
        candidate.state_hash=None
        with patch.dict(os.environ,{"ROOM_INTERACTIVE_SOLVER_SECONDS":"0.05"}):
            a=service.call(q,lambda q:True)
            q={**q,"session":"new","input":{**q["input"],"bodyFrame":"two"}}
            b=service.call(q,lambda q:True)
        self.assertEqual(a["mode"],"numerical-rejected")
        self.assertEqual(b["mode"],"numerical-rejected")
        self.assertTrue(b["detail"]["identicalRetry"])
        self.assertEqual(opened,[1])
    def test_success_before_deadline_remains_exact(self):
        service=LocalPhysicalSessions(lambda a,b:None)
        service.session=Candidate()
        result=object()
        self.assertIs(service._while_owned({},lambda q:True,lambda:result,deadline=time.monotonic()+1),result)
        self.assertFalse(service.session.channel.interrupted.is_set())

if __name__=="__main__":unittest.main()
