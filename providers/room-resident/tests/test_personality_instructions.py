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
                if value:self.assertTrue(guide.endswith(value))
                else:self.assertNotIn('Owner-provided personality instructions:',guide)
            self.assertEqual((data/'personality-instructions.txt').stat().st_mode & 0o777,0o600)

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
