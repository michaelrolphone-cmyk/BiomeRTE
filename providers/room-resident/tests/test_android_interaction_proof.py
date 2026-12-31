import copy,io,json,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from PIL import Image, ImageDraw
from android import interaction_proof as proof
from android import handset
import phone_control as pc
import sensenova_android as nova
from world import World

COMPONENT='org.example.market/.Main'
FOCUS=dict(kind='resumed-activity',package='org.example.market',resumedPackage='org.example.market',windowId=19,windowType=1,protection='')
SIZE=(720,1280)
HEADER=dict(label='Find items',x=220,y=100,bounds=[100,65,340,135],clickable=True,editable=False,focused=False)
CARD=dict(label='Featured A',x=500,y=600,bounds=[120,400,880,800],clickable=True,editable=False,focused=False)
POPUP=dict(label='New overlay',x=220,y=100,bounds=[80,40,500,180],clickable=True,editable=False,focused=False)
def frame(card='blue',popup=False,local=False):
    im=Image.new('RGB',SIZE,'white');draw=ImageDraw.Draw(im)
    draw.rectangle((72,83,244,172),fill='lightgray')
    draw.text((90,100),'Find items',fill='black')
    draw.rectangle((86,512,633,1024),fill=card)
    if popup:draw.rectangle((58,51,360,230),fill='darkred')
    if local:draw.rectangle((141,102,170,142),fill='orange')
    out=io.BytesIO();im.save(out,format='JPEG',quality=72);return out.getvalue()
def observation(view='a',card='Featured A',popup=False,**kw):
    return dict(package=FOCUS['package'],device='play',physical=False,sensitive=False,blocked='',view=view*64,
                surface='b'*64,focusWindow=copy.deepcopy(FOCUS),nodes=[HEADER,dict(CARD,label=card)]+([POPUP] if popup else []),
                internet=True,apps=['com.android.vending',FOCUS['package']],catalog=[],**kw)
class Proof(unittest.TestCase):
    def setUp(self):
        self.old=observation();self.new=observation('c','Featured B')
        self.a=frame();self.b=frame('green');self.tap=dict(x=220,y=100)
        self.p=proof.create(self.old,self.a,'tap',self.tap,control=HEADER)
    def test_unrelated_carousel_is_not_mapping_change(self):
        self.assertNotEqual(self.old['view'],self.new['view']);self.assertNotEqual(self.a,self.b)
        checked=proof.verify(self.p,self.new,self.b,'tap',self.tap)
        self.assertEqual(checked['status'],'verified',checked)
        self.assertNotEqual(checked['selectedView'],checked['currentView'])
        action=dict(target='tap',input=self.tap,view=self.old['view'],interactionProof=self.p,residentTap=True)
        self.assertTrue(pc.rebind(action,self.new,self.b))
        self.assertEqual(action['view'],self.new['view'])
        self.assertTrue(pc.recovery_rebind(action,self.new,self.b))
    def test_popup_same_transform_and_unlabelled_overlay_rejected(self):
        cases=[(observation('c',popup=True),frame(popup=True)),
               (dict(self.new,surface='d'*64),self.b),
               (dict(self.new,focusWindow=dict(FOCUS,windowId=20)),self.b),
               (dict(self.new,sensitive=True,blocked='authentication'),self.b),
               (dict(self.new,physical=True),self.b),(self.new,None)]
        for ui,img in cases:
            with self.subTest(ui=ui['view'][:1],img=bool(img)):
                self.assertEqual(proof.verify(self.p,ui,img,'tap',self.tap)['status'],'rejected')
        self.assertEqual(proof.verify(self.p,self.old,self.a,'tap',dict(x=221,y=100))['status'],'rejected')
    def test_measured_control_preserves_identity_during_local_animation(self):
        changed=frame(local=True)
        result=proof.verify(self.p,self.old,changed,'tap',self.tap)
        self.assertEqual(result['status'],'verified',result)
        self.assertNotEqual(result['selectedTargetSHA256'],result['currentTargetSHA256'])
        self.assertEqual(result['selectedBoundTargetSHA256'],result['currentBoundTargetSHA256'])
        # Same point, actual different label, state, or covering control.
        for node in (dict(HEADER,label='Different command'),dict(HEADER,selected=True),dict(HEADER,clickable=False)):
            ui=dict(self.old,nodes=[node,CARD])
            self.assertEqual(proof.verify(self.p,ui,changed,'tap',self.tap)['status'],'rejected')
        self.assertEqual(proof.verify(self.p,observation('c',popup=True),frame(popup=True),'tap',self.tap)['status'],'rejected')
        # An unknown/raw canvas contact cannot borrow a nearby control's
        # authority and keeps the prior exact visual/corridor evidence.
        raw=proof.create(self.old,self.a,'tap',self.tap)
        self.assertIsNone(raw['boundTarget'])
        self.assertEqual(proof.verify(raw,self.old,changed,'tap',self.tap)['status'],'rejected')
        old=dict(self.p,version=1);old.pop('boundTarget')
        self.assertEqual(proof.verify(old,self.old,changed,'tap',self.tap)['status'],'rejected')

    def test_swipe_only_actual_corridor_and_no_blind_raw_tap(self):
        swipe=dict(x=120,y=100,x2=850,y2=300)
        p=proof.create(self.old,self.a,'swipe',swipe)
        a=dict(target='swipe',input=swipe,view=self.old['view'],interactionProof=p)
        self.assertTrue(pc.rebind(a,self.new,self.b))
        changed=frame(popup=True)
        self.assertFalse(pc.rebind(a,observation('e',popup=True),changed))
        raw=dict(target='tap',input=self.tap,view=self.old['view'],residentTap=True)
        self.assertFalse(pc.rebind(raw,self.new,self.b))
    def test_evidence_contains_no_raw_screenshot_or_label(self):
        wire=json.dumps(self.p)
        self.assertNotIn(HEADER['label'],wire);self.assertNotIn(CARD['label'],wire)
        self.assertLess(len(wire),2500)

