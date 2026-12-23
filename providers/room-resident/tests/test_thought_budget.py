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

    def test_unfit_input_is_actual_resource_failure(self):
        pool=SharedContext(lambda s:None,threading.Event())
        with self.assertRaisesRegex(ValueError,'do not fit'):
            with pool.reserve(1,16384,16384,0):pass
        self.assertEqual(pool.snapshot()['reserved'],0)

if __name__=='__main__':unittest.main()
