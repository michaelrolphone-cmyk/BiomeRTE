import json,pathlib,subprocess,time,threading,tempfile,unittest
from unittest.mock import patch
from textile_session import Coordinator,Channel,SessionUnavailable
from textile_session_placement import Placement
ROOT=pathlib.Path(__file__).resolve().parents[1]
MEMORY=4*1024**3
class AdaptiveTests(unittest.TestCase):
    def test_warm_background_claim_exact_and_fallback(self):
        rows=json.loads(subprocess.check_output(['node',str(ROOT/'benchmarks/textile_session_fixture.mjs'),'4','direct']))
        gate=threading.Event();made=[];closed=[]
        def remote(epoch):
            gate.wait(5)
            c=Channel(['node',str(ROOT/'textile_session_worker.mjs')],memory_bytes=MEMORY,timeout=30)
            c.host=object();made.append(c);return c
        p=Placement.__new__(Placement)
        p.lock=threading.Lock();p.warm=None;p.warming=False;p.generation=0;p.warm_report={};p.settings=None;p.kernel="fixture";p.remote=remote
        def local(epoch):raise AssertionError('Adaptive path must never launch redundant local Node worker')
        with patch('textile_session_placement.cpu.current',return_value=True):
            try:
                start=time.monotonic();self.assertFalse(p.prepare(rows['asset'])['ready']);self.assertLess(time.monotonic()-start,.15)
                # Local solver can progress independently while warming.
                self.assertFalse(p.prepare()['ready']);gate.set()
                deadline=time.monotonic()+10
                while not p.prepare()['ready']:
                    self.assertLess(time.monotonic(),deadline);time.sleep(.02)
                self.assertEqual(len(made),1)
                c=Coordinator(rows['asset'],'fixture',local,p.claim_warm,body_frame='fold-body-0',checkpoint_frames=2,remote_only=True)
                try:
                    self.assertIs(c.channel,made[0]);self.assertGreater(c.stats[-1]['assetDeltaBytes'],0);self.assertLess(c.stats[-1]['assetDeltaBytes'],c.stats[-1]['assetBytes'])
                    for i,x in enumerate(rows['inputs'][:2]):
                        r=c.advance(x,geometry=True)
                        self.assertEqual(r['geometry'][0]['xyzF64LE'],rows['baseline'][i]['geometry'])
                    last=c.state_hash;c.channel.close()
                    with self.assertRaises(SessionUnavailable):c.advance(rows['inputs'][2])
                    self.assertEqual(c.seq,2);self.assertEqual(c.state_hash,last)
                finally:c.close()
            finally:p.cancel_warm();gate.set()
    def test_cancel_discards_inflight_warm_without_publication(self):
        gate=threading.Event();made=[]
        def remote(epoch):
            gate.wait(5)
            c=Channel(['node',str(ROOT/'textile_session_worker.mjs')],memory_bytes=MEMORY,timeout=30);c.host=object();made.append(c);return c
        p=Placement.__new__(Placement);p.lock=threading.Lock();p.warm=None;p.warming=False;p.generation=0;p.warm_report={};p.settings=None;p.kernel="fixture";p.remote=remote
        with patch('textile_session_placement.cpu.current',return_value=True):
            p.prepare();p.cancel_warm();gate.set();deadline=time.monotonic()+10
            while p.warming:self.assertLess(time.monotonic(),deadline);time.sleep(.02)
            self.assertIsNone(p.warm);self.assertEqual(len(made),1);self.assertIsNotNone(made[0].proc.poll())
            with self.assertRaises(SessionUnavailable):p.claim_warm('old')
if __name__=='__main__':unittest.main()