class ResidentPath(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.w=World(Path(tmp.name)/'room.sqlite',10,portrait=True);self.addCleanup(self.w.db.close)
        self.w.autonomous_resident=True;self.w.s['phoneHeld']=True;self.w.pause(True,10)
        self.w.device.attach('fixture')
        self.service=SimpleNamespace(world=self.w,screen=None,screen_view=None,screen_at=None,sensenova_android_threads=set(),data=Path(tmp.name))
        self.ui=observation();self.pair(self.ui,frame(),11)
        self.snapshot=nova.capture(self.service,11)
        self.op=dict(target='tap',input=dict(x=220,y=100),view=self.ui['view'],visual=True,control=None)
        self.op['interactionProof']=proof.create(self.snapshot['ui'],self.snapshot['frame'],'tap',self.op['input'])
        key='a'*32;self.key=key
        with self.w.lock,self.w.db:
            nova.write(self.w,dict(id=key,sessionId='b'*32,command='Search the visible catalog',status='evaluating',selected=self.op))
    def pair(self,ui,img,at):
        result=self.w.handset(ui,at,img)
        self.service.screen=img;self.service.screen_view=ui['view'];self.service.screen_at=at
        nova.observe(self.service,at,ui)
        return result['command']
    def test_selected_admission_dispatch_each_view_and_actual_receipt(self):
        updated=observation('c','Featured B')
        self.pair(updated,frame('green'),12)
        _,meta=nova.validate_input(self.service,self.op,self.snapshot,12)
        self.assertEqual(meta['interactionValidation']['status'],'verified')
        id=nova.admit(self.service,self.key,self.op,self.snapshot,12)
        latest=observation('d','Featured C')
        cmd=self.pair(latest,frame('purple'),13)
        self.assertEqual(cmd['id'],id);self.assertEqual(cmd['view'],latest['view'])
        self.assertEqual(cmd['interactionProof']['observedView'],self.ui['view'])
        row=nova.read(self.w,self.key)
        self.assertEqual(row['dispatchHistory'][-1]['interactionValidation']['currentView'],latest['view'])
        self.w.ack(dict(id=id,ok=True),14)
        self.assertEqual(nova.read(self.w,self.key)['status'],'awaiting-observation')
    def test_popup_between_admission_and_dispatch_never_issued(self):
        id=nova.admit(self.service,self.key,self.op,self.snapshot,11)
        cmd=self.pair(observation('c',popup=True),frame(popup=True),12)
        self.assertIsNone(cmd)
        row=nova.read(self.w,self.key)
        self.assertEqual(row['status'],'not-started',row)
        self.assertFalse(row['executed'])
    def test_fresh_grounding_uses_current_matched_observation(self):
        latest=observation('c','Featured B')
        self.pair(latest,frame('green'),12)
        nova.refresh_android(self.service,self.snapshot,12)
        self.assertEqual(self.snapshot['ui']['view'],latest['view'])
        self.assertEqual(self.snapshot['frame'],frame('green'))
        self.pair(dict(latest,surface='e'*64),frame('green'),13)
        with self.assertRaisesRegex(ValueError,'coordinate mapping changed'):
            nova.refresh_android(self.service,self.snapshot,13)

class NativeBridge(unittest.TestCase):
    # Exercise the actual production handset validator and shell argv builder
    # on a neutral captured fixture. No live user phone receives input.
    def setUp(self):
        self.xml=b'<hierarchy resumed-component="org.example.market/.Main" focused-package="org.example.market" focused-window="19" window-type="1" focus-kind="resumed-activity"><node package="org.example.market" text="Find items" clickable="true" bounds="[72,83][245,173]"/><node package="org.example.market" text="Featured A" clickable="true" bounds="[86,512][634,1024]"/></hierarchy>'
        class Phone:
            mode='play';physical=False
            def __init__(self):self.capture_stream=Mock();self.calls=[]
            def adb(self,*args,**kwargs):
                self.calls.append((args,kwargs))
                return b'35' if 'getprop' in args else b''
        self.phone=Phone()
        self.before=(COMPONENT,*SIZE,self.xml,frame())
        self.state=handset.observation(self.phone.adb,COMPONENT,None,capture=self.before)
        self.state.update(device='play',physical=False,apps=[],catalog=[])
        self.data=dict(x=220,y=100)
        self.p=proof.create(self.state,frame(),'tap',self.data)
        self.cmd=dict(id='a'*32,action='phone',target='tap',view=self.state['view'],input=self.data,interactionProof=self.p)
    def test_native_final_fresh_capture_and_accept_actual_input_argv(self):
        xml=self.xml.replace(b'Featured A',b'Featured B')
        self.phone.capture_stream.take.return_value=(COMPONENT,*SIZE,xml,frame('green'))
        evidence={}
        handset.validate(self.cmd,self.state)
        handset.verify_window(self.phone.adb,self.state,COMPONENT,command=self.cmd,evidence=evidence)
        self.assertEqual(evidence['status'],'verified',evidence)
        handset.perform(self.phone.adb,self.cmd,self.state)
        inputs=[kw['stdin'] for a,kw in self.phone.calls if 'stdin' in kw]
        self.assertEqual(inputs,[b'input tap 158 128\n'])
    def test_native_bound_control_with_changing_target_pixels(self):
        binding=next(n for n in self.state['nodes'] if n['label']=='Find items')
        self.cmd['interactionProof']=proof.create(self.state,frame(),'tap',self.data,control=binding)
        self.phone.capture_stream.take.return_value=(COMPONENT,*SIZE,self.xml,frame(local=True))
        evidence={}
        handset.verify_window(self.phone.adb,self.state,COMPONENT,command=self.cmd,evidence=evidence)
        self.assertEqual(evidence['status'],'verified',evidence)
        self.assertNotEqual(evidence['selectedTargetSHA256'],evidence['currentTargetSHA256'])
        handset.perform(self.phone.adb,self.cmd,self.state)
        self.assertEqual([kw['stdin'] for a,kw in self.phone.calls if 'stdin' in kw],[b'input tap 158 128\n'])

    def test_native_popup_does_not_issue_input(self):
        self.phone.capture_stream.take.return_value=(COMPONENT,*SIZE,self.xml,frame(popup=True))
        evidence={}
        with self.assertRaises(handset.Declined):
            handset.verify_window(self.phone.adb,self.state,COMPONENT,command=self.cmd,evidence=evidence)
        self.assertEqual(evidence['status'],'rejected')
        self.assertFalse(any('stdin' in kw for _,kw in self.phone.calls))

    def test_production_dispatch_receipt_contains_actual_fresh_proof(self):
        import bridge
        phone=self.phone
        phone.receipt=None;phone.editing=None;phone.installing=None
        phone.acknowledge=Mock()
        phone.capture_stream.take.return_value=(COMPONENT,*SIZE,self.xml.replace(b"Featured A",b"Featured B"),frame("green"))
        bridge.Handset.dispatch(phone,self.cmd,self.state,COMPONENT)
        self.assertTrue(phone.receipt["ok"],phone.receipt)
        self.assertEqual(phone.receipt["interactionValidation"]["status"],"verified")
        self.assertEqual([kw["stdin"] for a,kw in phone.calls if "stdin" in kw],[b"input tap 158 128\n"])
        self.assertEqual(phone.acknowledge.call_count,1)
        phone.receipt=None;phone.calls.clear()
        phone.capture_stream.take.return_value=(COMPONENT,*SIZE,self.xml,frame(popup=True))
        rejected=dict(self.cmd,id="b"*32)
        bridge.Handset.dispatch(phone,rejected,self.state,COMPONENT)
        self.assertFalse(phone.receipt["ok"]);self.assertFalse(phone.receipt["inputStarted"])
        self.assertEqual(phone.receipt["interactionValidation"]["status"],"rejected")
        self.assertFalse(any("stdin" in kw for _,kw in phone.calls))
