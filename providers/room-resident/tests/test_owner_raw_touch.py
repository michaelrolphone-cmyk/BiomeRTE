import unittest
from types import SimpleNamespace
from owner_raw_touch import OwnerRawTouch

def row(phase,pid,t,x=20,y=30,p=.5):
    return dict(phase=phase,id=pid,x=x,y=y,t=t,pressure=p)

class OwnerRawTouchTests(unittest.TestCase):
    def setUp(self):
        self.inbox=OwnerRawTouch()
        self.inbox.attach('session0')
        self.w=SimpleNamespace(s={'paused':True},device=SimpleNamespace(
            session='session0',live_observation=lambda:True,
            ui={'view':'screen0','rawTouch':True,'sensitive':False}))
    def send(self,rows,gesture='gesture1',view='screen0',private=False):
        self.inbox.submit(self.w,dict(tab='tab1',gesture=gesture,view=view,events=rows),private)
    def next(self):
        batch=self.inbox.take('session0')['batches'][0]
        self.assertTrue(self.inbox.receipt('session0',batch['batchId'],True))
        return batch['events']
    def test_stream_retains_path_timing_multiple_fingers_and_view_transitions(self):
        a=[row('down',111,10.2)]
        self.send(a);self.assertEqual(self.next(),a)
        self.w.device.ui['view']='screen1'
        b=[row('move',111,21.8,200.125,300.5),row('down',222,24.7,500,600),row('move',222,100.5,700,500)]
        self.send(b)
        self.assertEqual(self.next(),b)
        c=[row('up',111,1010.5),row('up',222,15000.5)]
        self.send(c);self.assertEqual(self.next(),c)
        self.send([row('down',99,15001)],gesture='gesture2',view='screen0')
        self.assertEqual(self.next()[0]['id'],99)
        self.inbox.cancel()
        self.assertEqual(self.next()[0]['phase'],'cancel')
    def test_return_preserves_queued_up_before_native_release(self):
        self.send([row('down',1,1)]);self.next()
        self.send([row('up',1,5000)])
        self.assertFalse(self.inbox.request_return())
        self.assertEqual(self.next()[0]['phase'],'up')
        self.assertTrue(self.inbox.return_ready())
        self.inbox.finish_return()
        self.assertFalse(self.inbox.return_requested)
    def test_owner_and_session_and_private_initial_view(self):
        self.w.s['paused']=False
        with self.assertRaises(ValueError):self.send([row('down',1,1)])
        self.w.s['paused']=True
        self.w.device.ui['sensitive']=True
        with self.assertRaises(ValueError):self.send([row('down',1,1)])
        self.send([row('down',1,1)],private=True)
        self.inbox.disconnect('session0')
        self.assertFalse(self.inbox.take('session0')['connected'])
        self.assertFalse(self.inbox.take(None)['connected'])

if __name__=='__main__':unittest.main()
