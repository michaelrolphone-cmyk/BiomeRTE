import io,struct,unittest,json,threading
from types import SimpleNamespace
from PIL import Image
from owner_android_display import OwnerAndroidDisplay
import server

def jpeg():
    io0=io.BytesIO();Image.new('RGB',(32,64),(64,65,66)).save(io0,format='JPEG');return io0.getvalue()

class OwnerDisplayTest(unittest.TestCase):
    def setUp(self):
        self.b=OwnerAndroidDisplay();self.b.attach('session','physical')
        self.b.request(100);self.image=jpeg();self.bridge='a'*32
        self.meta=dict(android=True,at=100.,capturedAt=None,view=None,waiting=True,stale=True,
                       sensitive=False,blocked='unavailable',captureState='transition',validFor=0)
        self.frame=dict(sessionId='session',device='physical',unpaired=True,bridgeInstance=self.bridge,
                        sequence=1,capturedAt=100.,sourceReceivedAt=100.,source='physical-scrcpy',
                        sourceSession=1,sourcePTS=1000,sourceSequence=1,width=32,height=64,
                        foregroundHint='com.android.launcher3')
    def test_actual_display_never_has_target_authority(self):
        self.assertTrue(self.b.accept(self.frame,self.image,100.05,'session',self.bridge))
        m,img=self.b.choose(self.meta,None,100.1,False)
        self.assertEqual(img,self.image);self.assertIsNone(m['view']);self.assertTrue(m['unpaired'])
        self.assertEqual(m['foregroundHint'],'com.android.launcher3')
        self.assertEqual(m['sourcePTS'],1000);self.assertEqual(m['capturedAt'],100.)
        self.assertFalse(self.b.choose(self.meta,None,101.001,False)[1])
        body=server.android_packet(m,img);a,b=struct.unpack('!II',body[:8])
        self.assertEqual(a,len(body)-4);self.assertEqual(json.loads(body[8:8+b]),m);self.assertEqual(body[8+b:],img)
    def test_explicit_protection_cannot_be_cleared_by_unpaired_video(self):
        self.assertTrue(self.b.accept(self.frame,self.image,100.05,'session',self.bridge))
        self.b.paired(dict(bridgeInstance=self.bridge,sensitive=True,blocked='credential',captureState='protected'),None,100.1)
        self.assertFalse(self.b.accept(dict(self.frame,sequence=2),self.image,100.15,'session',self.bridge))
        m,img=self.b.choose(self.meta,None,100.2,False)
        self.assertTrue(m['sensitive']);self.assertIsNone(img)
        self.b.paired(dict(bridgeInstance=self.bridge,sensitive=False,blocked='',capturedAt=100.21),self.image,100.21)
        self.assertTrue(self.b.accept(dict(self.frame,sequence=3,capturedAt=100.3,sourceReceivedAt=100.3),self.image,100.31,'session',self.bridge))
    def test_wrong_session_stale_duplicate_and_newer_paired(self):
        self.assertFalse(self.b.accept(self.frame,self.image,100.05,'other',self.bridge))
        self.assertFalse(self.b.accept(self.frame,self.image,100.05,'session','b'*32))
        self.assertTrue(self.b.accept(self.frame,self.image,100.05,'session',self.bridge))
        self.assertFalse(self.b.accept(self.frame,self.image,100.1,'session',self.bridge))
        m=dict(self.meta,capturedAt=100.2,view='b'*64,validFor=11,stale=False,waiting=False,blocked='',captureState='current')
        self.assertEqual(self.b.choose(m,self.image,100.21,True)[0]['view'],'b'*64)
        self.assertFalse(self.b.choose(m,self.image,101.3,True)[1])
    def test_nonowner_source_remains_exact(self):
        ui=dict(device='physical',captureState='current',view='b'*64,blocked='',sensitive=False,
                package='com.android.launcher3')
        dev=SimpleNamespace(current=lambda now:ui,manual=True,await_next=False)
        svc=SimpleNamespace(world=SimpleNamespace(device=dev),display=lambda now:None,
                            screen_view=None,screen_at=None,owner_android_display=self.b)
        self.assertTrue(self.b.accept(self.frame,self.image,100.05,'session',self.bridge))
        a,img=server.android_display(svc,100.1)
        self.assertIsNone(img);self.assertFalse(a.get('unpaired',False))
        a,img=server.android_display(svc,100.1,owner=True)
        self.assertEqual(img,self.image);self.assertIsNone(a['view']);self.assertTrue(a['unpaired'])
