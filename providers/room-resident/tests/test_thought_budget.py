import threading,time,unittest
from thought_budget import SharedContext,FINAL_RESERVE


class TestSharedContext(unittest.TestCase):
    def test_four_fit_when_capacity_allows(self):
        snapshots=[]
        pool=SharedContext(snapshots.append,threading.Event())
        with pool.reserve(1,32768,6000,0) as q:
            with pool.reserve(2,32768,6000,256) as a:
                with pool.reserve(3,32768,6000,768) as b:
                    with pool.reserve(4,32768,6000,2048) as c:
                        self.assertEqual((q,a,b,c),(0,256,768,2048))
                        self.assertEqual(len(pool.snapshot()['active']),4)
                        self.assertLessEqual(pool.snapshot()['reserved'],32768)
        self.assertEqual(pool.snapshot()['reserved'],0)

    def test_actual_capacity_and_rapid_lane_reservation(self):
        pool=SharedContext(lambda s:None,threading.Event())
        entered=threading.Event();done=threading.Event()
        with pool.reserve(1,16384,6500,0):
            with pool.reserve(2,16384,6500,256):
                def third():
                    with pool.reserve(3,16384,6500,768) as budget:
                        self.assertEqual(budget,768)
                        entered.set();done.wait(3)
                t=threading.Thread(target=third);t.start()
                time.sleep(.05)
                self.assertFalse(entered.is_set())
                self.assertIn('3',pool.snapshot()['waiting'])
                self.assertLessEqual(pool.snapshot()['reserved'],16384)
            self.assertTrue(entered.wait(2))
            self.assertLessEqual(pool.snapshot()['reserved'],16384)
            done.set();t.join(2)
        # After a quick thought finishes, a new quick can run while a deeper
        # thought is still using only the remaining permitted capacity.
        with pool.reserve(4,16384,6500,5000) as b:
            self.assertLessEqual(b,16384-2*(6500+FINAL_RESERVE))
            with pool.reserve(1,16384,6500,0):
                self.assertLessEqual(pool.snapshot()['reserved'],16384)

    def test_caption_priority_drains_and_restores(self):
        priority=threading.Event();pool=SharedContext(lambda s:None,threading.Event(),priority.is_set)
        admitted=threading.Event();caption=threading.Event();restored=threading.Event();finish=threading.Event()
        with pool.reserve(1,32768,12000,0):
            priority.set()
            def other():
                with pool.reserve(2,32768,4000,0):
                    admitted.set()
            def describe():
                with pool.reserve('training-caption',32768,20000,0):
                    caption.set();finish.wait(3)
            t=threading.Thread(target=other);c=threading.Thread(target=describe);t.start();c.start()
            time.sleep(.05);self.assertFalse(caption.is_set());self.assertFalse(admitted.is_set())
            self.assertIn('1',pool.snapshot()['active'])
        self.assertTrue(caption.wait(2));self.assertFalse(admitted.is_set())
        self.assertEqual(set(pool.snapshot()['active']),{'training-caption'})
        finish.set();c.join(2);priority.clear()
        self.assertTrue(admitted.wait(2));t.join(2)
        self.assertEqual(pool.snapshot()['reserved'],0)

    def test_active_field_precedes_older_and_younger_background_without_preemption(self):
        # Real archived contention: call7002 reserved 30,685 of 32,768;
        # e8d57651 required 2,877 + 4,096 + 768 = 7,741. No model call here.
        pool=SharedContext(lambda _:None,threading.Event())
        entered=[];lock=threading.Lock()
        releases={k:threading.Event() for k in ('older','field-a','field-b','1')}
        threads=[]
        def wait_for(predicate):
            limit=time.monotonic()+3
            while not predicate() and time.monotonic()<limit:time.sleep(.005)
            self.assertTrue(predicate(),pool.snapshot())
        def worker(lane,prompt,reasoning,field=None,protect=True):
            with pool.reserve(lane,32768,prompt,reasoning,protect_reasoning=protect,
                              strict=True,field_operation=field) as allowed:
                with lock:entered.append((str(lane),allowed))
                releases[str(lane)].wait(5)
        def start(*args):
            t=threading.Thread(target=worker,args=args,daemon=True);threads.append(t);t.start()
        try:
            with pool.reserve('running',32768,21725,8192,protect_reasoning=True,strict=True):
                active=dict(pool.snapshot()['active']['running'])
                self.assertEqual(active['total'],30685)
                start('older',20000,8192)
                wait_for(lambda:'older' in pool.snapshot()['waiting'])
                start('field-a',2877,4096,'exact-operation-a')
                wait_for(lambda:'field-a' in pool.snapshot()['waiting'])
                start('field-b',22000,8192,'exact-operation-b')
                wait_for(lambda:'field-b' in pool.snapshot()['waiting'])
                start(1,1200,0,None,False)
                wait_for(lambda:pool.snapshot()['waiting'].get('1',{}).get('state')=='waiting for active field')
                self.assertEqual(entered,[])
                self.assertEqual(pool.snapshot()['active']['running'],active)
                self.assertEqual(pool.snapshot()['waiting']['field-a']['fieldOperationId'],'exact-operation-a')
            wait_for(lambda:len(entered)>0)
            self.assertEqual(entered,[('field-a',4096)])
            self.assertEqual(pool.snapshot()['active']['field-a']['total'],7741)
            self.assertEqual(pool.snapshot()['active']['field-a']['fieldOperationId'],'exact-operation-a')
            releases['field-a'].set()
            wait_for(lambda:len(entered)>=2)
            self.assertEqual(entered[1],('field-b',8192))
            releases['field-b'].set()
            releases['1'].set()
            wait_for(lambda:any(k=='older' for k,_ in entered))
            self.assertIn(('older',8192),entered)
        finally:
            for e in releases.values():e.set()
            for t in threads:t.join(3)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(pool.snapshot()['reserved'],0)

    def test_unfit_input_is_actual_resource_failure(self):
        pool=SharedContext(lambda s:None,threading.Event())
        with self.assertRaisesRegex(ValueError,'do not fit'):
            with pool.reserve(1,16384,16384,0):pass
        self.assertEqual(pool.snapshot()['reserved'],0)

if __name__=='__main__':unittest.main()
