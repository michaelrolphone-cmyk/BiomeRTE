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
        self.assertNotIn('description',q['historicalIntentions'][0])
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
