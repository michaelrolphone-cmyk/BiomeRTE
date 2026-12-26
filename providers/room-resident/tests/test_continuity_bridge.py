import copy,json,pathlib,tempfile,threading,unittest
from world import World
import brain,resident_working_memory as wm,resident_continuity as continuity
import resident_experience as experience

class Architecture(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory()
  self.path=pathlib.Path(self.tmp.name)/'room.sqlite'
  self.w=World(self.path,10,portrait=True,silk=True)
  self.w.autonomous_resident=True
 def tearDown(self):
  self.w.db.close();self.tmp.cleanup()
 def obs(self,now=11):return copy.deepcopy(self.w.observe(now))
 def incoming(self,text,nonce,now=10,sender='owner'):
  return self.w.inbox(text,nonce,now,sender=sender)
 def send(self,obs,op,refs=None,text='A neutral answer.',now=12,addressed=None):
  d=dict(action='text',text=text)
  if refs is not None:d['replyToMessageIds']=refs
  if addressed is not None:d['addressedTo']=addressed
  return self.w.resident_correspondence(d,obs,now,operation=op,thought=op+'-thought')
 def test_perception_and_unrelated_coach_reply_never_erase_owner_question(self):
  owner=self.incoming('What is on the table?','owner-query-one')
  original=self.obs()
  with self.w.db:self.w.acknowledge_room_observation(original['incomingMessages'],thought='perceiver',now=11)
  coach=self.incoming('Good morning.','coach-hello-one',11.5,sender='coach')
  coach_obs=self.obs(12)
  result=self.send(coach_obs,'coach-reply',[coach],text='Good morning.',addressed=['coach'])
  self.assertTrue(result['ok'])
  turn=self.obs(12.1)['roomTurns']
  self.assertIn(owner,turn['unlinkedIncomingIds'])
  self.assertNotIn(coach,turn['unlinkedIncomingIds'])
  self.assertEqual(turn['replyReceipts'][str(coach)],[result['messageId']])
  result=self.send(original,'owner-reply',[owner],addressed=['owner'],now=13)
  self.assertTrue(result['ok']) # original observed question, unrelated newer greeting
  self.assertEqual(result['replyToMessageIds'],[owner]);self.assertEqual(result['recipientRoles'],['owner','coach'])
  self.assertEqual(result['addressedTo'],['owner'])
  self.assertEqual(self.obs(13)['roomTurns']['unlinkedIncomingIds'],[])
  history=self.w.thread()
  self.assertEqual(history[-1]['author'],'resident');self.assertEqual(history[-1]['replyToMessageIds'],[owner])
  self.assertEqual(history[-1]['addressedTo'],['owner'])
  self.assertEqual(history[0]['author'],'owner')
  self.assertEqual(history[0]['linkedResidentReplyIds'],[result['messageId']])
 def test_parallel_reply_receipts_and_intentional_followup(self):
  mid=self.incoming('What color is it?','owner-query-two')
  snap=self.obs();barrier=threading.Barrier(2);outcomes=[]
  def worker(n):
   barrier.wait(timeout=4)
   outcomes.append((n,self.send(snap,'reply-'+str(n),[mid])))
  a=threading.Thread(target=worker,args=(1,));b=threading.Thread(target=worker,args=(2,));a.start();b.start();a.join(5);b.join(5)
  self.assertEqual(len(outcomes),2)
  self.assertEqual(sum(r['ok'] for _,r in outcomes),1)
  success=next((n,r) for n,r in outcomes if r['ok'])
  failure=next((n,r) for n,r in outcomes if not r['ok'])
  self.assertEqual(self.send(snap,'reply-'+str(success[0]),[mid]),success[1])
  self.assertEqual(self.send(snap,'reply-'+str(failure[0]),[mid]),failure[1])
  self.assertEqual(self.w.db.execute("SELECT count(*) FROM messages WHERE sender='resident'").fetchone()[0],1)
  # Same wording is allowed when the resident already observed the earlier
  # linked reply, and spontaneous repetitions are not blocked by content.
  fresh=self.obs(13)
  self.assertTrue(self.send(fresh,'intentional',[mid],now=14)['ok'])
  self.assertTrue(self.send(fresh,'new-conversation',now=15)['ok'])
  self.assertEqual(self.w.db.execute("SELECT count(*) FROM messages WHERE sender='resident'").fetchone()[0],3)
  self.w.db.close();self.w=World(self.path,16,portrait=True,silk=True);self.w.autonomous_resident=True
  self.assertEqual(len(self.obs(16)['roomTurns']['replyReceipts'][str(mid)]),2)
 def test_self_and_unobserved_source_are_not_incoming(self):
  owner=self.incoming('Hello','owner-hello-one')
  first=self.send(self.obs(),'first',[owner])
  snapshot=self.obs()
  with self.assertRaises(ValueError):self.send(snapshot,'to-self',[first['messageId']])
  new=self.incoming('Another question','owner-query-three',13)
  with self.assertRaises(ValueError):self.send(snapshot,'unobserved',[new],now=14)
  self.assertEqual(self.w.db.execute("SELECT count(*) FROM messages WHERE sender='resident'").fetchone()[0],1)
 def test_incoming_message_does_not_end_independent_body_or_android_action(self):
  op=self.w.begin(dict(action='wait',seconds=20),11,resident=True)
  self.incoming('An unrelated remark','owner-remark-one',12)
  self.assertEqual(self.w.s['activity']['id'],op)
  self.w.tick(40)
  ui=dict(view='a'*64,device='play',apps=['org.example.fixture'],package='org.example.fixture',internet=True,
          nodes=[dict(label='Neutral',clickable=True,x=200,y=300,bounds=[100,200,300,400])])
  self.w.s['phoneHeld']=True
  self.w.handset(ui,41)
  op=self.w.begin(dict(action='phone',target='tap',view=ui['view'],input=dict(x=200,y=300)),42,resident=True)
  self.assertEqual(self.w.handset(ui,43)['command']['id'],op)
  self.incoming('Second unrelated remark','owner-remark-two',44)
  self.assertEqual(self.w.s['activity']['id'],op)
  self.w.ack(dict(id=op,ok=True),45)
  self.assertEqual(self.w.s['lastOutcome']['id'],op)
 def test_shared_per_item_model_records_parallel_and_revisable(self):
  mid=self.incoming('Neutral suggestion','owner-suggestion')
  mind=self.w.s.setdefault('residentMind',{})
  snap=self.obs()
  wm.apply(mind,{'continuityUpdates':[dict(kind='desire',content='Explore the room.',sourceMessageIds=[mid])]},snap,1,'a',12)
  first=next(iter(continuity.get(mind)['items']))
  wm.apply(mind,{'continuityUpdates':[dict(kind='concern',content='A question worth considering.') ]},snap,4,'b',12.1)
  self.assertEqual(len(continuity.get(mind)['items']),2) # independent additions
  shared=self.obs(13)
  wm.apply(mind,{'continuityUpdates':[dict(id=first,content='Explore the desk.') ]},shared,2,'c',14)
  wm.apply(mind,{'continuityUpdates':[dict(id=first,content='Explore the window.') ]},shared,3,'d',14.1)
  self.assertEqual(continuity.get(mind)['items'][first]['content'],'Explore the desk.')
  self.assertEqual(continuity.get(mind)['alternatives'][first][0]['proposal']['content'],'Explore the window.')
  newer=self.obs(15)
  wm.apply(mind,{'continuityUpdates':[dict(id=first,archive=True)]},newer,1,'e',16)
  wm.apply(mind,{'continuityUpdates':[dict(id=first,archive=False,content='Explore the room again.') ]},self.obs(17),4,'f',18)
  self.assertFalse(continuity.get(mind)['items'][first]['archived'])
  self.assertEqual(continuity.get(mind)['items'][first]['content'],'Explore the room again.')
  expected=None
  for lane,depth in enumerate(('quick','reflect','critical','deep'),1):
   o=self.obs(19);o.update(thinkingDepth=depth,thoughtLane=lane,learningPass=depth=='deep')
   body,_,ctx,_=brain.resident_payload(dict(model='local',vision=False,personality=''),o,None,None,None,'local',None)
   self.assertIn('continuityUpdates',body['response_format']['json_schema']['schema']['properties'])
   self.assertIn('room_message',ctx['available']);self.assertIn('think',ctx['available'])
   if expected is None:expected=ctx['continuity']
   self.assertEqual(ctx['continuity'],expected)
  with self.w.db:self.w.persist()
  self.w.db.close();self.w=World(self.path,20,portrait=True,silk=True);self.w.autonomous_resident=True
  self.assertEqual(continuity.get(self.w.s['residentMind'])['items'][first]['content'],'Explore the room again.')
 def test_model_request_disposition_and_authoritative_correction(self):
  owner=self.incoming('Inspect the book.','owner-request-one')
  mind=self.w.s.setdefault('residentMind',{})
  obs=self.obs()
  i=wm.apply(mind,{'currentRequest':{'messageId':owner,'request':'Inspect the book.'},
              'intention':{'description':'Inspect a book','sourceMessageIds':[owner]}},obs,1,'initial',12)
  coach=self.incoming('Inspect the lamp instead.','coach-request-one',13,sender='coach')
  obs=self.obs(14)
  wm.apply(mind,{'inputInterpretations':[dict(messageId=coach,kind='correction',meaning='Alternative suggestion',revisesMessageIds=[owner],requestMeaning='Inspect a lamp.')]},obs,2,'coach',15)
  self.assertEqual(wm.request_view(mind,obs)['current']['goal'],'Inspect the book.')
  wm.apply(mind,{'retireIntentions':[i]},self.obs(16),3,'retire',17)
  self.assertEqual(wm.request_view(mind,obs)['current']['goal'],'Inspect the book.') # retirement isn't proof
  self.assertEqual(wm.apply(mind,{'intention':{'id':i,'reactivate':True}},self.obs(18),4,'restore',19),i)
  wm.apply(mind,{'requestNotes':[dict(messageId=owner,note='I consider this addressed.',state='resolved')]},self.obs(20),2,'settle',21)
  view=wm.request_view(mind,obs)
  self.assertIsNone(view['current'])
  self.assertEqual(view['lastSetAside']['ids'],[owner])
  wm.apply(mind,{'requestNotes':[dict(messageId=owner,note='I reconsider this.',state='open')]},self.obs(22),1,'reconsider',23)
  self.assertEqual(wm.request_view(mind,obs)['current']['ids'],[owner])
 def test_actual_ring_light_and_ambient_energy_evidence(self):
  # Real simulator action, not fabricated before/after receipt.
  w=self.w
  old=copy.deepcopy(w.s['ringLight'])
  decision=dict(action='ring_light',target='set',brightness=.35)
  obs=self.obs()
  op=w.begin(decision,11,resident=True)
  with w.db:experience.decision_record(w.db,dict(id='prediction-fixture',operation=op,at=11,action='ring_light',target='set',expectedEffect='Change brightness',result='started'),obs,decision)
  w.tick(100)
  actual=[e for e in experience.review(w.db,0,100000)['events'] if e.get('operation')==op and e.get('kind')=='action result']
  self.assertEqual(len(actual),1)
  self.assertEqual(actual[0]['worldBefore']['ringLight'],old)
  self.assertEqual(actual[0]['worldAfter']['ringLight'],w.s['ringLight'])
  self.assertNotIn('expectedEffect',actual[0])
  predicted=next(e for e in experience.review(w.db,0,100000)['events'] if e.get('operation')==op and e.get('kind')=='decision and dispatch result')
  self.assertEqual(predicted['expectedEffect'],'Change brightness')
  self.assertIn('ringLight',experience.physical_effect(actual[0])['changes'])
  before={'objects':{'neutral_fixture':[0,0,0]},'hairSet':{'right_back':'drape'},'energy':.5}
  after={'objects':{'neutral_fixture':[1,0,0]},'hairSet':{'right_back':'lift'},'energy':.4}
  effect=experience.physical_effect(dict(kind='action result',action='move_object',worldBefore=before,worldAfter=after))
  self.assertIn('objects',effect['changes']);self.assertIn('hairSet',effect['changes'])
  self.assertIn('energy',effect);self.assertNotIn('energy',effect['changes'])
  ambient=experience.physical_effect(dict(kind='action result',action='move_object',worldBefore=before,worldAfter=dict(before,energy=.4)))
  self.assertEqual(ambient['status'],'unchanged')
 def test_advisory_revision_does_not_invalidate_real_delivery(self):
  import resident_turns
  owner=self.incoming('Neutral question','advisory-revision')
  obs=self.obs()
  resident_turns.apply(self.w.s.setdefault('residentMind',{}),{'turnUpdates':[dict(messageId=owner,state='deferred')]},obs)
  self.assertTrue(self.send(obs,'explicit-source',[owner])['ok'])
  self.assertEqual(self.w.query_context('message:'+str(owner))['record']['linkedResidentReplyIds'],[self.w.s['lastRoomOutcome']['messageId']])
 def test_exact_perception_gap_and_restart(self):
  first=self.incoming('Old question','gap-first')
  second=self.incoming('New question','gap-second',11)
  snapshot=self.obs(12)
  with self.w.db:
   self.w.acknowledge_room_observation([m for m in snapshot['incomingMessages'] if m['id']==second],thought='later',now=12)
   self.w.persist()
  self.assertEqual(self.w.s['readThrough'],second)
  self.assertEqual([m['id'] for m in self.w.pending_room_messages()],[first])
  self.assertTrue(self.obs(13)['unread'])
  self.w.db.close();self.w=World(self.path,14,portrait=True,silk=True);self.w.autonomous_resident=True
  self.assertEqual([m['id'] for m in self.w.pending_room_messages()],[first])
  self.assertEqual(self.w.query_context('message:'+str(first))['record']['text'],'Old question')
 def test_measured_projection_retains_exact_message_and_continuity(self):
  first=self.incoming('Earlier detail '*100,'large-first')
  second=self.incoming('Newest question','new-second',11)
  ctx={'incomingMessages':[{'id':first,'text':'Earlier detail '*100},{'id':second,'text':'Newest question'}]}
  self.assertEqual(continuity.visible_message_bodies(ctx),[first,second])
  self.assertGreater(continuity.omit_details(ctx,500),500)
  self.assertEqual(continuity.visible_message_bodies(ctx),[second])
  self.assertEqual(ctx['incomingMessages'][0]['contextLookupId'],'message:'+str(first))
  self.assertEqual(self.w.query_context('message:'+str(first))['record']['text'],'Earlier detail '*100)
  self.assertEqual([m['id'] for m in self.w.pending_room_messages()],[first,second])
 def test_real_hair_action_produces_actual_causal_diff(self):
  self.w.s['hair']='HairLoose'
  op=self.w.begin(dict(action='groom',target='right_back_drape'),11,resident=True)
  self.w.tick(11+self.w.s['activity']['duration']+.1)
  event=next(e for e in experience.review(self.w.db,0,100000)['events'] if e.get('operation')==op and e.get('kind')=='action result')
  self.assertNotEqual(event['worldBefore']['hairSet'],event['worldAfter']['hairSet'])
  self.assertEqual(event['worldAfter']['hairSet']['right_back'],'drape')
  self.assertIn('hairSet',experience.physical_effect(event)['changes'])
 def test_provider_measured_capacity_controls_projection(self):
  from types import SimpleNamespace
  from unittest.mock import patch
  import thought_budget
  self.incoming('Earlier'+' detail'*10000,'capacity-test-old')
  latest=self.incoming('Newest question','capacity-test-new',11)
  snapshot=self.obs(12)
  snapshot.update(thinkingDepth='quick',thoughtLane=1,requestedReasoningTokens=0)
  pool=thought_budget.SharedContext(lambda _:None,threading.Event())
  svc=SimpleNamespace(thought_budget=pool,world=self.w,brain={},data=None)
  delivered=[];dispatch=[]
  def measure(body):
   # Fixture provider's exact measurement of this complete serialized body.
   return (10000,2000+sum(len(json.dumps(x['content'])) for x in body['messages'])//4)
  def finish(body,*args):
   delivered.append(copy.deepcopy(body));return {'operation':{'action':'wait'}}
  with patch.object(thought_budget,'measure',side_effect=measure),patch.object(brain,'complete_deliberation',side_effect=finish):
   brain.resident_choose(dict(model='neutral',slot=False,vision=False,personality=''),{},service=svc,
    refresh=lambda:{'observation':copy.deepcopy(snapshot),'device':None,'eyes':None,'screen':None},on_dispatch=dispatch.append)
  self.assertLessEqual(measure(delivered[0])[1]+thought_budget.FINAL_RESERVE,10000)
  self.assertIn(latest,dispatch[0]['observation']['transportObservedMessageIds'])
  self.assertNotIn(snapshot['incomingMessages'][0]['id'],dispatch[0]['observation']['transportObservedMessageIds'])
  self.assertEqual(pool.snapshot()['reserved'],0)
 def test_large_catalog_pages_without_deleting_or_claiming_perception(self):
  first=self.incoming('Old message','catalog-first')
  latest=self.incoming('Newest message','catalog-last',12)
  ctx={'incomingMessages':[{'id':first,'contentOmitted':True},{'id':latest,'contentOmitted':True}]}
  self.assertGreater(continuity.omit_details(ctx,1),0)
  self.assertEqual(ctx['contextProjection']['catalogs']['message']['reference'],'catalog:message:0')
  self.assertEqual([m['id'] for m in self.w.pending_room_messages()],[first,latest])
  receipt=self.w.query_context('catalog:message:0')
  self.assertEqual([r['id'] for r in receipt['record']['items']],[first,latest])
  view={'actionFeedback':[{'contextReceipt':receipt}]}
  self.assertGreater(continuity.omit_details(view,1),0)
  self.assertEqual(receipt['record']['nextAfter'],first)
  self.assertEqual([r['id'] for r in self.w.query_context('catalog:message:'+str(first))['record']['items']],[latest])
 def test_legacy_watermark_migrates_without_invented_receipt(self):
  import sqlite3
  first=self.incoming('Legacy item','legacy-migration')
  self.w.s['readThrough']=first
  with self.w.db:
   self.w.db.execute('DROP TABLE room_perception_legacy')
   self.w.persist()
  self.w.db.close();self.w=World(self.path,14,portrait=True,silk=True);self.w.autonomous_resident=True
  self.assertEqual(self.w.pending_room_messages(),[])
  meta=self.w.query_context('message:'+str(first))['record']
  self.assertIn('legacy read-through',meta['perceptionSource'])
  self.assertIsNone(self.w.db.execute('SELECT message FROM room_perception WHERE message=?',(first,)).fetchone())
  new=self.incoming('New item','legacy-new',15)
  self.assertEqual([m['id'] for m in self.w.pending_room_messages()],[new])
if __name__=='__main__':unittest.main()
