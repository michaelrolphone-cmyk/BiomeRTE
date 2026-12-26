import unittest
import brain,resident_context_data as c,resident_working_memory as wm,resident_interface

class ContextFacts(unittest.TestCase):
    def test_provenance_and_dedup(self):
        own=dict(id=1,**{'from':'resident'},text='my prior words',time=1)
        incoming=dict(id=2,**{'from':'owner'},text='new information',time=2)
        o=dict(incomingMessages=[incoming],conversation=[own,incoming],inputEvents=[incoming],ownerInputHistory=[incoming])
        c.correspondence(o)
        self.assertEqual([m['id'] for k in ('incomingMessages','conversation','inputEvents','ownerInputHistory') for m in o.get(k,[])],[2,1])
        self.assertEqual(o['roomCorrespondence']['participants']['resident']['role'],'self')
        self.assertEqual(o['conversation'][0]['recipientRoles'],['owner','coach'])
        self.assertEqual(o['incomingMessages'][0]['from'],'owner')
    def test_history_not_current(self):
        mind={'workingMemory':{'intentions':{'old':dict(description='old premise',created=1,outcomeCount=453),'new':dict(description='new thought',created=2)}} ,'decisions':[{'intentionId':'new'}]}
        q=wm.inference_view(mind,'quick')
        self.assertEqual(q['currentlySelectedIntentions'][0]['description'],'new thought')
        self.assertEqual(q['historicalIntentions'][0]['description'],'old premise')
        self.assertEqual(wm.inference_view(mind,'deep')['historicalIntentions'][0]['description'],'old premise')
        self.assertEqual(mind['workingMemory']['intentions']['old']['description'],'old premise')
    def test_evidence(self):
        mind={'observations':[dict(action='phone',target='compose',observation='failed',at=i,thoughtId=str(i)) for i in range(1,10)]}
        e=c.action_evidence(mind)[0]
        self.assertEqual((e['count'],e['lastAt'],e['thoughtId'],e['target']),(9,9,'9','compose'))
    def test_context_integration(self):
        o=dict(available={'phone':['tap','type','compose']},residentMind={},android=dict(package='example.app',nodes=[dict(label='Message',editable=True,focused=False,x=10,y=20)]),externalConversation={'evidence':'example'},composerState={'evidence':'editor'},appGuidance=['A saved observation'],mediaCatalog={'files':[{'file':'abc.jpg'}],'supportedPackages':['example.app']})
        q=brain.resident_context(o)
        self.assertEqual(q['available']['phone'],['tap','type','open_media_editor'])
        self.assertIsNone(q['androidEditor']['focusedEditor'])
        self.assertFalse(q['android']['nodes'][0]['focused'])
        self.assertEqual(q['externalConversation'],o['externalConversation'])
        self.assertEqual(q['composerState'],o['composerState'])
        self.assertEqual(q['appGuidance']['notes'],o['appGuidance'])
        self.assertEqual(q['mediaCatalog'],o['mediaCatalog'])
        self.assertIn('open_media_editor',str(resident_interface.schema(q['available'],q)))

class RoomTurns(unittest.TestCase):
    def test_chronology_after_perception_not_reply_debt(self):
        import tempfile
        from pathlib import Path
        from world import World
        with tempfile.TemporaryDirectory() as tmp:
            w=World(Path(tmp)/'room.sqlite',0,portrait=True)
            try:
                w.autonomous_resident=True
                first=w.inbox('Hello','hello-one',1)
                second=w.inbox('What do you like?','question-two',2)
                o=w.observe(3);q=brain.resident_context(o)
                turn=q['roomTurns']
                self.assertEqual(turn['latestOwnerMessageId'],second)
                self.assertIsNone(turn['latestResidentMessageId'])
                self.assertEqual([x['id'] for x in turn['incomingAfterLastResidentMessage']],[first,second])
                self.assertFalse(any(x['perceived'] for x in turn['incomingAfterLastResidentMessage']))
                w.acknowledge_room_observation(o['incomingMessages'])
                q=brain.resident_context(w.observe(4))
                self.assertTrue(all(x['perceived'] for x in q['roomTurns']['incomingAfterLastResidentMessage']))
                self.assertIn('room_message',q['available'])
                self.assertIn('walk',q['available'])
                ids=[x['id'] for k in ('incomingMessages','conversation','inputEvents','ownerInputHistory','roomTurnMessages') for x in q.get(k,[]) if 'id' in x]
                self.assertEqual(len(ids),len(set(ids)))
                self.assertIn(second,ids)
                self.assertEqual(resident_interface.schema(q['available'],q)['required'],['operation'])
                with w.db:
                    w.db.execute("INSERT INTO messages(sender,body,stamp) VALUES('resident','Hello there',5)")
                third=w.inbox('A follow-up','follow-three',6)
                q=brain.resident_context(w.observe(7))
                self.assertEqual(q['roomTurns']['latestResidentMessageId'],second+1)
                self.assertEqual([x['id'] for x in q['roomTurns']['incomingAfterLastResidentMessage']],[third])
                # The chronology doesn't assert that a prior outgoing actually answered a question.
                self.assertNotIn('answered',q['roomTurns'])
                self.assertIn('latestOwnerMessageId',q['roomTurns'])
            finally:w.db.close()
