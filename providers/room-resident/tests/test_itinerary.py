import json,sqlite3,unittest
from types import SimpleNamespace
from unittest.mock import patch
import brain,purpose,phone_tasks as tasks,world,phone_control as android

class Itinerary(unittest.TestCase):
    def build(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.execute('create table messages(id integer, sender text, body text)')
        db.executemany('insert into messages values(?,?,?)',[(1,'owner','Ask your friend a question. Watch her video then reply about it.'),(2,'owner','Find more people.'),(3,'owner','Tell your friend why you like her. Ask your new friend something personal.')])
        g=dict(purpose.fresh(),goal='Check messages',ids=[1,3],assignment=dict(goal='Check messages',ids=[1]),phase='act',
               later=[dict(purpose.fresh(),ids=[2],goal='Find more people.',assignment=dict(goal='Find more people.',ids=[2]))],
               opportunity=dict(goal='Practice winking',next='express',steps=['Wink'],tests=['Expression observed']))
        t=dict(tasks.fresh(0,'Check messages',request=3),mode='general',status='blocked',retryAt=100)
        s=dict(purpose=g,phoneTask=t,readThrough=3,activity=None,time=1)
        specs=[dict(source_id=3,clause='Tell your friend why you like her.',priority=3,criteria=['A relevant delivered message'],effects=['message'],authorizedEffects=['message']),
               dict(source_id=3,clause='Ask your new friend something personal.',priority=2,criteria=['New friend receives a genuine question'],effects=['message'],authorizedEffects=['message']),
               dict(source_id=1,clause='Watch her video then reply about it.',priority=1,criteria=['Actual video viewed','Relevant message sent'],effects=['media_view','message'],authorizedEffects=['message'],mediaSource='shared'),
               dict(source_id=2,clause='Find more people.',priority=0,criteria=['New reciprocal connection'])]
        return db,s,specs

    def test_live_shape_no_crash_and_personal_opportunity_kept(self):
        db,s,specs=self.build()
        w=SimpleNamespace(s=s,latest=lambda:3)
        self.assertFalse(brain.routine_allowed(w))
        self.assertEqual(s['purpose']['opportunity']['next'],'express')
        self.assertEqual(s['purpose']['assignment']['goal'],'Check messages')

    def test_recovery_preserves_exact_instruction_scopes_and_no_new_messages(self):
        db,s,specs=self.build()
        self.assertTrue(purpose.restore_owner_itinerary(s,db,specs,3,10))
        g=s['purpose'];self.assertEqual(g['goal'],specs[0]['clause'])
        self.assertEqual([x['goal'] for x in g['later']],[x['clause'] for x in specs[1:]])
        self.assertEqual(g['requiredEffects'],{'message':specs[0]['clause']})
        self.assertEqual(s['phoneTask']['authorityIds'],[3])
        fake=SimpleNamespace(db=db,s=s)
        self.assertEqual(world.World.phone_instruction(fake,s['phoneTask']),specs[0]['clause'])
        self.assertEqual(db.execute('select count(*) from messages').fetchone()[0],3)
        self.assertEqual(s['itineraryArchives'][0]['assignment']['goal'],'Check messages')
        # Same source message yields distinct scopes and distinct exact controller bindings.
        first_key=purpose.assignment_key(g)
        g['verified']['message']=1
        purpose.advance(s,g,11,'resident')
        self.assertEqual(s['purpose']['goal'],specs[1]['clause'])
        self.assertNotEqual(first_key,purpose.assignment_key(s['purpose']))
        self.assertEqual(s['itineraryResults'][first_key]['verified'],{'message':1})
        self.assertFalse(s['purpose']['verified'])
        self.assertEqual(world.World.phone_instruction(fake,s['phoneTask']),specs[1]['clause'])

    def test_blocked_work_yields_without_losing_receipts_or_resending(self):
        db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
        g=s['purpose'];g['verified']['message']=1
        s['phoneTask'].update(status='blocked',retryAt=80)
        self.assertTrue(purpose.itinerary_tick(s,20,True))
        self.assertEqual(s['purpose']['goal'],specs[1]['clause'])
        parked=s['purpose']['later'][-1]
        self.assertEqual(parked['goal'],specs[0]['clause'])
        self.assertEqual(parked['verified'],{'message':1})
        self.assertEqual(parked['scheduler']['notBefore'],80)
        self.assertFalse(s['purpose']['verified'])
        s['phoneTask']['pendingSubmission']={'id':'uncertain'}
        self.assertFalse(purpose.itinerary_tick(s,300,True))
        s['phoneTask'].pop('pendingSubmission')
        s['purpose']['opportunity']={'personalChoice':True,'next':'express'}
        self.assertFalse(purpose.itinerary_tick(s,300,True))

    def test_media_provenance_multiple_frames_and_no_unverified_credit(self):
        db,s,specs=self.build();purpose.restore_owner_itinerary(s,db,specs,3,10)
        g=s['purpose']['later'][1]
        c=dict(surface='thread',thread='Friend',items=[dict(region='timeline',author='other',kind='attachment',evidence='sender_avatar',x=350,y=500,content='video')])
        anchor=purpose.received_media_anchor(c,dict(action='phone',target='tap',input=dict(x=350,y=500)),'com.example.chat','op')
        self.assertTrue(anchor)
        g['mediaAnchor']=anchor
        ui=dict(package='com.example.chat');t={'lastObservedChange':{'operation':'wrong'}}
        a=dict(video=True,identity='Creator clip',detail='A dance begins')
        b=dict(video=True,identity='Creator clip',detail='The dancer turns')
        self.assertFalse(purpose.media_observation(g,t,ui,'media','f1',a,1))
        t['lastObservedChange']['operation']='op'
        self.assertFalse(purpose.media_observation(g,t,ui,'media','f1',a,1))
        self.assertFalse(purpose.media_observation(g,t,ui,'media','f1',b,3))
        self.assertFalse(purpose.media_observation(g,t,ui,'media','f2',dict(b,identity='Other clip'),3))
        result=purpose.media_observation(g,t,ui,'media','f3',b,4)
        self.assertEqual(result['kind'],'media_view')
        self.assertFalse(g['verified'])  # only a caller with the verified effect can write a receipt
        self.assertIn('media_view',purpose.missing_results(g))

    def test_refuse_recovery_after_new_owner_instruction_or_uncertain_send(self):
        db,s,specs=self.build()
        s['phoneTask']['pendingSubmission']={'operation':'pending'}
        with self.assertRaises(ValueError):purpose.restore_owner_itinerary(s,db,specs,3,10)
        s['phoneTask'].pop('pendingSubmission')
        db.execute("insert into messages values(4,'owner','new instruction')")
        with self.assertRaises(ValueError):purpose.restore_owner_itinerary(s,db,specs,3,10)

if __name__=='__main__':unittest.main()
