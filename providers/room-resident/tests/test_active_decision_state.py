"""Current facts, actual purpose and optional recall remain independent."""
from copy import deepcopy
import json
import unittest
import resident_context_data as context
import resident_grounding as grounding
import resident_prompt
import resident_sensorimotor
import procedural_memory
import brain
from resident_wire_compact import expand

class ActiveState(unittest.TestCase):
    def setUp(self):
        self.owner={'id':1,'from':'owner','author':'owner','channel':'room','text':'Find the exhibition timetable'}
        self.own={'id':2,'from':'resident','author':'resident','channel':'room','text':'Invented orange dancing advertisement'}
        self.ui={'package':'org.example.reader','captureState':'current','online':True,'capturedAt':20,'frameSequence':31,
                 'foregroundAppIdentity':{'package':'org.example.reader','label':'Reader','source':'android-package-manager'},'nodes':[]}
        self.goal={'id':'new','revision':9,'goal':'Tap nonexistent orange dancing advertisement','state':'yielded','outcomes':1,
                   'review':{'through':1,'newOutcomes':1,'results':[{'goalId':'new','goalRevision':9,'ordinal':1,
                         'status':'no-action-selected','executed':False,'goalOutcome':'unverified','observationSource':'model selection report'}]},
                   'lastOperation':{'operation':'old-op','goalId':'old','goalRevision':1,'action':'phone','target':'tap',
                                    'at':10,'status':'operation-complete','executed':True,'goalOutcome':'unverified',
                                    'parameters':{'x':833,'y':555},'deviceEvidence':{'before':{'package':'org.example.permission','controls':8},
                                    'after':{'package':'org.example.video','controls':48},'changed':['package'],'status':'post-input change observed'}},
                   'method':{'spansGoals':True,'parameterRanges':{'x':[833,833]},'operations':2,'accepted':2}}
        self.source={'conversation':[self.owner,self.own],'incomingMessages':[],
                     'ownerRequests':{'current':{'goal':self.owner['text'],'ids':[1],'source':'resident report'}},
                     'roomTurns':{'replyReceipts':{'1':[2]}},'android':self.ui,'novaGoal':self.goal,
                     'available':{'room_message':[],'delegate':[],'think':[]},'sensorimotorRouting':{'mode':'sensenova'},
                     'spatialAttention':{'focus':{'topic':'exhibition'}}}

    def test_relevance_uses_actual_purpose_not_yielded_approach_or_past_speech(self):
        q=context.recall_query(self.source,'architecture',attention='exhibition')
        self.assertIn('Find the exhibition timetable',q)
        self.assertIn('architecture',q);self.assertIn('Reader',q)
        self.assertNotIn('advertisement',q)
        active=dict(self.goal,state='active',goal='Open the timetable',objective='Inspect the venue')
        q=context.recall_query(self.source,'architecture',active)
        self.assertIn('Open the timetable',q);self.assertIn('Inspect the venue',q)
        self.assertNotIn('advertisement',q)
        fresh=dict(self.source,incomingMessages=[dict(self.owner,id=3,text='Compare prices')])
        self.assertIn('Compare prices',context.recall_query(fresh))
        broken=dict(self.source,android=dict(self.ui,stale=True))
        self.assertNotIn('org.example.reader',context.recall_query(broken))

    def test_wire_compacts_automatic_history_but_keeps_exact_current_review(self):
        source=deepcopy(self.source)
        body,_=brain.resident_wire({},'Owner guide',source,[])
        self.assertEqual(source,self.source)
        d=expand(json.loads(body['messages'][1]['content']))
        self.assertEqual(next(iter(d)),'decisionEvidence')
        self.assertEqual(d['decisionEvidence']['android']['package'],'org.example.reader')
        self.assertEqual(d['novaGoal']['goal'],self.goal['goal'])
        self.assertEqual(d['novaGoal']['review']['results'][0]['ordinal'],1)
        self.assertEqual(d['retainedRoomInput'][0]['quotedInput'],self.owner['text'])
        self.assertNotIn('goal',d['ownerRequests']['current'])
        self.assertEqual(d['ownerRequests']['current']['goalReference'],'message:1')
        self.assertEqual(json.dumps(d).count(self.owner['text']),1)
        report=d['crossDelegationHistory']['lastOperation']
        self.assertEqual(report['contextLookupId'],'operation:old-op')
        self.assertEqual(report['observedDeviceChange']['after']['package'],'org.example.video')
        self.assertNotIn('parameters',report)
        self.assertFalse(d['decisionEvidence']['delegation']['latestReport']['executed'])
        self.assertNotIn('lastOperation',d['decisionEvidence']['delegation'])
        self.assertEqual(d['detailLookup']['novaGoal'],'detail:novaGoal:0')
        self.assertEqual(resident_prompt.wire_review_receipt(body)['presentedOrdinals'],[1])
        self.assertEqual(self.goal['lastOperation']['parameters'],{'x':833,'y':555})
        # A differing interpretation remains labeled as interpretation, with the exact quotation.
        changed=deepcopy(source);changed['ownerRequests']['current']['goal']='Look for opening hours'
        body,_=brain.resident_wire({},'Owner guide',changed,[])
        d=expand(json.loads(body['messages'][1]['content']))
        self.assertEqual(d['ownerRequests']['current']['goal'],'Look for opening hours')

    def test_exact_image_unchanged_and_measured_foreground_caption(self):
        ui=dict(self.ui,package='org.biomerte.room',foregroundAppIdentity={'package':'org.biomerte.room','label':'Room','source':'android-package-manager'})
        evidence={'package':ui['package'],'capturedAt':20,'frameSequence':31,'matches':[{'bounds':[0,0,100,100],'matchingRoomMessages':[{'author':'resident','messageId':2}]}]}
        image={'type':'image_url','image_url':{'url':'data:image/jpeg;base64,ACTUAL'}}
        content=[{'type':'text','text':'Android screen'},image]
        parts=grounding.labelled_parts(content,{'android':ui,'roomScreenEvidence':evidence})
        self.assertIs(parts[1],image);self.assertIn('Measured foreground: Room (org.biomerte.room)',parts[0]['text'])
        self.assertIn('speech by resident, not observations of another app',parts[0]['text'])
        mismatched=grounding.labelled_parts(content,{'android':ui,'roomScreenEvidence':dict(evidence,frameSequence=30)})
        self.assertNotIn('speech by resident',mismatched[0]['text'])
        stale=grounding.labelled_parts(content,{'android':dict(ui,stale=True),'roomScreenEvidence':evidence})
        self.assertNotIn('Measured foreground',stale[0]['text'])
        self.assertEqual(content[0]['text'],'Android screen')

    def test_unrelated_motion_not_padded_but_lookup_and_availability_unchanged(self):
        state={'motorSkills':{'dance lateral leap':{'observed':{'kind':'dance'}},'dance moon turn':{'observed':{'kind':'dance'}}}}
        unrelated=procedural_memory.context(state,'exhibition timetable',4096,relevant_only=True)
        self.assertEqual(unrelated['matches'],[]);self.assertEqual(unrelated['catalogLookup'],'motion:')
        relevant=procedural_memory.context(state,'lateral leap',4096,relevant_only=True)
        self.assertEqual([x['skill'] for x in relevant['matches']],['dance lateral leap'])
        self.assertEqual({x['skill'] for x in procedural_memory.lookup(state,'',4096)['matches']},set(state['motorSkills']))
        self.assertEqual(len(procedural_memory.recall(state,'lateral leap')),2)
        self.assertIn('targetPackage',resident_sensorimotor.observation_guidance({'mode':'sensenova'}))
        self.assertLess(len(resident_sensorimotor.observation_guidance({'mode':'sensenova'})),len(resident_sensorimotor.guidance({'mode':'sensenova'})))

if __name__=='__main__':unittest.main()
