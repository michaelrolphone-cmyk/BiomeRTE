import unittest,tempfile,json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import brain,resident_interface,world,phone_control

class CapabilityEffects(unittest.TestCase):
    def test_actual_room_actions_are_described_without_changing_choices(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=world.World(Path(tmp)/'room.sqlite',10,portrait=True,silk=True)
            try:
                w.autonomous_resident=True
                for place in ('vanity','bed','rug','closet'):
                    for posture in ('standing','sitting','lying'):
                        w.s['x'],w.s['z'],w.s['yaw']=world.places(w.s)[place]
                        w.s['posture']=posture
                        o=brain.resident_context({'available':w.choices(10)})
                        a=o['available'];original=json.loads(json.dumps(a))
                        e=resident_interface.capability_effects(a)
                        self.assertEqual(set(e),set(a))
                        self.assertEqual(a,original)
                        for k,v in e.items():self.assertTrue(v,k)
            finally:w.db.close()
    def test_android_uses_only_exposed_verbs_and_distinguishes_effect_from_evidence(self):
        for sensitive in (True,False):
            ui=dict(sensitive=sensitive,package='com.example.privatecalculator',nodes=[{'editable':True,'focused':True,'editorState':'populated'}],
                canReplace=True,canCompose=True,internet=True,physical=False,apps=[phone_control.PLAY],catalog=['com.example.other'])
            verbs=phone_control.targets(ui);a={'phone':verbs}
            e=resident_interface.capability_effects(a)['phone']
            self.assertEqual(set(e),set(verbs))
            for v in e:self.assertEqual(len(e[v]),2)
            if not sensitive:
                self.assertIn('not submission',e['type'][0])
                self.assertIn('visible control',e['tap'][0])
                self.assertIn('nothing is published',e['compose'][1])
    def test_semantics_arrive_in_model_observation_without_schema_or_guide_changes(self):
        cfg=dict(model='local',slot=False,vision=False,personality='Fictional resident.')
        o=dict(available={'pick_up':[],'express':['Smile'],'wait':[],'phone':['tap','type']},thinkingDepth='quick')
        with patch.object(brain,'_infer',return_value=dict(operation=dict(action='pick_up'))) as infer:
            result=brain.resident_choose(cfg,o)
        args=infer.call_args.args
        # The world offers physical operations. The resident adds its native
        # cognitive operations before generating both descriptions and schema.
        offered=dict(o['available'],think=[],context_lookup=[])
        self.assertEqual(args[3]['available'],offered)
        self.assertEqual(args[3]['capabilityEffects'],resident_interface.capability_effects(offered))
        self.assertEqual(args[0]['response_format']['json_schema']['schema'],resident_interface.schema(offered,args[3]))
        self.assertEqual(result['action'],'pick_up')
        self.assertIn('phoneHeld becomes true',args[3]['capabilityEffects']['pick_up'][1])
