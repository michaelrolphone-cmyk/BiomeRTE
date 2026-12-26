import json,tempfile,threading,unittest,urllib.request,urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import brain,resident_interface,server

class PersonalityInstructions(unittest.TestCase):
    def test_exact_private_persistence_and_next_thought_injection(self):
        with tempfile.TemporaryDirectory() as temp:
            data=Path(temp)
            self.assertEqual(resident_interface.read_personality_instructions(data),'')
            cfg=dict(model='local',slot=False,vision=False,personality='A baseline persona.')
            o=dict(available={'wait':[]},thinkingDepth='quick')
            for value in ['My own instructions.\nBe curious.','A revised instruction.','']:
                self.assertEqual(resident_interface.save_personality_instructions(data,value),value)
                with patch.object(brain,'_infer',return_value=dict(operation=dict(action='wait'))) as infer:
                    brain.resident_choose(cfg,o,service=SimpleNamespace(data=data))
                guide=infer.call_args.args[2]
                self.assertIn(cfg['personality'],guide)
                if value:self.assertIn(value,guide)
                else:self.assertNotIn('Owner-provided personality instructions:',guide)
            self.assertEqual((data/'personality-instructions.txt').stat().st_mode & 0o777,0o600)

    def test_full_prompt_default_and_literal_override(self):
        cfg=dict(model='local',slot=False,vision=False,personality='A baseline persona.')
        default=brain.default_resident_prompt(cfg)
        for depth,(_,desc) in brain.RESIDENT_DEPTHS.items():
            for phone in (True,False):
                for custom in ('','Keep exploring.'):
                    expected=brain.RESIDENT_GUIDE+('\n'+brain.RESIDENT_HANDSET if phone else '')
                    expected+='\nYou can explore spatialAttention by topic or event and teach it what is relevant through attention.feedback. For physical work you can give SenseNova a single outcome via novaGoal alongside think or any other choice. It can keep acting independently while you talk or think. Periodic reviews show observed results. Leave the goal alone, revise, pause or end it as you see fit. Share only a physical goal suitable for the remote worker.'
                    expected+='\n'+desc+'\n'+cfg['personality']
                    if custom:expected+='\nOwner-provided personality instructions:\n'+custom
                    expected+='\nBody, clothing, hair and energy are observations. Stale fit readings are uncertain; keep private measurements private.'
                    self.assertEqual(resident_interface.render_system_prompt(default,depth,phone,custom),expected)
        with tempfile.TemporaryDirectory() as temp:
            data=Path(temp)
            for literal in ('My exact editable prompt.\n','', 'Only {{#quick}}fast{{/quick}}{{#deep}}deep{{/deep}}.'):
                resident_interface.save_system_prompt(data,literal)
                self.assertEqual(resident_interface.read_system_prompt(data,default),literal)
                for depth in ('quick','deep'):
                    obs=dict(available={'wait':[]},thinkingDepth=depth)
                    expected=resident_interface.render_system_prompt(literal,depth,False,'')
                    with patch.object(brain,'_infer',return_value=dict(operation=dict(action='wait'))) as infer:
                        brain.resident_choose(cfg,obs,service=SimpleNamespace(data=data))
                    self.assertEqual(infer.call_args.args[2],expected)
                    with patch.object(brain,'complete_deliberation',return_value=dict(operation=dict(action='wait'))) as call:
                        brain._infer({}, {}, expected, {}, 'resident_decision',None)
                    self.assertEqual(call.call_args.args[0]['messages'][0]['content'],expected)
            self.assertEqual((data/'system-prompt.txt').stat().st_mode & 0o777,0o600)

    def test_owner_only_http_endpoint(self):
        with tempfile.TemporaryDirectory() as temp:
            app=server.Resident(Path(temp)/'data');http=server.Server(app,0)
            t=threading.Thread(target=http.serve_forever,daemon=True);t.start()
            try:
                url='http://127.0.0.1:%d/api/personality-instructions'%http.server_address[1]
                def request(role,value=None):
                    data=None if value is None else json.dumps({'instructions':value}).encode()
                    req=urllib.request.Request(url,data=data,headers={'Authorization':'Bearer '+app.keys[role],'Content-Type':'application/json'})
                    with urllib.request.urlopen(req,timeout=5) as r:return json.load(r)
                self.assertEqual(request('owner'),{'instructions':''})
                self.assertEqual(request('owner','Be curious.\nOwn your interests.'),{'instructions':'Be curious.\nOwn your interests.'})
                self.assertEqual(request('owner'),{'instructions':'Be curious.\nOwn your interests.'})
                for role in ('phone','coach','renderer'):
                    with self.assertRaises(urllib.error.HTTPError):request(role)
                    with self.assertRaises(urllib.error.HTTPError):request(role,'unapproved')
                self.assertEqual(request('owner'),{'instructions':'Be curious.\nOwn your interests.'})
            finally:http.shutdown();t.join(5);http.server_close();app.world.db.close()

if __name__=='__main__':unittest.main()
