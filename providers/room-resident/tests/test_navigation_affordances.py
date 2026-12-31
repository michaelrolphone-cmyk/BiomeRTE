"""Measured post-input affordances survive compression without claiming success."""
import json, unittest
from copy import deepcopy
from resident_experience import affordance_delta, _continuity_row
from resident_action_evidence import Evidence
from resident_progress import join, view
from resident_grounding import summary, active_projection, index_receipts

def event():
    return dict(kind='device observation', action='phone', target='back', operation='op', receiptAt=11, observedAt=12,
      status='post-input change observed', confidence='observed change', changed=['layout','labels'],
      before=dict(package='org.example.reader',bridgeInstance='pair',frameSequence=10,capturedAt=10,focusedEditors=1),
      after=dict(package='org.example.reader',bridgeInstance='pair',frameSequence=11,capturedAt=12,focusedEditors=0),
      screenChanges=dict(beforePackage='org.example.reader',afterPackage='org.example.reader',
        removed=[dict(editable=True,clickable=True,editorState='empty',focused=True,hint='Filter by name',
                      textUnits=0,showingHint=True,label='private value that must not be copied'),
                 dict(clickable=True,label='Filter'),dict(clickable=True,label='Menu',x=1)],
        added=[dict(clickable=True,label='Library',selected=True),dict(clickable=True,label='Browse'),
               dict(clickable=True,label='Menu',x=2),dict(label='ordinary text, not a control')]))

class NavigationAffordances(unittest.TestCase):
    def test_exact_native_pair_delta_and_compact_receipt(self):
        r=event();cue=affordance_delta(r)
        self.assertEqual(cue['addedClickableDescriptors'],['Library','Browse'])
        self.assertEqual(cue['removedClickableDescriptors'],['Filter'])
        self.assertEqual(cue['changedDescriptorsWithSameLabel'],['Menu'])
        self.assertEqual(cue['addedSelectedDescriptors'],['Library'])
        self.assertEqual(cue['source']['before']['focusedEditors'],1)
        self.assertEqual(cue['source']['after']['focusedEditors'],0)
        editor=cue['editorDescriptors']['removed'][0]
        self.assertEqual((editor['editorState'],editor['hint'],editor['textUnits'],editor['showingHint']),
                         ('empty','Filter by name',0,True))
        self.assertNotIn('private value',json.dumps(cue));self.assertNotIn('ordinary text',json.dumps(cue))
        e=Evidence();e.current=deepcopy(r)
        compact=e.context(None)['lastReceipt']
        self.assertNotIn('screenChanges',compact)
        self.assertEqual(compact['affordanceChanges'],cue)
        self.assertEqual(affordance_delta(compact),cue)
        self.assertEqual(_continuity_row(57,r)['affordanceChanges'],cue)
        self.assertEqual(e.current,r)

    def test_join_and_history_keep_exact_provenance_not_current(self):
        r=event();row=dict(operation='op',action='phone',target='back',executed=True,
                         confidence='input accepted',goalId='old',goalRevision=7)
        wrong=dict(row,operation='other')
        join(wrong,r);self.assertNotIn('deviceEvidence',wrong)
        join(row,r)
        self.assertEqual(row['deviceEvidence']['affordanceChanges']['source']['operation'],'op')
        self.assertNotIn('goalOutcome',row)
        minimal=deepcopy(row);minimal['deviceEvidence'].pop('affordanceChanges')
        mind=dict(lastMotorResult=minimal,motorRun=dict(action='phone',target='back',operations=0,effects={},firstGoal='old'),
                  novaGoal=dict(id='new'),observations=[r])
        historical=view(mind)['last']
        self.assertEqual(historical['deviceEvidence']['affordanceChanges'],affordance_delta(r))
        projected=index_receipts(active_projection(dict(novaGoal=dict(id='new',revision=8,state='yielded',
            goal='Visit collection',lastOperation=historical),activityContinuity=dict(recent=[_continuity_row(57,r)]))))
        self.assertNotIn('android',projected['decisionEvidence'])
        old=projected['crossDelegationHistory']['lastOperation']
        self.assertEqual(old['observedDeviceChange']['affordanceChanges'],affordance_delta(r))
        self.assertNotIn('lastOperation',projected['decisionEvidence']['delegation'])

    def test_frame_mismatch_and_missing_pair_never_create_evidence(self):
        for delta in (dict(bridgeInstance='other'),dict(frameSequence=9),dict(package='other.foreground')):
            r=event();r['after'].update(delta);self.assertIsNone(affordance_delta(r))
        r=event();r['status']='input outcome unknown';self.assertIsNone(affordance_delta(r))
        r=event();r['screenChanges'].pop('added');self.assertIsNone(affordance_delta(r))
        r=event();r['screenChanges']['added']=[dict(clickable=True,label='Menu',x=2)]
        r['screenChanges']['removed']=[dict(clickable=True,label='Menu',x=1)]
        cue=affordance_delta(r)
        self.assertEqual(cue['changedDescriptorsWithSameLabel'],['Menu'])
        self.assertNotIn('addedClickableDescriptors',cue)
        self.assertNotIn('removedClickableDescriptors',cue)

    def test_current_partial_controls_and_placeholder_without_image(self):
        ui=dict(package='org.example.reader',online=True,captureState='current',frameSequence=12,
                nodes=[],nodesTotal=48,nodeLabelOverview={'selectedLabels':['Library','All']})
        ctx=dict(android=ui,androidImageEvidence={'attached':False},
                 androidEditor=dict(foregroundPackage=ui['package'],focusedEditor=dict(state='empty',
                     hint='Filter by name',focused=True,showingHint=True,textUnits=0, label='not copied')))
        phone=summary(ctx)['android']
        self.assertEqual(phone['displayedNodeCount'],0)
        self.assertEqual(phone['totalObservedNodes'],48)
        self.assertEqual(phone['observedSelectedLabels'],['Library','All'])
        self.assertEqual(phone['observedFocusedEditor']['state'],'empty')
        self.assertEqual(phone['observedFocusedEditor']['hint'],'Filter by name')
        self.assertNotIn('label',phone['observedFocusedEditor'])
        self.assertIn('Current measured',phone['controlEvidence'])
        self.assertFalse(phone['imageAttached'])
        ctx['android']['captureState']='unavailable'
        phone=summary(ctx)['android']
        for key in ('observedSelectedLabels','observedFocusedEditor','totalObservedNodes','package'):
            self.assertNotIn(key,phone)
        self.assertEqual(phone['lastReportedPackage'],'org.example.reader')
