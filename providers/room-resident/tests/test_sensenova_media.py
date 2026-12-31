import base64,hashlib,io,json,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import sensenova_media as media
import sensenova_provider as provider
import sensenova_android as android
import remote_sensenova as remote
import resident_nova as nova
import vast_compute as vast
from mflux_jobs import atomic_json

def frame(size,fmt='JPEG'):
    im=Image.new('RGB',size,'black')
    # Each distinct quadrant must remain at its normalized original location.
    x,y=size
    for bounds,color in [((0,0,x//2,y//2),'red'),((x//2,0,x,y//2),'green'),((0,y//2,x//2,y),'blue'),((x//2,y//2,x,y),'white')]:
        im.paste(color,bounds)
    buf=io.BytesIO();im.save(buf,fmt);return buf.getvalue()

class Media(unittest.TestCase):
    def test_full_frame_aspect_and_normalized_targets(self):
        for original,expected,fmt in [((720,1600),(706,1568),'JPEG'),((1600,720),(1568,706),'JPEG'),((1600,2000),(1254,1568),'PNG')]:
            with self.subTest(original=original):
                raw=frame(original,fmt)
                digest=hashlib.sha256(raw).hexdigest()
                asset,g=media.fit_bytes(raw)
                self.assertEqual(g['sourceSize'],list(original));self.assertEqual(g['modelSize'],list(expected))
                self.assertEqual(g['sourceSHA256'],digest);self.assertTrue(g['resized'])
                resized=base64.b64decode(asset['data_base64'])
                self.assertEqual(g['modelSHA256'],hashlib.sha256(resized).hexdigest())
                self.assertEqual(hashlib.sha256(raw).hexdigest(),digest)
                before=Image.open(io.BytesIO(raw));after=Image.open(io.BytesIO(resized))
                for u,v in ((.25,.25),(.75,.25),(.25,.75),(.75,.75)):
                    a=before.getpixel((int(u*before.width),int(v*before.height)))
                    b=after.getpixel((int(u*after.width),int(v*after.height)))
                    self.assertLess(max(abs(m-n) for m,n in zip(a,b)),5)
    def test_already_valid_keeps_exact_bytes_and_protected_stays_omitted(self):
        for size,fmt in [((720,1280),'JPEG'),((1568,960),'JPEG'),((360,640),'PNG')]:
            raw=frame(size,fmt)
            asset,g=media.observed_asset('data:image/'+fmt.lower()+';base64,'+base64.b64encode(raw).decode())
            self.assertEqual(base64.b64decode(asset['data_base64']),raw);self.assertFalse(g['resized'])
        body,_=provider.build_request({'android':{'sensitive':True}},'Observe room','verify',{'room':frame((360,640)),'android':b'not an image'})
        self.assertEqual(set(body['state']['observedViews']),{'room'});self.assertNotIn('observedViewGeometry',body['state'])
    def test_android_geometry_retained_in_domain_and_bbox_with_original_units(self):
        raw=frame((720,1600))
        ui=dict(package='org.example.reader',view='actual-view',frameSequence=51,bridgeInstance='phone-A',
                device='play',physical=True,blocked='',sensitive=False,apps=['org.example.reader'],catalog=[],internet=True,
                nodes=[dict(label='Target',clickable=True,editable=False,focused=False,x=250,y=500,bounds=[200,400,300,600])])
        snapshot=dict(ui=ui,frame=raw,meta=dict(screenSize=[720,1600],screenSHA256=hashlib.sha256(raw).hexdigest(),
                      phoneAccess='held',frameSequence=51,view='actual-view',capturedAt=1234.5),
                      room=dict(eye=frame((360,640)),telemetry={},facts=dict(body={}),available={}))
        body=android.payload(snapshot,'Observed target','bbox')
        state=body['state'];g=state['observedViewGeometry']['android']
        self.assertEqual((g['sourceSize'],g['modelSize'],g['frameSequence'],g['view']),([720,1600],[706,1568],51,'actual-view'))
        self.assertEqual(g['sourceSHA256'],snapshot['meta']['screenSHA256']);self.assertEqual(g['capturedAt'],1234.5)
        self.assertEqual(state['android']['controls'][0]['x'],.25)
        self.assertEqual(state['android']['controls'][0]['y'],.5)
        self.assertEqual(snapshot['meta']['screenSize'],[720,1600]);self.assertEqual(snapshot['frame'],raw)
        point=android._visual_mapping(snapshot['meta'],{'x':250,'y':500},{})['points'][0]
        self.assertEqual(point['projectedPixel'],[180,800])
        def model(request):
            self.assertEqual(set(request['state']['observedViews']),{'room','android'})
            self.assertEqual(request['state']['observedViewGeometry']['android'],g)
            for asset in request['assets'].values():
                self.assertLessEqual(max(media.dimensions(base64.b64decode(asset['data_base64']))),1568)
            key=next(k for k,v in request['questions']['choice_0']['criteria'].items() if v.startswith('Choose an actual Android'))
            return {'answers':{'choice_0':{'choice':key}}}
        self.assertEqual(android.choose_domain(SimpleNamespace(predict=model),snapshot,'Read current page',[]),'android')
    def test_authenticated_input_rejection_is_not_a_decision(self):
        import re
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);sid='a'*32;session=remote.sessions(data)/sid;session.mkdir(parents=True)
            atomic_json(session/'session.json',dict(id=sid,status='ready',connection=dict(ssh_host='fixture',ssh_port=22)))
            atomic_json(session/'vast-lease.json',dict(label='fixture',state='active',id=10,deadline=time.time()+1000))
            native={};calls=[]
            def send(ssh,cmd,data=None,**kwargs):
                calls.append(cmd)
                if cmd.startswith('curl'):
                    native.update(schema=1,sessionId=sid,requestId=re.search(r'X-Biome-SenseNova-Request-ID: ([a-f0-9]+)',cmd)[1],
                                  decisionTraceId=re.search(r'X-Biome-SenseNova-Decision-ID: ([a-f0-9]+)',cmd)[1],
                                  status='rejected',nativeError={'code':'invalid_input'},shape={'assets':[{'dimensions':[720,1600]}]})
                    raise vast.CloudUnavailable('Authenticated SenseNova SSH command failed (exit 22)')
                return json.dumps(native).encode()
            p=remote.RemoteDecisionProvider(data,sid)
            with patch.object(remote,'local_ssh',return_value=['test']),patch.object(remote,'send',side_effect=send):
                with self.assertRaises(media.ProviderInputRejected) as caught:p.predict({'state':{},'questions':{}})
            self.assertEqual(caught.exception.request_id,native['requestId']);self.assertIn('720×1600',str(caught.exception))
            self.assertEqual(len(calls),2);self.assertTrue(calls[1].startswith('cat '))
            row=json.loads((session/'inference-receipts'/(''+native['requestId']+'.json')).read_text())
            self.assertEqual(row['status'],'rejected');self.assertEqual(row['nativeReceipt']['status'],'rejected')

if __name__=='__main__':unittest.main()
