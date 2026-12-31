import unittest
from copy import deepcopy
import json
import resident_grounding as grounding
import resident_continuity
import brain
from resident_context_data import observation_content, room_message
from resident_wire_compact import expand
from test_resident_grounding import example


class RealityProjection(unittest.TestCase):
    def context(self, case):
        c = example()
        c['android'] = dict(package='org.sample.home', online=True, captureState='current',
                            observedAt=50., nodes=[dict(label='Open Library',x=422,y=518)])
        c['novaGoal'].update(goal='Open the library and check its catalog', state='yielded', outcomes=1,
                             expectedEffect='Imaginary 0.783 0.351 library already open.', originalIntent='The library opened already.',
                             priorWork=dict(id='old', goal='Imaginary library',state='yielded'),
                             latest=dict(executed=False,status='no-action-selected',goalOutcome='unverified'))
        c['activityContinuity']['recent'][0].update(intent='Imaginary library already open.', expectedEffect='Imaginary expected result')
        c['spatialAttention']['regions'][0].update(xy=[.783,.351])
        c['residentMind'] = {'continuityNote':'Imaginary library already open.', 'goals':['Read more books']}
        c['continuity'] = {'thoughts':[dict(id='thought1',kind='belief',content='Imaginary library already open.')]}
        c['criticalAssessment'] = {'assessment':'Imaginary library already open.', 'evidenceIds':[47]}
        c['conversation'][1]['text'] = 'Imaginary library already open.'
        c['workingMemory'] = {'currentlySelectedIntentions':[dict(id='active',description='Find a book')],
                              'historicalIntentions':[dict(id='old',description='Imaginary prior achievement')]}
        c['activityContinuity']['recent'].append(dict(id=51,kind='device observation',at=45.,
            operation='operation1',action='phone',target='tap',status='post-input change observed',
            before={'package':'org.sample.home'},after={'package':'org.sample.library'},confidence='observed change'))
        if case=='success':
            c['android']['package']='org.sample.library'
            c['android']['nodes']=[dict(label='Catalog',x=611,y=720)]
            c['novaGoal']['latest']=dict(operation='operation2',executed=True,status='operation-complete',
                                          goalOutcome='verified achieved',deviceEvidence={'after':{'package':'org.sample.library'}})
        elif case=='partial':
            c['android']['package']='org.sample.library'
            c['android']['nodes']=[dict(label='Authentication required',x=410,y=610)]
            c['novaGoal']['latest']=dict(operation='operation2',executed=True,status='operation-complete',
                                       goalOutcome='unverified',deviceEvidence={'after':{'package':'org.sample.library'}})
        elif case=='failure':
            c['novaGoal']['latest']=dict(operation='operation2',executed=False,status='not started',goalOutcome='unverified')
        return c

    def test_projection_keeps_grounded_current_and_historical_success_partial_failure(self):
        for case in ('success','partial','failure'):
            with self.subTest(case=case):
                c=self.context(case); orig=deepcopy(c)
                body, returned=brain.resident_wire({},'Owner editable',c,[])
                o=expand(json.loads(observation_content(body['messages'])))
                self.assertEqual(c,orig)
                self.assertEqual(returned['novaGoal'],orig['novaGoal'])
                self.assertNotIn('Imaginary',str(body))
                self.assertNotIn('0.783',str(body))
                self.assertEqual(o['android']['nodes'],orig['android']['nodes'])
                self.assertEqual(o['decisionEvidence']['android']['package'],orig['android']['package'])
                self.assertEqual(o['decisionEvidence']['delegation']['latestReport']['executed'],orig['novaGoal']['latest']['executed'])
                self.assertEqual(o['activityContinuity']['recent'][-1]['after']['package'],'org.sample.library')
                self.assertEqual(o['novaGoal']['goal'],orig['novaGoal']['goal'])
                self.assertEqual(o['workingMemory']['currentlySelectedIntentions'][0]['description'],'Find a book')
                self.assertEqual(o['residentMind']['goals'],['Read more books'])
                self.assertEqual(o['continuity']['thoughts'][0]['contextLookupId'],'continuity:thought1')
                self.assertEqual(o['residentMind']['continuityNoteReference'],'continuity:note')
                self.assertEqual(o['spatialAttention']['regions'][0]['eventId'],47)
                self.assertIn('Room message #8',body['messages'][-2]['content'])
                self.assertEqual(body['messages'][-1]['content'],observation_content(body['messages']))
                self.assertNotIn('assistant',[m['role'] for m in body['messages']])
                self.assertEqual(body['messages'][0]['content'],'Owner editable')

    def test_new_human_turn_can_refer_to_prior_actual_speech(self):
        c=self.context('partial')
        c['incomingMessages']=[room_message({'id':10,'from':'owner','text':'Which library did you mean?'})]
        b,_=brain.resident_wire({},'Guide',c,[])
        self.assertEqual(b['messages'][-1]['content'],'Room message #10 — Room owner:\nWhich library did you mean?')
        o=expand(json.loads(observation_content(b['messages'])))
        self.assertEqual(o['reportedRoomSpeech'][0]['quotedPastSpeech'],'Imaginary library already open.')
        self.assertEqual(o['reportedRoomSpeech'][0]['messageId'],9)
        self.assertNotIn('assistant',[m['role'] for m in b['messages']])

    def test_saved_original_note_assessment_and_history_retrievable(self):
        note={'continuityNote':'past interpretation','criticalAssessment':{'assessment':'a past claim'},'sharedStateHistory':[{'field':'continuityNote','value':'earlier note'}]}
        self.assertEqual(resident_continuity.lookup(note,'note')['record'],'past interpretation')
        self.assertEqual(resident_continuity.lookup(note,'assessment')['record'],note['criticalAssessment'])
        self.assertEqual(resident_continuity.lookup(note,'note')['history'][0]['value'],'earlier note')

    def test_stale_raw_android_cannot_compete_with_summary(self):
        c=self.context('success'); c['android'].update(stale=True,captureState='retained')
        o=grounding.project(c)
        self.assertNotIn('package',o['android'])
        self.assertNotIn('nodes',o['android'])
        self.assertEqual(o['android']['lastReportedPackage'],'org.sample.library')
        self.assertEqual(o['decisionEvidence']['android']['lastReportedPackage'],'org.sample.library')

    def test_measured_physical_effects_and_current_goal_are_not_erased(self):
        c=self.context('failure')
        c['novaGoal'].update(goal='Bring the box to the table',state='active',latest=dict(operation='g1',executed=True,status='operation-complete',
                                    physical=dict(contact='measured',gripState='held'),goalOutcome='unverified'))
        c['activityContinuity']['recent'].append(dict(id=61,kind='action result',operation='g1',action='grasp',confidence='observed',physical=dict(gripState='held')))
        o=grounding.project(c)
        self.assertEqual(o['decisionEvidence']['delegation']['latestReport']['physical']['gripState'],'held')
        self.assertEqual(o['novaGoal']['state'],'active')
        self.assertEqual(o['activityContinuity']['recent'][-1]['physical']['gripState'],'held')
