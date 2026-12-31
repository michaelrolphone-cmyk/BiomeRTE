import unittest,tempfile
from pathlib import Path
from world import World
import brain
from resident_action_evidence import Evidence,historical_event
import resident_working_memory as wm

APP='org.example.neutral'
def ui(view, nodes, **kw):
    return dict(view=format(view,'064x'),device='play',apps=[APP],package=APP,internet=True,nodes=nodes,**kw)
FEED=[dict(label='Open panel',x=800,y=500,clickable=True)]
PANEL=FEED+[dict(label='Entry',x=400,y=880,editable=True,focused=False)]
class CausalReceipt(unittest.TestCase):
    def test_lineage_and_pending_on_unchanged_or_empty_frames(self):
        e=Evidence();a=dict(id='one',target='tap')
        self.assertIsNone(e.start(a,ui(1,FEED),1))
        e.receipt(a,dict(ok=True),2)
        self.assertIsNone(e.observe({},ui(2,PANEL),3))
        self.assertIsNone(e.observe({'afterReceipt':'other'},ui(2,PANEL),4))
        self.assertIsNone(e.observe({'afterReceipt':'one'},ui(3,[]),5))
        self.assertIsNone(e.observe({'afterReceipt':'one'},ui(4,FEED),600))
        self.assertEqual(e.current['status'],'input accepted; effect pending')
        self.assertIn('still matches',e.current['observation'])
        event=e.observe({'afterReceipt':'one'},ui(5,PANEL),601)
        self.assertEqual(event['operation'],'one')
        self.assertEqual(event['confidence'],'observed change')
        self.assertIn('Intended outcome not established',event['observation'])
        self.assertIsNone(e.observe({'afterReceipt':'one'},ui(6,PANEL),602))
    def test_no_change_does_not_block_other_input_or_thoughts(self):
        e=Evidence();e.start(dict(id='one',target='tap'),ui(1,FEED),1);e.receipt(dict(id='one',target='tap'),dict(ok=True),2)
        prior=e.start(dict(id='two',target='back'),ui(2,FEED),3)
        self.assertEqual(prior['confidence'],'unknown')
        self.assertEqual(prior['operation'],'one')
        self.assertIsNone(e.observe({'afterReceipt':'one'},ui(3,PANEL),4))
        self.assertEqual(e.detach(5)['operation'],'two')
        self.assertEqual(e.current['status'],'input outcome unknown')
    def test_actual_world_receipt_observation_and_independent_action(self):
        with tempfile.TemporaryDirectory() as t:
            w=World(Path(t)/'room.sqlite',0,portrait=True)
            try:
                w.autonomous_resident=True;w.s['phoneHeld']=True;w.handset(ui(1,FEED),1)
                uid=w.begin(dict(action='phone',target='tap',view=ui(1,FEED)['view'],input={'x':800,'y':500}),2,resident=True)
                queued=brain.resident_context(w.observe(2))['androidOperation']
                self.assertEqual(queued['activeInput']['status'],'selected; not yet dispatched')
                self.assertEqual(w.handset(ui(1,FEED),3)['command']['id'],uid)
                self.assertEqual(brain.resident_context(w.observe(3))['androidOperation']['activeInput']['status'],'dispatched; receipt pending')
                w.ack({'id':uid,'ok':True},4)
                self.assertIn('phone',w.choices(4));self.assertIn('walk',w.choices(4))
                self.assertEqual(brain.resident_context(w.observe(4))['androidOperation']['lastReceipt']['status'],'input accepted; effect pending')
                w.handset(ui(2,FEED,afterReceipt=uid),6)
                self.assertIn('phone',w.choices(6))
                self.assertEqual(w.device.action_evidence.current['status'],'input accepted; effect pending')
                w.handset(ui(3,PANEL,afterReceipt=uid),7)
                e=[x for x in w.s['residentMind']['observations'] if x.get('operation')==uid]
                self.assertEqual([x['confidence'] for x in e],['input accepted','observed change'])
                self.assertIn('not established',e[-1]['observation'])
            finally:w.db.close()
    def test_receipt_rejection_before_native_input(self):
        with tempfile.TemporaryDirectory() as t:
            w=World(Path(t)/'room.sqlite',0,portrait=True)
            try:
                w.autonomous_resident=True;w.s['phoneHeld']=True;w.handset(ui(1,FEED),1)
                uid=w.begin(dict(action='phone',target='tap',view=ui(1,FEED)['view'],input={'x':800,'y':500}),2,resident=True)
                self.assertEqual(w.handset(ui(1,FEED),3)['command']['id'],uid)
                w.ack({'id':uid,'ok':False,'inputStarted':False,'error':'Foreground changed before input'},4)
                self.assertEqual(w.s['lastOutcome']['meaning'],'not executed')
                self.assertEqual(w.s['residentMind']['observations'][-1]['confidence'],'not executed')
                self.assertTrue(any('not executed' in n['note'] for n in w.vault.search('Experience')))
            finally:w.db.close()
    def test_historical_preexecution_data_not_rewritten(self):
        old=dict(kind='action attempt',action='phone',target='tap',confidence='observed failure',observation='The Android view changed. Look again.')
        self.assertEqual(historical_event(old)['confidence'],'not executed')
        self.assertEqual(old['confidence'],'observed failure')
        self.assertEqual(wm.experience_review({'observations':[old]})[0]['evidence'][0]['confidence'],'not executed')
