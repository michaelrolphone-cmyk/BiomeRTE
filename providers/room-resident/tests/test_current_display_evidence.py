import io,json,tempfile,unittest
from pathlib import Path
from copy import deepcopy
from PIL import Image,ImageDraw
import resident_decision_state as state
import resident_prompt as prompt
import resident_progress as progress
from resident_action_evidence import Evidence
from resident_grounding import labelled_parts
from test_resident_action_evidence import ui,FEED,PANEL
from world import World

def jpeg(second=False):
    im=Image.new('RGB',(100,180),'white')
    ImageDraw.Draw(im).rectangle((55 if second else 5,90,85 if second else 35,120),fill='black')
    out=io.BytesIO();im.save(out,format='JPEG');return out.getvalue()

def paired(seq,rows=FEED,**kw):
    result=ui(seq,rows,frameSequence=seq,bridgeInstance='instance',captureState='current',
              capturedAt=seq,width=100,height=180)
    result.update(kw);return result

class CurrentDisplayEvidence(unittest.TestCase):
    def test_nonstart_and_unknown_take_precedence_over_transport_ok(self):
        for data,status in ((dict(inputStarted=False),'not executed'),(dict(uncertain=True),'input outcome unknown')):
            e=Evidence()
            action=dict(id='op',target='tap')
            e.start(action,paired(1),1)
            e.receipt(action,dict(data,ok=True),2)
            self.assertIsNone(e.observe(dict(afterReceipt='op'),paired(3,PANEL),3))
            self.assertEqual(e.current['status'],status)

    def test_room_to_application_retains_only_comparable_native_facts(self):
        from phone_control import ROOM
        action=dict(id='open-app',target='open')
        e=Evidence()
        e.start(action,paired(1,[],package=ROOM),1)
        e.receipt(action,dict(ok=True),2)
        tag=dict(afterReceipt=action['id'])
        self.assertIsNone(e.observe(tag,paired(3,bridgeInstance='different'),3))
        after=paired(4)
        event=e.observe(tag,after,4)
        self.assertEqual(event['changed'],['package'])
        self.assertFalse(event['before']['controlsAvailable'])
        self.assertEqual(event['screenChanges'],dict(beforePackage=ROOM,afterPackage=after['package']))

    def test_direct_display_and_speech_have_distinct_receipts_without_worker(self):
        from resident_grounding import active_projection
        receipt=dict(operation='touch',target='tap',status='not executed')
        ctx=dict(android=dict(package='example',online=True,captureState='current',nodes=FEED),
                 androidOperation=dict(lastReceipt=receipt),available=dict(phone=['tap']),
                 recentDecisions=dict(last=dict(action='text',result='delivered')))
        projected=active_projection(ctx)
        screen=state.display_context(projected)
        self.assertEqual(screen['lastInputReceipt']['status'],'not executed')
        self.assertIn('tap',screen['directInput']['targets'])
        self.assertIn('message only',projected['recentDecisions']['last']['effectScope'])
        self.assertNotIn('effectScope',ctx['recentDecisions']['last'])

    def test_same_app_no_new_goal_receipt_grounded_adjacent_to_actual_image(self):
        op=dict(goalId='a',goalRevision=2,operation='touch',action='phone',target='tap',
                status='operation-complete',executed=True,effect='unknown',goalOutcome='unverified',
                deviceEvidence=dict(status='input accepted; effect pending',observedAt=7,visualComparison={'pixelsDiffer':True}))
        d=dict(android=dict(package='org.example.neutral',captureState='current'),
               sensorimotorRouting=dict(mode='sensenova'),ownerRequests=dict(current=dict(goal='Find a reference',ids=[3])),
               novaGoal=dict(id='a',revision=2,state='yielded',goal='Open the panel'),
               decisionEvidence=dict(android=dict(package='org.example.neutral',goalComparison=dict(focusComparison={'org.example.neutral':'focused'})),
                   delegation=dict(lastOperation=op,latestReport=dict(goalId='a',goalRevision=2,observationSource='model selection report',
                       status='no-action-selected',executed=False),delivery='Executed; result unverified')))
        original=deepcopy(d)
        label=labelled_parts([dict(type='text',text='Android screen')],d)[0]['text']
        v=json.loads(label.strip().split('\n')[-1])
        self.assertEqual(v['ownerRequest']['goal'],'Find a reference')
        self.assertEqual(v['lastPhoneReceipt']['operation'],'touch')
        self.assertTrue(v['lastPhoneReceipt']['linkedObservation']['visualComparison']['pixelsDiffer'])
        self.assertFalse(v['lastSelectionReport']['executed'])
        self.assertNotIn('directInput',v);self.assertNotIn('possiblePrerequisites',v)
        self.assertEqual(d,original)
        d['decisionEvidence']['delegation']['operationScope']='historical'
        self.assertNotIn('lastPhoneReceipt',state.display_context(d))
        d['android']['stale']=True
        self.assertNotIn('lastPhoneReceipt',labelled_parts([dict(type='text',text='Android screen')],d)[0]['text'])
    def test_compact_screen_vocabulary_retains_selected_and_distinct_labels(self):
        rows=[dict(label='opaque'+str(i),x=i*10,y=20,clickable=True,editable=False,focused=False) for i in range(8)]
        rows.extend([dict(label='Document',x=300,y=800,selected=True),dict(label='Export',x=500,y=800),dict(label='Preview',x=700,y=800),dict(label='Preview',x=700,y=800)])
        original=deepcopy(rows)
        chosen,over=prompt.android_node_page(rows,800,set())
        names=set(over['labels'])
        self.assertIn('Export',names);self.assertIn('Document',over['selectedLabels']);self.assertIn('Preview',names)
        self.assertEqual(over['distinctLabelCount'],11);self.assertNotIn('clickableLabels',over)
        self.assertTrue(chosen)
        self.assertEqual(rows,original)
        self.assertLessEqual(prompt.size(over)+sum(prompt.size(r)+1 for r in chosen),800)
    def test_exact_paired_visual_change_not_goal_success_and_later_semantic_change(self):
        e=Evidence();a=dict(id='op',target='tap')
        before=paired(1);e.start(a,before,1,jpeg())
        e.receipt(a,dict(ok=True),2)
        self.assertIsNone(e.observe(dict(afterReceipt='other'),paired(3),3,jpeg(True)))
        self.assertIsNone(e.observe(dict(afterReceipt='op'),paired(3,bridgeInstance='different'),3,jpeg(True)))
        self.assertIsNone(e.observe(dict(afterReceipt='op'),paired(3,blocked='private'),3,jpeg(True)))
        self.assertNotIn('visualComparison',e.current)
        self.assertIsNone(e.observe(dict(afterReceipt='op'),paired(4),4,jpeg()))
        self.assertFalse(e.current['visualComparison']['pixelsDiffer'])
        event=e.observe(dict(afterReceipt='op'),paired(5),5,jpeg(True))
        self.assertEqual(event['confidence'],'observed visual difference')
        self.assertTrue(event['visualComparison']['pixelsDiffer'])
        self.assertEqual(event['status'],'input accepted; effect pending')
        self.assertEqual(event['visualComparison']['before']['frameSequence'],1)
        self.assertEqual(event['visualComparison']['after']['frameSequence'],5)
        row=dict(operation='op',action='phone',effect='unknown',goalOutcome='unverified');progress.join(row,event)
        self.assertEqual(row['effect'],'unknown');self.assertEqual(row['goalOutcome'],'unverified')
        self.assertTrue(row['deviceEvidence']['visualComparison']['pixelsDiffer'])
        later=e.observe(dict(afterReceipt='op'),paired(6,PANEL),6,jpeg(True))
        self.assertEqual(later['confidence'],'observed change')
        self.assertNotEqual(later['eventId'],event['eventId'])
        self.assertEqual(later['visualComparison']['after']['frameSequence'],5)
        self.assertIsNone(e.observe(dict(afterReceipt='op'),paired(7,PANEL),7,jpeg(True)))
    def test_actual_world_dispatch_and_receipt_join(self):
        with tempfile.TemporaryDirectory() as t:
            w=World(Path(t)/'room.sqlite',0,portrait=True)
            try:
                w.autonomous_resident=True;w.s['phoneHeld']=True
                w.handset(paired(1),1,jpeg())
                uid=w.begin(dict(action='phone',target='tap',view=paired(1)['view'],input={'x':800,'y':500}),2,resident=True)
                sample=paired(2,view=paired(1)['view'])
                self.assertEqual(w.handset(sample,3,jpeg())['command']['id'],uid)
                w.ack({'id':uid,'ok':True},4)
                w.handset(paired(5,afterReceipt=uid),5,jpeg(True))
                v=w.device.action_evidence.current
                self.assertTrue(v['visualComparison']['pixelsDiffer'])
                self.assertEqual(v['status'],'input accepted; effect pending')
                w.handset(paired(6,PANEL,afterReceipt=uid),6,jpeg(True))
                events=[e for e in w.s['residentMind']['observations'] if e.get('operation')==uid and e.get('kind')=='device observation']
                self.assertEqual([e['confidence'] for e in events],['observed visual difference','observed change'])
            finally:w.db.close()
