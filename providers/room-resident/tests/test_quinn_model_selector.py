import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import brain,quinn_config as q,quinn_model as models,quinn_local as local,quinn_native_decision as native

class ModelSelector(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.data=Path(self.temp.name)
        self.store=q.Store(self.data)
        self.original=q.default()
        self.original['lanes'][2]['reasoningTokens']=4096
        self.original['lanes'][3]['reasoningTokens']=8192
        self.original['servers']['local']['slots']=4
        self.store.submit(self.original,0)
        (self.data/'resident.json').write_text(json.dumps({'model':q.MODEL_ALIAS,'interval':17}))
        self.available=patch.object(models,'inventory',return_value=(set(q.SUPPORTED_MODELS),[dict(model=q.MODEL_ALIAS,context=32768,parallel=4)]))
        self.available.start();self.addCleanup(self.available.stop)
    def test_selection_preserves_all_configuration_and_effective_reset_route(self):
        receipt=models.select(self.data,q.STANDARD_MODEL_ALIAS,1)
        self.assertEqual(receipt['selected'],q.STANDARD_MODEL_ALIAS)
        self.assertEqual(receipt['loaded'][0]['model'],q.MODEL_ALIAS)
        self.assertNotEqual(receipt['phase'],'Loaded')
        desired=self.store.read()
        self.assertEqual(desired['generation'],2)
        self.assertEqual(desired['config'],dict(self.original,model=q.STANDARD_MODEL_ALIAS))
        self.assertEqual(brain.read_config(self.data)['model'],q.STANDARD_MODEL_ALIAS)
        self.assertEqual(brain.read_config(self.data)['interval'],17)
        self.assertEqual(json.loads((self.data/'resident.json').read_text())['model'],q.MODEL_ALIAS)
        with self.assertRaisesRegex(ValueError,'changed'):models.select(self.data,q.MODEL_ALIAS,1)
        back=models.select(self.data,q.MODEL_ALIAS,2)
        self.assertEqual(back['generation'],3);self.assertEqual(self.store.read()['config'],self.original)
    def test_switch_waits_for_old_logical_and_native_admissions(self):
        config=dict(slots=4,contextPerSlot=32768,known={},source='fixture')
        ctl=local.Controller(self.data,q.MODEL_ALIAS,4,native=config)
        grant=ctl.admit(*ctl.plan([])[0],'prior-ticket','Old thought',1)
        self.assertIsNotNone(grant)
        models.select(self.data,q.STANDARD_MODEL_ALIAS,1,ctl)
        self.assertFalse(ctl.refresh())
        self.assertFalse(ctl.switch_model(q.STANDARD_MODEL_ALIAS,4))
        self.assertEqual(ctl.model,q.MODEL_ALIAS)
        self.assertEqual(ctl.desired['generation'],1)
        ctl.settled(grant['id'],'prior-ticket',dict(id='result',status='finished'))
        with patch.object(local,'configured_native',return_value=config):
            self.assertTrue(ctl.switch_model(q.STANDARD_MODEL_ALIAS,4))
        self.assertEqual(ctl.model,q.STANDARD_MODEL_ALIAS)
        self.assertEqual(ctl.desired['generation'],2)
        self.assertEqual(ctl.desired['config']['lanes'],self.original['lanes'])
        self.assertFalse(ctl.last_receipt['nativeContextAttested'])
    def test_exact_alias_and_native_reasoning_budget(self):
        for model in q.SUPPORTED_MODELS:
            self.assertTrue(native.supports(dict(model=model,thinking_budget_tokens=4096,max_tokens=8192)))
            body=brain.qwen_general_reasoning(dict(model=model,thinking_budget_tokens=4096,reasoning_effort='high'),'critical')
            self.assertEqual(body['thinking_budget_tokens'],4096)
            self.assertEqual(body['temperature'],1.0)
        self.assertFalse(native.supports(dict(model='unrelated',thinking_budget_tokens=4096,max_tokens=8192)))
        with patch.object(models,'inventory',return_value=({q.MODEL_ALIAS},[])):
            with self.assertRaisesRegex(ValueError,'unavailable'):models.select(self.data,q.STANDARD_MODEL_ALIAS,1)
        self.assertEqual(self.store.read()['generation'],1)
