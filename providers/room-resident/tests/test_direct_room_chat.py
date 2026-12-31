import json,tempfile,unittest,copy
from pathlib import Path
from unittest.mock import patch
import brain,purpose,phone_tasks,phone_control as android
from world import World

class DirectRoomChat(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory();self.addCleanup(root.cleanup)
        self.path=Path(root.name)/'room.sqlite'
        self.w=World(self.path,10,portrait=True,silk=True)
        self.addCleanup(lambda:self.w.db.close())
        self.now=10.

    def finish(self,decision):
        uid=self.w.begin(decision,self.now)
        assert self.w.s['activity']['directRoom']
        self.now+=self.w.s['activity']['duration']+.01
        self.w.tick(self.now)
        self.assertIsNone(self.w.s['activity'])
        return uid

    def test_reads_and_replies_without_emulator_or_phone_held(self):
        w=self.w
        owner=w.inbox('How are you?','room-owner-a',self.now)
        self.assertFalse(w.online(self.now))
        self.assertFalse(w.s['phoneHeld'])
        self.assertIn('read',w.choices(self.now))
        self.assertEqual(w.observe(self.now)['conversation'],[])
        self.assertEqual(brain.directed_movement(w.observe(self.now))['action'],'read')
        self.finish(dict(action='read',target=''))
        self.assertEqual(w.s['readThrough'],owner)
        self.assertEqual(w.s['lastOutcome']['transport'],'room-direct')
        self.assertFalse(w.s['phoneHeld'])
        self.assertIn('text',w.choices(self.now))
        uid=self.finish(dict(action='text',text='I’m feeling playful today!'))
        self.assertEqual(w.thread()[-1]['text'],'I’m feeling playful today!')
        self.assertIsNone(w.phone(self.now)['command'])
        w.ack(dict(id=uid,ok=True,text='I’m feeling playful today!'),self.now)
        self.assertEqual(len(w.thread()),2)
        self.assertNotIn('text',w.choices(self.now))

    def test_external_app_and_verified_draft_are_not_touched(self):
        w=self.w;w.s['phoneHeld']=True
        ui=dict(view='a'*64,device='play',apps=['org.example.chat',android.ROOM],package='org.example.chat',
                internet=True,nodes=[dict(label='unsent friend draft',editable=True,focused=True,x=500,y=850)])
        w.handset(ui,self.now)
        owner=w.inbox('Use the chat app to reply to my friend.','owner-original',self.now)
        self.finish(dict(action='read'))
        g=dict(purpose.fresh(),goal='Use the chat app to reply to my friend.',ids=[owner],
               assignment=dict(goal='Use the chat app to reply to my friend.',ids=[owner]))
        w.s['purpose']=g
        task=phone_tasks.fresh(self.now,g['goal'],package='org.example.chat',request=owner)
        task.update(mode='general',directed=True,authorityIds=[owner],assignmentKey=purpose.assignment_key(g),
                    composerBinding=dict(package='org.example.chat',request=owner,key='draft-hash',anchors=['friend']))
        w.s['phoneTask']=task
        original=copy.deepcopy(task)
        new=w.inbox('How are you feeling?','owner-casual',self.now)
        self.finish(dict(action='read'))
        self.assertEqual(w.device.current(self.now)['package'],'org.example.chat')
        self.assertEqual(w.s['phoneTask'],original)
        uid=w.begin(dict(action='text',text='Pretty good!'),self.now)
        w.s['activity'].update(correspondence=True,dialogueOwnerId=new)
        self.assertIsNone(w.handset(ui,self.now)['command'])
        self.assertIsNone(w.phone(self.now)['command'])
        self.now+=1;w.tick(self.now)
        self.assertEqual(w.device.current(self.now)['package'],'org.example.chat')
        self.assertEqual(w.s['phoneTask'],original)
        self.assertEqual(w.s['purpose']['assignment'],g['assignment'])
        self.assertFalse(w.s['purpose']['verified'])
        self.assertNotIn(new,w.s['purpose']['incoming'])
        self.assertEqual(w.thread()[-1]['text'],'Pretty good!')
        self.assertEqual(w.db.execute('select count(*) from messages where nonce=?',(uid,)).fetchone()[0],1)

    def prepared_phone(self):
        w=self.w;w.s['phoneHeld']=True
        ui=dict(view='a'*64,device='play',apps=['org.example.chat',android.ROOM],package='org.example.chat',
                internet=True,nodes=[dict(label='Message...',editable=True,focused=False,clickable=True,x=300,y=900,bounds=[100,850,550,950])])
        w.handset(ui,self.now)
        owner=w.inbox('Reply to my friend.','original-pending',self.now)
        self.finish(dict(action='read'))
        g=dict(purpose.fresh(),goal='Reply to my friend.',ids=[owner],
               assignment=dict(goal='Reply to my friend.',ids=[owner]),tests=['Actual reply'])
        w.s['purpose']=g
        task=phone_tasks.fresh(self.now,g['goal'],package='org.example.chat',request=owner)
        task.update(mode='general',directed=True,authorityIds=[owner],assignmentKey=purpose.assignment_key(g))
        w.s['phoneTask']=task
        proposal=dict(change='continue',goal=g['goal'],tests=g['tests'],steps=['Focus the editor'],checks=[],
                      next='phone',gap='',result='proceed',checkedOperation='phone/tap',
                      checkedControl=dict(label='Message...',x=300,y=900,editable=True,clickable=True,
                                          bounds=[100,850,550,950],package='org.example.chat'),
                      checkedInput=dict(x=300,y=900))
        return owner,ui,proposal

    def read_and_reply_dialogue(self,owner_id):
        w=self.w
        self.finish(dict(action='read'))
        uid=w.begin(dict(action='text',text='I feel good today!'),self.now)
        w.s['activity'].update(correspondence=True,dialogueOwnerId=owner_id)
        self.now+=1;w.tick(self.now)
        self.assertIsNone(w.phone(self.now)['command'])
        self.assertIn(owner_id,w.s['purpose']['dialogueReceipts'])

    def test_inflight_review_survives_confirmed_dialogue_and_dispatches_fresh(self):
        w=self.w;owner,ui,proposal=self.prepared_phone()
        fresh=w.inbox('How are you feeling?','ordinary-dialogue',self.now)
        held=brain.park_for_dialogue(w,1,owner,w.device.current(self.now),proposal,'Reviewed exact editor')
        self.assertIsNotNone(held)
        self.assertEqual(brain.restore_dialogue_hold(w,held,1,self.now),'waiting')
        self.read_and_reply_dialogue(fresh)
        # A new frame of the exact same measured screen, no editor mutation.
        changed=dict(ui,view='b'*64);w.handset(changed,self.now)
        self.assertEqual(brain.restore_dialogue_hold(w,held,1,self.now),'ready')
        self.assertEqual(w.s['purpose']['phase'],'act')
        self.assertEqual(w.s['purpose']['assignment']['ids'],[owner])
        self.assertFalse(w.s['purpose']['verified'])
        with patch.object(brain,'_complete',side_effect=AssertionError('reviewed already')):
            decision=brain.choose(dict(model='local',slot=False,vision=False),w.observe(self.now))
        self.assertEqual(decision['input'],{'x':300,'y':900})
        self.assertEqual(decision['target'],'tap')
        # Through the same fresh view-binding used by the loop and World.begin.
        current=w.device.current(self.now)
        decision['view']=android.decision_view(current,current,decision)
        w.begin(decision,self.now)
        self.assertEqual(w.s['activity']['target'],'tap')
        self.assertEqual(w.s['activity']['input'],{'x':300,'y':900})

    def test_applied_plan_waits_for_pure_dialogue_and_rejects_changed_screen(self):
        w=self.w;owner,ui,proposal=self.prepared_phone()
        purpose.apply(w.s,proposal,'Reviewed',self.now)
        new=w.inbox('What do you think?','dialogue-2',self.now)
        held=brain.park_for_dialogue(w,1,owner,w.device.current(self.now))
        self.assertEqual(brain.dialogue_hold_status(w,held,1,self.now),'waiting')
        self.read_and_reply_dialogue(new)
        self.assertEqual(brain.dialogue_hold_status(w,held,1,self.now),'ready')
        other=dict(ui,view='c'*64,nodes=[dict(ui['nodes'][0],label='Other editor')])
        w.handset(other,self.now)
        self.assertEqual(brain.restore_dialogue_hold(w,held,1,self.now),'discard')
        self.assertEqual(w.s['purpose']['phase'],'plan')
        self.assertEqual(brain.dialogue_hold_status(w,held,2,self.now),'discard')

    def test_unclassified_or_new_instruction_never_resumes_old_action(self):
        w=self.w;owner,ui,proposal=self.prepared_phone()
        fresh=w.inbox('Stop that, do something else.','new-instruction',self.now)
        held=brain.park_for_dialogue(w,1,owner,w.device.current(self.now),proposal,'Reviewed')
        self.finish(dict(action='read'))
        self.assertEqual(brain.restore_dialogue_hold(w,held,1,self.now),'waiting')
        # A normal task planner aside is not an independently confirmed
        # dialogue receipt, so cannot resume the parked action.
        purpose.apply(w.s,dict(change='aside'),'No reviewed dialogue classification',self.now)
        self.assertEqual(brain.restore_dialogue_hold(w,held,1,self.now),'discard')

    def test_independent_dialogue_classification_consumes_only_exact_owner_id(self):
        w=self.w;owner,ui,proposal=self.prepared_phone()
        new=w.inbox('What do you think?','dialogue-three',self.now)
        self.finish(dict(action='read'))
        obs=w.observe(self.now)
        report=dict(speechAct='question',settled=False,quote='',more=False,assignmentRelation='dialogue',
                    newGoal='',binding='unknown',laterGoals=[])
        cfg=dict(model='local',slot=False,vision=False,personality='')
        with patch.object(brain,'_complete',side_effect=[report,dict(route='dialogue',directiveClause='')]):
            p,ok,reason=brain.deliberate(cfg,obs,None,None)
        self.assertTrue(ok,reason);self.assertTrue(p['confirmedDialogue'])
        original=copy.deepcopy(w.s['phoneTask'])
        purpose.apply(w.s,p,reason,self.now)
        self.assertEqual(w.s['phoneTask'],original)
        self.assertEqual(w.s['purpose']['assignment']['ids'],[owner])
        self.assertEqual(w.s['purpose']['incoming'],[])
        self.assertIn(new,w.s['purpose']['dialogueReceipts'])
        self.assertNotIn('dialogueReceipts',purpose.context(w))

    def test_literal_room_messages_have_no_application_character_cap(self):
        # Isolated World, private test only. No external app, credentials or network.
        text = "Neutral literal text ✨\n" + "長"*2300
        w = self.w
        w.inbox(text,'owner-room-long-neutral',self.now)
        self.finish(dict(action='read'))
        self.finish(dict(action='text',text=text))
        row=w.db.execute("SELECT body FROM messages WHERE sender='resident' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(row[0],text)

    def test_direct_room_action_uses_one_decision_and_actual_world_receipt(self):

        w=self.w
        owner=w.inbox('Walk to the vanity.','owner-room-direct',self.now)
        self.finish(dict(action='read'))
        self.finish(dict(action='text',text='Okay.'))
        g=dict(purpose.fresh(),goal='Walk to the vanity.',ids=[owner],
               assignment=dict(goal='Walk to the vanity.',ids=[owner]),tests=['At vanity'])
        w.s['purpose']=g;w.s['phoneTask']=None
        cfg=dict(brain.read_config(self.path.parent),slot=False,vision=False)
        obs=w.observe(self.now)
        with patch.object(brain,'_complete',return_value=dict(action='walk',target='vanity',intent='Reach vanity',text='')) as calls:
            decision=brain.direct_turn(cfg,obs,None,{})
        self.assertEqual(calls.call_count,1)
        self.assertEqual(decision['action'],'walk')
        purpose.begin_direct(w.s,decision)
        w.begin(decision,self.now)
        self.assertEqual(w.s['activity']['target'],'vanity')
        self.now+=w.s['activity']['duration']+.5;w.tick(self.now)
        self.assertIsNone(w.s['activity'])
        self.assertGreater(w.s['purpose']['attempts'],0)
        self.assertEqual(w.s['purpose']['assignment']['ids'],[owner])

    def test_room_preview_is_not_external_conversation_perception(self):
        ui=dict(package='org.example.launcher',sensitive=False,blocked='',nodes=[])
        task=dict(mode='general',status='active')
        self.assertFalse(android.conversation_candidate(ui,{'targetPackage':'org.example.chat'},task))
        self.assertTrue(android.conversation_candidate(dict(ui,package='org.example.chat'),{'targetPackage':'org.example.chat'},task))

    def test_archived_itinerary_not_exposed_to_renderer_or_model(self):
        self.w.s['itineraryArchives']=[{'private':'old giant state'}]
        self.w.s['itineraryResults']={'old':'private result'}
        self.w.s['parkedPhoneTasks']=[{'private':'prior draft'}]
        for view in (self.w.snapshot(self.now),self.w.observe(self.now)):
            for key in ('itineraryArchives','itineraryResults','parkedPhoneTasks'):
                self.assertNotIn(key,view)

if __name__=='__main__':unittest.main()
