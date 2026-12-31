import unittest
from copy import deepcopy
import json
import brain
import resident_grounding as g
from resident_context_data import observation_content
from resident_wire_compact import expand
from test_resident_grounding import example


class CrossDelegationWire(unittest.TestCase):
    def test_foreign_operation_and_method_do_not_become_current_execution(self):
        c=example()
        c['novaGoal'].update(id='current',revision=12,state='yielded',outcomes=1,
            goal='Inspect the desired book display',latest={'status':'no-action-selected','executed':False,'goalOutcome':'unverified'},
            lastOperation={'goalId':'old','goalRevision':2,'operation':'old-op','executed':True,'status':'operation-complete',
                           'parameters':{'x':852,'y':495},'deviceEvidence':{'observedAt':77,'after':{'package':'org.sample.library'},'changed':['package']}},
            method={'action':'phone','operations':2,'spansGoals':True})
        c['android']=dict(package='org.sample.home',captureState='current',online=True,nodes=[])
        orig=deepcopy(c)
        request,returned=brain.resident_wire({},'Owner-controlled guide',c,[])
        text=observation_content(request['messages']);o=expand(json.loads(text))
        self.assertEqual(c,orig)
        self.assertEqual(returned['novaGoal'],orig['novaGoal'])
        self.assertEqual(o['novaGoal']['goal'],orig['novaGoal']['goal'])
        self.assertEqual(text.count(orig['novaGoal']['goal']),1)
        self.assertNotIn('lastOperation',o['novaGoal'])
        self.assertNotIn('method',o['novaGoal'])
        historical=o['crossDelegationHistory']['lastOperation']
        self.assertEqual(historical['contextLookupId'],'operation:old-op')
        self.assertEqual(historical['goalId'],'old')
        self.assertEqual(historical['goalRevision'],2)
        self.assertEqual(historical['observedDeviceChange']['after']['package'],'org.sample.library')
        self.assertNotIn('parameters',historical)
        self.assertEqual(o['crossDelegationHistory']['method']['operations'],2)
        self.assertEqual(o['detailLookup']['novaGoal'],'detail:novaGoal:0')
        self.assertEqual(g.project(orig)['crossDelegationHistory']['lastOperation'],orig['novaGoal']['lastOperation'])
        self.assertEqual(o['crossDelegationHistory']['operationRelation'],'different delegation identity')
        self.assertEqual(o['decisionEvidence']['delegation']['id'],'current')
        self.assertEqual(o['decisionEvidence']['delegation']['revision'],12)
        self.assertEqual(o['decisionEvidence']['delegation']['historicalEvidenceReference'],'crossDelegationHistory')
        self.assertFalse(o['decisionEvidence']['delegation']['latestReport']['executed'])
        self.assertEqual(o['decisionEvidence']['android']['package'],'org.sample.home')
        self.assertNotIn('lastOperation',o['decisionEvidence']['delegation'])
        self.assertEqual(g.project(o),o)

    def test_positive_current_operation_and_earlier_revision_same_goal_remain(self):
        c=example()
        c['novaGoal'].update(id='same',revision=4,state='active',outcomes=2,
            latest=dict(status='no-action-selected',executed=False),
            lastOperation={'goalId':'same','goalRevision':3,'operation':'current-op','executed':True,'status':'operation-complete',
                           'parameters':{'x':271,'y':418},'deviceEvidence':{'observedAt':78,'after':{'package':'org.sample.library'}}},
            method={'action':'phone','operations':1,'spansGoals':False})
        p=g.project(c); a=p['decisionEvidence']['delegation']
        self.assertEqual(p['novaGoal']['lastOperation'],c['novaGoal']['lastOperation'])
        self.assertEqual(a['lastOperation']['goalId'],'same')
        self.assertEqual(a['lastOperation']['goalRevision'],3)
        self.assertTrue(a['lastOperation']['executed'])
        self.assertNotIn('crossDelegationHistory',p)
        self.assertEqual(p['novaGoal']['method'],c['novaGoal']['method'])

    def test_unattributed_receipt_retained_separate_not_invented(self):
        c=example()
        c['novaGoal'].update(id='current',revision=4,state='yielded',outcomes=1,
             lastOperation={'operation':'legacy-op','executed':True,'parameters':{'target':'book'}})
        p=g.project(c)
        self.assertEqual(p['crossDelegationHistory']['lastOperation'],c['novaGoal']['lastOperation'])
        self.assertEqual(p['crossDelegationHistory']['operationRelation'],'operation identity not established for this delegation')
        self.assertNotIn('lastOperation',p['decisionEvidence']['delegation'])

    def test_same_goal_active_preserves_current_meaning_without_instruction_twice(self):
        c=example()
        c['novaGoal'].update(id='same',revision=4,state='active',outcomes=1,
            goal='Place the held card on a table',
            latest={'goalId':'same','goalRevision':4,'operation':'physical-op','action':'grasp','executed':True,
                    'physical':{'gripState':'held','contact':'measured'}})
        p=g.project(c)
        self.assertEqual(p['decisionEvidence']['delegation']['latestReport']['physical']['gripState'],'held')
        self.assertEqual(p['decisionEvidence']['delegation']['instructionReference'],['novaGoal','goal'])
        self.assertEqual(json.dumps(p).count(c['novaGoal']['goal']),1)
        self.assertEqual(p['novaGoal']['state'],'active')

    def test_equal_revision_alone_does_not_identify_global_fallback(self):
        c=example()
        row=dict(operation='legacy-global-op',goalRevision=4,executed=True,
                 deviceEvidence={'after':{'package':'org.sample.library'}})
        c['novaGoal'].update(id='current',revision=4,state='yielded',outcomes=1,
                            latest=dict(status='no-action-selected',executed=False),
                            lastOperation=row)
        p=g.project(c)
        self.assertNotIn('lastOperation',p['novaGoal'])
        self.assertEqual(p['crossDelegationHistory']['lastOperation'],row)
        self.assertEqual(p['crossDelegationHistory']['operationRelation'],
                         'operation identity not established for this delegation')
        self.assertNotIn('lastOperation',p['decisionEvidence']['delegation'])
        self.assertFalse(p['decisionEvidence']['delegation']['latestReport']['executed'])

    def test_exact_current_batch_operation_independently_identifies_legacy_receipt(self):
        c=example()
        row=dict(operation='legacy-current-op',goalRevision=3,executed=True,
                 status='operation-complete',deviceEvidence={'after':{'package':'org.sample.library'}})
        c['novaGoal'].update(id='current',revision=4,state='yielded',outcomes=2,
            review={'results':[deepcopy(row),dict(status='no-action-selected',executed=False)]},
            lastOperation=deepcopy(row))
        p=g.project(c)
        self.assertEqual(p['novaGoal']['lastOperation'],row)
        self.assertEqual(p['decisionEvidence']['delegation']['lastOperation']['operation'],
                         'legacy-current-op')
        self.assertEqual(p['decisionEvidence']['delegation']['lastOperation']['goalRevision'],3)
        self.assertTrue(p['decisionEvidence']['delegation']['lastOperation']['executed'])
        self.assertNotIn('crossDelegationHistory',p)

    def test_foreign_id_cannot_establish_legacy_fallback_ownership(self):
        c=example()
        row=dict(operation='foreign-op',goalRevision=4,executed=True)
        c['novaGoal'].update(id='current',revision=4,state='yielded',outcomes=2,
            review={'results':[dict(row,goalId='other'),dict(status='no-action-selected',executed=False)]},
            lastOperation=deepcopy(row))
        p=g.project(c)
        self.assertNotIn('lastOperation',p['novaGoal'])
        self.assertEqual(p['crossDelegationHistory']['lastOperation'],row)
        self.assertNotIn('lastOperation',p['decisionEvidence']['delegation'])
