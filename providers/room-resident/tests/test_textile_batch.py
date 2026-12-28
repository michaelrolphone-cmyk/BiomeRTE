import json,pathlib,subprocess,tempfile,unittest
from textile_session import Coordinator,Channel,SessionUnavailable
ROOT=pathlib.Path(__file__).resolve().parents[1]
MEMORY=4*1024**3
class TextileBatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw=json.loads(subprocess.check_output(['node',str(ROOT/'benchmarks/textile_session_fixture.mjs'),'6','direct']))
    def factory(self,epoch):
        c=Channel(['node',str(ROOT/'textile_session_worker.mjs')],memory_bytes=MEMORY,timeout=60)
        c.kinds=[];original=c.call
        def call(q):c.kinds.append(q['kind']);return original(q)
        c.call=call;return c
    def open(self,**kw):
        return Coordinator(self.raw['asset'],'batch-fixture',self.factory,body_frame='fold-body-0',checkpoint_frames=2,**kw)
    def test_exact_six_interval_batch_two_roundtrips_and_receipts(self):
        s=self.open();b=self.open()
        try:
            serial=[s.advance(x,geometry=i==len(self.raw['inputs'])-1) for i,x in enumerate(self.raw['inputs'])]
            result=b.advance_batch(self.raw['inputs'],geometry=True)
            self.assertEqual(b.channel.kinds,['init','batch','batchCommit'])
            self.assertEqual(s.channel.kinds,['init']+['propose','commit']*6)
            self.assertEqual(result['metrics']['roundTrips'],2)
            self.assertEqual(result['metrics']['intervals'],6)
            self.assertIsNone(result['rejected'])
            for i,row in enumerate(result['frames']):
                x=row['receipt'];a=serial[i]
                for k in ('stateHash','report','sensory','handles','seams','acceptedSeconds','seq'):self.assertEqual(x[k],a[k],k)
                self.assertEqual(row['checkpoint']['stateHash'],a['stateHash'])
            self.assertEqual(b.state_hash,s.state_hash)
            self.assertEqual(b.view()['geometry'],s.view()['geometry'])
            self.assertEqual(result['frames'][-1]['receipt']['geometry'],serial[-1]['geometry'])
            self.assertTrue(all('geometry' not in x['receipt'] for x in result['frames'][:-1]))
        finally:s.close();b.close()
    def test_disconnect_after_candidate_before_group_commit_keeps_owner_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            path=pathlib.Path(d)/'accepted.json';c=self.open(state_path=path)
            try:
                c.advance(self.raw['inputs'][0]);saved=c.state_hash;seq=c.seq
                def disconnect(*_):c.channel.close()
                with self.assertRaises(SessionUnavailable):c.advance_batch(self.raw['inputs'][1:4],before_accept=disconnect)
                self.assertEqual(c.seq,seq);self.assertEqual(c.state_hash,saved)
                self.assertEqual(json.loads(path.read_text())['stateHash'],saved)
            finally:c.close()
            resumed=self.open(state_path=path)
            try:
                q=resumed.advance_batch(self.raw['inputs'][1:4],geometry=True)
                self.assertEqual(q['frames'][-1]['receipt']['geometry'][0]['xyzF64LE'],self.raw['baseline'][3]['geometry'])
                self.assertEqual(resumed.seq,4)
            finally:resumed.close()
    def test_corrupt_or_stale_batch_never_commits(self):
        c=self.open()
        try:
            old=c.state_hash;orig=c.channel.call
            def corrupt(q):
                r=orig(q)
                if q['kind']=='batch':r['frames'][1]['previousHash']='stale'
                return r
            c.channel.call=corrupt
            with self.assertRaises(SessionUnavailable):c.advance_batch(self.raw['inputs'][:3])
            self.assertEqual(c.seq,0);self.assertEqual(c.state_hash,old)
            self.assertNotIn('batchCommit',c.channel.kinds)
        finally:c.close()
if __name__=='__main__':unittest.main()
