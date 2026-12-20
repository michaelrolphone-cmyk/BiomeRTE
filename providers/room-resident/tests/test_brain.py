import io
import json
import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile

import brain


class ModelTest(unittest.TestCase):
    def test_only_local_inference_with_action_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            cfg = brain.read_config(data)
            obs = {'available':{'walk':['bed'],'wait':[]},'unread':True}
            decision = {'action':'walk','target':'bed','intent':'rest'}
            reply = {'model':cfg['model'],'choices':[{'message':{'content':json.dumps(decision)}}]}
            with patch.object(brain,'SHARE',data), patch.object(brain.LOCAL,'open',
                    return_value=io.BytesIO(json.dumps(reply).encode())) as call:
                self.assertEqual(brain.choose(cfg,obs,b'eyes',b'photo'),decision)
                request = call.call_args.args[0]
            self.assertEqual(request.full_url, 'http://127.0.0.1:1234/v1/chat/completions')
            payload = json.loads(request.data)
            self.assertEqual(payload['response_format']['json_schema']['schema']['properties']['action']['enum'], ['walk','wait'])
            self.assertEqual([v['type'] for v in payload['messages'][1]['content']],['text','image_url','image_url'])
            self.assertNotIn('tools',payload)
            self.assertIsNone(brain.LocalOnly().redirect_request(None,None,None,None,None,None))
