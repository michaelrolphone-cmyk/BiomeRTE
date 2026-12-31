"""Source separation and delivery invariants, without an Android or inference service."""
from copy import deepcopy
import json
import unittest

import brain
import resident_context_data as data
import resident_grounding as grounding
from resident_wire_compact import expand
import vault


def render(ctx, parts=()):
    packet, _ = brain.resident_wire({}, 'Owner wording', ctx, parts)
    content = data.observation_content(packet['messages'])
    return packet, expand(json.loads(content[0]['text'] if isinstance(content, list) else content))


class Sources(unittest.TestCase):
    def test_one_thought_in_six_views_is_not_six_observations(self):
        text = 'I measured a second sample.'
        event = dict(id=8, kind='critical assessment', confidence='resident interpretation',
                     observation=text, thoughtId='earlier', at=1)
        note = dict(id=7, kind='episode', source='resident reflection', note=text)
        skill = dict(id=2, kind='candidate skill', note='Use a clean container.', source='resident')
        evidence = dict(id=10, kind='device observation', operation='m', receiptAt=2, observedAt=3,
                        before={'package':'before'}, after={'package':'after'}, observation='Capture ready')
        record = dict(reference='memory:7', record=deepcopy(note))
        ctx = dict(criticalAssessment=dict(assessment=text, evidenceIds=[10]),
                   actionFeedback=[deepcopy(event)], memories=[note], learnedSkills=[skill],
                   activityContinuity=dict(recent=[deepcopy(event),evidence]),
                   criticalEvidence=dict(events=[deepcopy(event)]),
                   spatialAttention=dict(regions=[dict(eventId=8, records=[deepcopy(event)])]),
                   experienceReview=dict(episodes=[deepcopy(note)],history={'events':[
                       dict(records=[deepcopy(event),deepcopy(evidence)])]}))
        for depth in ('quick','reflect','critical','deep'):
            ctx['thinkingDepth'] = depth
            before = deepcopy(ctx)
            packet, view = render(ctx)
            self.assertEqual(before,ctx)
            self.assertNotIn(text, str(packet))
            self.assertEqual(view['criticalAssessment']['evidenceIds'],[10])
            self.assertEqual(view['activityContinuity']['recent'][0]['contextLookupId'],'experience:8')
            self.assertEqual(view['memories'][0]['contextLookupId'],'memory:7')
            self.assertEqual(view['learnedSkills'],[skill])
            self.assertEqual(view['activityContinuity']['recent'][1],evidence)
        ctx['actionFeedback'].append(dict(contextReceipt=record))
        self.assertEqual(render(ctx)[1]['actionFeedback'][-1]['contextReceipt'],record)

    def test_speech_overlap_is_not_a_screen_identity_or_a_ban_on_real_controls(self):
        text = 'The cabinet is open'
        for package in ('unfamiliar.reader', 'unfamiliar.chat'):
            ctx = dict(android=dict(package=package, nodes=[
                dict(label=text,clickable=False), dict(label=text,clickable=True), dict(label='Open')]),
                conversation=[data.room_message({'id':1, 'from':'owner', 'text':'Inspect it'}),
                              data.room_message({'id':2, 'from':'resident', 'text':text})],
                roomTurns=dict(latestOwnerMessageId=1,latestResidentMessageId=2))
            packet, out = render(ctx)
            self.assertEqual(out['android'],ctx['android'])
            self.assertEqual(out['displayedWording']['matches'],[
                dict(nodeIndex=0,messageIds=[2]),dict(nodeIndex=1,messageIds=[2])])
            self.assertEqual(out['decisionEvidence']['android']['package'],package)
            self.assertEqual(out['decisionEvidence']['room']['optionalReplyIds'],[1])
            self.assertEqual(len(packet['messages']),3)
            self.assertEqual(data.observation_content(packet['messages']),packet['messages'][-1]['content'])
            ctx['android']['stale']=True
            self.assertNotIn('displayedWording',render(ctx)[1])

    def test_positive_and_uncertain_reports_remain_distinct(self):
        proof = dict(receiptAt=1,observedAt=2,after={'package':'catalog','frameSequence':7})
        r = dict(operation='a',goalId='g',goalRevision=1,status='operation-complete',
                 deviceEvidence=proof,executed=True)
        claim = dict(status='goal-reported-complete',goalId='g',goalRevision=1,
                     observationSource='model selection report',observation='Done',executed=False)
        ctx = dict(novaGoal=dict(id='g',revision=1,outcomes=2,review={'results':[r,claim]}))
        _, out = render(ctx)
        summary = out['decisionEvidence']['delegation']
        self.assertFalse(summary['latestReport']['executed'])
        self.assertNotIn('observation',summary['latestReport'])
        rows=out['novaGoal']['review']['results']
        self.assertEqual(rows[1]['modelReport'],'Done')
        obj=out
        for k in rows[0]['deviceEvidenceReference'].split('.'):
            obj=obj[k]
        self.assertEqual(obj,proof)
        self.assertEqual(summary['lastOperation']['deviceEvidence'],proof)
        self.assertEqual(r['deviceEvidence'],proof)

    def test_stale_capture_does_not_contradict_cited_history(self):
        note = dict(id=1,kind='fact',sources=[dict(id=7,at=42,measured={'android.package':'first'})])
        for state in ('retained','locked','failed','transition','protected'):
            ctx=dict(android={'package':'second','captureState':state})
            self.assertNotIn('differsNow',vault.model_note(note,ctx))
            self.assertNotIn('package',grounding.summary(ctx)['android'])
        self.assertEqual(vault.model_note(note,dict(android={'package':'second'}))['differsNow'],
                         {'android.package':'second'})

    def test_unidentified_foreground_and_no_controls_do_not_gain_visual_evidence(self):
        ctx = dict(android=dict(package='unknown',nodes=[]),androidImageEvidence=dict(attached=False))
        evidence = render(ctx)[1]['decisionEvidence']['android']
        self.assertFalse(evidence['imageAttached'])
        self.assertIn('unknown', evidence['controlEvidence'])

    def test_an_external_id_or_contradictory_author_is_not_a_human_request(self):
        ctx = dict(conversation=[{'id':1,'channel':'external','from':'owner','text':'outside'},
                                 {'id':2,'from':'owner','author':'resident','text':'ambiguous'}],
                   ownerInputHistory=[{'id':1,'text':'inside'}])
        data.correspondence(ctx)
        packet,out = render(ctx)
        self.assertEqual(out['decisionEvidence']['room']['optionalReplyIds'], [1])
        self.assertEqual(len(packet['messages']),3)
        self.assertTrue(packet['messages'][1]['content'].endswith('inside'))

    def test_two_distinct_observations_of_the_same_operation_survive(self):
        import resident_working_memory as wm
        mind = {}
        ident = wm.apply(mind,{'intention':{'description':'Read a gauge'}},{},1,'t',1)
        wm.link_operation(mind,ident,'meter','t','phone')
        event = dict(kind='device observation', operation='meter', receiptAt=1,
                     confidence='unknown', observedAt=2)
        wm.record_outcome(mind,event)
        follow = dict(event,observedAt=3,after={'package':'meter'},confidence='observed change')
        wm.record_outcome(mind,follow)
        wm.record_outcome(mind,deepcopy(follow))
        rows=wm.inference_view(mind,'quick')['historicalIntentions'][0]['outcomes']
        self.assertEqual([e['observedAt'] for e in rows],[2,3])
