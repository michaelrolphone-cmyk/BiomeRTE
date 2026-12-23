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
