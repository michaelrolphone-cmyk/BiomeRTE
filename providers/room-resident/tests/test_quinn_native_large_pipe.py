"""Real delayed Node reader, production-size multimodal data, exact EOF/cancel."""
import base64,hashlib,io,json,shutil,subprocess,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request
from PIL import Image
import quinn_config,quinn_native_decision as native
from resident_priority import Ticket,Yielded

NODE=shutil.which('node') or '/opt/homebrew/bin/node'

def payload():
    # Real 720x1280 JPEG with deterministic high-entropy texture. Its actual
    # serialized request is larger than the 207,644-byte failing production
    # request and the observed 16K pipe. No private resident image is copied.
    import random
    rng=random.Random(362)
    image=Image.frombytes('RGB',(720,1280),rng.randbytes(720*1280*3))
    jpeg=io.BytesIO();image.save(jpeg,format='JPEG',quality=60)
    uri='data:image/jpeg;base64,'+base64.b64encode(jpeg.getvalue()).decode()
    body=dict(model=quinn_config.MODEL_ALIAS,thinking_budget_tokens=4096,max_tokens=4864,
        messages=[dict(role='user',content=[dict(type='text',text='Neutral image fixture'),
            dict(type='image_url',image_url=dict(url=uri))])])
    raw=json.dumps(body).encode()
    assert len(raw)>207644
    return Request('http://127.0.0.1:1234/v1/chat/completions',data=raw)

READER=r"""
const fs=require('fs'), crypto=require('crypto');
setTimeout(()=>{
 const raw=fs.readFileSync(0),b=JSON.parse(raw);
 const image=b.messages[0].content[1].image_url.url;
 if(!image.startsWith('data:image/jpeg;base64,'))throw Error('Missing exact image');
 console.log(JSON.stringify({model:b.model,nativePrediction:{transport:'lmstudio-sdk',
   stopReason:'eosFound',appliedReasoningBudget:b.thinking_budget_tokens,appliedOutputLimit:b.max_tokens,
   fixtureBytes:raw.length,fixtureSha256:crypto.createHash('sha256').update(raw).digest('hex')},
   choices:[{finish_reason:'stop',message:{content:'{"operation":{"action":"think"}}'}}]}));
},700);
"""
@unittest.skipUnless(Path(NODE).is_file(),'Node runtime required for exact delayed pipe regression')
class NativeLargePipe(unittest.TestCase):
    def test_full_actual_image_payload_survives_delayed_reader_and_eof(self):
        req=payload();actual=[];popen=subprocess.Popen
        def spawn(*a,**kw):
            child=popen([NODE,'-e',READER],**kw);actual.append(child);return child
        with patch.object(native.subprocess,'Popen',side_effect=spawn):
            status,raw=native.request(req,Ticket())
        result=json.loads(raw)['nativePrediction']
        self.assertEqual((status,result['fixtureBytes'],result['fixtureSha256']),
                         (200,len(req.data),hashlib.sha256(req.data).hexdigest()))
        self.assertEqual(actual[0].returncode,0)
    def test_cancel_while_large_input_cannot_finish_writing(self):
        req=payload();ticket=Ticket();actual=[];popen=subprocess.Popen
        def spawn(*a,**kw):
            # Delayed reader cannot receive the complete large pipe before
            # the explicit cancellation. Only this neutral child may exit.
            child=popen([NODE,'-e',READER.replace('},700);','},2000);')],**kw)
            actual.append(child);return child
        timer=threading.Timer(.15,ticket.cancel);timer.start()
        try:
            with patch.object(native.subprocess,'Popen',side_effect=spawn),self.assertRaises(Yielded):
                native.request(req,ticket)
        finally:timer.cancel();timer.join()
        self.assertEqual(len(actual),1)
        self.assertIsNotNone(actual[0].poll())
        self.assertNotEqual(actual[0].returncode,0)
