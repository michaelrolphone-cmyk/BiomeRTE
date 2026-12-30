import copy,json,pathlib,tempfile,unittest
from world import World
import brain,resident_experience as history,resident_interface,resident_reset
from resident_action_evidence import Evidence
from unittest.mock import patch

class ExperienceHistory(unittest.TestCase):
 def test_all_events_survive_history_window_and_restart(self):
  with tempfile.TemporaryDirectory() as td:
   path=pathlib.Path(td)/'room.sqlite';w=World(path,10,portrait=True)
   try:
    import purpose
    for i in range(87):
     purpose.resident_event(w.s,dict(kind='action result',operation='op'+str(i),action='phone',confidence='not executed' if i%2 else 'input accepted',at=i,observation='Recorded result '+str(i)))
     with w.db:w.persist()
    self.assertEqual(len(w.s['residentMind']['observations']),24)
    self.assertEqual(w.db.execute('select count(*) from resident_experience_events').fetchone()[0],87)
   finally:w.db.close()
   w=World(path,100,portrait=True)
   try:
    mind=w.s['residentMind'];seen=[]
    while len(seen)<87:
     rv=history.review(w.db,mind.get('experienceCursor',0),1800)
     seen.extend(e['id'] for e in rv['events']);history.advance(mind,rv)
    self.assertEqual(seen,list(range(1,88)))
    self.assertEqual({e['confidence'] for e in history.review(w.db,0,100000)['events']},{'not executed','input accepted'})
   finally:w.db.close()

 def test_causal_device_change_action_and_skill_provenance(self):
  with tempfile.TemporaryDirectory() as td:
   w=World(pathlib.Path(td)/'room.sqlite',10,portrait=True);w.autonomous_resident=True
   try:
    ui=dict(package='org.example.reader',device='play',apps=['org.example.reader'],internet=True,view='a'*64,nodes=[dict(label='Open',clickable=True,x=200,y=300,bounds=[100,200,300,400])])
    w.handset(ui,11)
    self.assertNotIn('phone',w.observe(11)['available'])
    w.s['phoneHeld']=True
    obs=w.observe(11)
    d=dict(action='phone',target='tap',input=dict(x=200,y=300),view=ui['view'],intent='Open control')
    op=w.begin(d,12,resident=True)
    with w.db:history.decision_record(w.db,dict(id='thought',operation=op,at=12,action='phone',target='tap',result='started',intent='Open control'),obs,d)
    self.assertEqual(w.handset(ui,13)['command']['id'],op);w.ack(dict(id=op,ok=True),14)
    after=dict(ui,view='b'*64,afterReceipt=op,nodes=[dict(label='Back',clickable=True,x=100,y=100,bounds=[50,50,150,150])])
    w.handset(after,15)
    rv=history.review(w.db,0,100000);events=[e for e in rv['events'] if e.get('operation')==op]
    self.assertEqual(len(events),3)
    self.assertEqual(events[0]['android']['targetControls'][0]['label'],'Open')
    self.assertEqual(events[-1]['screenChanges']['added'][0]['label'],'Back')
    self.assertEqual(events[-1]['screenChanges']['removed'][0]['label'],'Open')
    self.assertEqual(events[-1]['confidence'],'observed change')
    self.assertEqual(events[1]['confidence'],'input accepted')
    note=dict(title='Opening controls',kind='skill',body='Choose a visible control and verify the destination actually changes.',experienceRefs=[e['id'] for e in events])
    with w.db:
     result=w.vault.apply(dict(action='memory',target='save',note=note),16);history.link_note(w.db,result,note)
    w.db.close();w=World(pathlib.Path(td)/'room.sqlite',17,portrait=True)
    o=w.observe(17);o.update(thinkingDepth='quick')
    brain.resident_learning_context(w,o,'control','quick')
    self.assertEqual(o['learnedSkills'][0]['experienceRefs'],note['experienceRefs'])
    self.assertIn('verify the destination',o['learnedSkills'][0]['note'])
   finally:w.db.close()

 def test_learning_pass_purpose_and_nonphysical_schema(self):
  with tempfile.TemporaryDirectory() as td:
   w=World(pathlib.Path(td)/'room.sqlite',10,portrait=True)
   try:
    with w.db:history.put(w.db,dict(kind='action result',action='switch_lamp',before={'lamp':False},after={'lamp':True},confidence='observed',at=11))
    obs=w.observe(12);obs.update(learningPass=True,thinkingDepth='deep',thoughtLane=4)
    brain.resident_learning_context(w,obs,'','deep')
    body,guide,ctx,content=brain.resident_payload(dict(model='local',vision=False,personality=''),obs,None,None,None,'local',None)
    self.assertIn('retrospective learning',ctx['experienceReview']['purpose'])
    self.assertEqual(ctx['experienceReview']['history']['events'][0]['records'][0]['physicalEffect']['changes']['lamp']['after'],True)
    spec=body['response_format']['json_schema']['schema'];actions={a for variant in spec['properties']['operation']['oneOf'] for a in variant['properties']['action']['enum']}
    self.assertTrue({'memory','review_experience','room_message','walk','think','context_lookup'}.issubset(actions))
    obs.pop('learningPass');obs['available']['phone']=['tap'];body,guide,ctx,content=brain.resident_payload(dict(model='local',vision=False,personality=''),obs,None,None,None,'local',None)
    actions={a for variant in body['response_format']['json_schema']['schema']['properties']['operation']['oneOf'] for a in variant['properties']['action']['enum']}
    self.assertIn('phone',actions);self.assertIn('walk',actions)
    pending=[dict(topic='Other decision',depth='quick')]*3
    plan=brain.resident_attention_plan(pending,{}, {},4,learning_lane=3)
    self.assertEqual(plan[-1][2],'deep');self.assertEqual(len(pending),1)
   finally:w.db.close()

 def test_all_thoughts_share_interruption_history_and_relevant_earlier_activity(self):
  with tempfile.TemporaryDirectory() as td:
   w=World(pathlib.Path(td)/'room.sqlite',10,portrait=True);w.autonomous_resident=True
   try:
    before=dict(package='org.example.editor',device='play',apps=['org.example.editor','org.biomerte.room'],internet=True,view='a'*64,nodes=[dict(label='Next',clickable=True,x=200,y=300,bounds=[100,200,300,400])])
    w.s['phoneHeld']=True  # Perceive the editor before attempting to interact.
    w.handset(before,11);obs=w.observe(11)
    d=dict(action='phone',target='tap',input=dict(x=200,y=300),view=before['view'],intent='Continue editing')
    with w.db:history.decision_record(w.db,dict(id='editor',at=11,action='phone',target='tap',result='not executed',feedback='Android view changed',intent='Continue editing'),obs,d)
    w.phone_seen=11;w.frame_seen=11
    # A photo and an incoming handset frame cannot foreground Room. The
    # externally observed transition still belongs in interruption history.
    w.begin(dict(action='photo',target='front'),12,resident=True)
    self.assertIsNone(w.handset(before,12.1)['command'])
    self.assertIsNone(w.handset(before,12.2)['command'])
    after=dict(before,package='org.biomerte.room',view='b'*64,nodes=[dict(label='Camera',clickable=True,x=100,y=100,bounds=[50,50,150,150])])
    w.handset(after,12.3)
    rows=history.review(w.db,0,100000)['events']
    requests=[r for r in rows if r['kind']=='native foreground return requested']
    self.assertFalse(requests)
    changes=[r for r in rows if r['kind']=='foreground transition']
    self.assertEqual(len(changes),1)
    self.assertEqual(changes[0]['before']['package'],'org.example.editor')
    self.assertEqual(changes[0]['after']['package'],'org.biomerte.room')
    expected=None
    for depth in ('quick','reflect','critical','deep'):
     o=w.observe(12.4);o.update(thinkingDepth=depth,resourceBudget={'capacity':32768})
     brain.resident_learning_context(w,o,'editor',depth)
     body,guide,ctx,content=brain.resident_payload(dict(model='local',vision=False,personality=''),o,None,None,None,'local',None)
     continuity=ctx['activityContinuity']
     self.assertTrue(any(r['kind']=='foreground transition' for r in continuity['recent']))
     self.assertTrue(any(r.get('outcome')=='not executed' and r.get('observedApp')=='org.example.editor' for r in continuity['recent']+continuity['relatedEarlier']))
     if expected is None:expected=continuity
     else:self.assertEqual(continuity,expected)
    o=w.observe(12.4);o.update(thinkingDepth='deep',learningPass=True,resourceBudget={'capacity':32768})
    brain.resident_learning_context(w,o,'editor','deep')
    _,_,ctx,_=brain.resident_payload(dict(model='local',vision=False,personality=''),o,None,None,None,'local',None)
    self.assertIn('activityContinuity',ctx)
    with w.db:
     for i in range(16):history.put(w.db,dict(kind='action result',action='ring_light',target='set',at=20+i,observation='changed setting'))
    result=history.activity_continuity(w.db,'org.example.editor','editor',None,1800)
    self.assertTrue(any(r.get('observedApp')=='org.example.editor' or (r.get('before') or {}).get('package')=='org.example.editor' for r in result['relatedEarlier']))
    self.assertFalse(history.foreground_transition(before,dict(after,sensitive=True),None,100))
   finally:w.db.close()

 def test_paired_history_keeps_result_with_attempt_across_pages(self):
  with tempfile.TemporaryDirectory() as td:
   w=World(pathlib.Path(td)/'room.sqlite',10,portrait=True)
   try:
    with w.db:
     history.put(w.db,dict(kind='decision and dispatch result',operation='a',at=1,action='phone',target='tap'))
     history.put(w.db,dict(kind='decision and dispatch result',operation='b',at=2,action='phone',target='tap'))
     history.put(w.db,dict(kind='action result',operation='a',at=3,action='phone',confidence='input accepted'))
     history.put(w.db,dict(kind='action result',operation='b',at=4,action='phone',confidence='not executed'))
    page=history.paired_review(w.db,0,1)
    self.assertEqual(page['events'][0]['eventRefs'],[1,3])
    self.assertEqual(page['through'],1)
    self.assertEqual(history.paired_review(w.db,1,1)['events'][0]['eventRefs'],[2,4])
    all_groups=history.paired_review(w.db,0,100000)
    history.trim_review(all_groups,1)
    self.assertEqual(all_groups['through'],1)
    self.assertEqual([e['id'] for e in history.review(w.db,0,100000)['events']],[1,2,3,4])
   finally:w.db.close()

 def test_physical_feedback_is_measured_not_assumed(self):
  row=dict(kind='action result',action='ring_light',worldBefore={'ringLight':{'on':True}},worldAfter={'ringLight':{'on':True}})
  self.assertEqual(history.physical_effect(row)['status'],'unchanged')
  row['worldAfter']={'ringLight':{'on':False}}
  self.assertEqual(history.physical_effect(row)['status'],'changed')
  self.assertEqual(history.physical_effect(dict(kind='action result',action='dance'))['status'],'unknown')

 def test_reset_cognitive_history_preserves_other_categories(self):
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td);w=World(root/'room.sqlite',10,portrait=True)
   with w.db:history.put(w.db,dict(kind='test',at=1))
   w.db.close();resident_reset.clear_history(root,['notes'])
   w=World(root/'room.sqlite',11,portrait=True)
   try:self.assertEqual(w.db.execute('select count(*) from resident_experience_events').fetchone()[0],0)
   finally:w.db.close()
