"""Neutral packet custody, no rental, production source/record untouched."""
import contextlib,http.client,json,struct,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from urllib.parse import urlsplit
import remote_cycles as rc
import studio

def packet(index,width=64,height=48):
    # Neutral textile plane, no captured resident or actual source model.
    points=[-4.,-4.,-3.,4.,-4.,-3.,4.,4.,-3.,-4.,-4.,-3.,4.,4.,-3.,-4.,4.,-3.]
    xyz=struct.pack("<"+"f"*len(points),*points)
    identity=[1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.]
    mesh=dict(id=1,name="Neutral cloth plane",matrix=identity,position=[0,len(xyz)])
    if index==0:
        mesh["material"]=dict(name="Ivory jersey",system="Top",character=True,map=None,mirror=False,
            unlit=False,color=[.4,.5,.6],opacity=1.,metalness=0.,roughness=.5,emissive=[0.,0.,0.])
    header=dict(index=index,camera=dict(lens="rear",matrix=identity,fov=50,near=.05,far=35,focus=3.),
                textures=[],lights=[],meshes=[mesh],
                pose={"NeutralPoint":{"world":[0,0,-3],"pixel":[width/2,height/2],"inFrame":True}})
    meta=json.dumps(header).encode()
    return struct.pack("<I",len(meta))+meta+xyz

def recording():
    return dict(kind="video",frames=3,fps=24,width=64,height=48,samples=8,lens="rear",models=[],
                portraitDigest=None,renderProfile="v2",state={"clock":23.4},timeline=[dict(set={},remove=[])]*3)

class FrozenRay(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
    def test_photo_quality_defaults_preserve_input_and_clip_prefix(self):
        original=recording();before=json.dumps(original,sort_keys=True)
        replay,plan=rc.clip_plan(original,dict(frames=2,startFrame=1,raySamples=32,rayQuality="photo",useControls=True))
        self.assertEqual((plan["samples"],plan["cyclesQuality"],plan["device"]),(32,"photo","CUDA"))
        self.assertEqual((plan["skipFrames"],plan["selectFrames"],replay["frames"]),(1,2,3))
        self.assertEqual(plan["sourceSamples"],8)
        self.assertEqual(json.dumps(original,sort_keys=True),before)
        self.assertNotIn("timeline",plan)
    @contextlib.contextmanager
    def fake_browser(self,args,log):
        url=urlsplit(args[-1])
        def send(i):
            with contextlib.closing(http.client.HTTPConnection(url.hostname,url.port,timeout=3)) as h:
                h.request("POST",f"/frame/{i}",packet(i),{"Authorization":"Bearer "+url.fragment})
                response=h.getresponse();response.read();self.assertEqual(response.status,204)
        # More than the normal studio backpressure window; every packet is retained.
        for i in range(3):send(i)
        yield Mock(poll=lambda:None)
    def test_real_socket_frozen_bundle_and_tamper_detection(self):
        job=dict(frames=3,useControls=False)
        with patch.object(studio,"child",self.fake_browser),patch.object(studio,"command",return_value="neutral-browser"):
            first=rc.prepare_packets(self.root,recording(),job,self.root,lambda:None)
            second=rc.prepare_packets(self.root,recording(),job,self.root,lambda:None)
        self.assertEqual(first,second)
        names=[x[1] for x in rc.bundle_entries(self.root)]
        self.assertEqual([x for x in names if x.endswith(".bin")],["ray-packets/0.bin","ray-packets/1.bin","ray-packets/2.bin"])
        self.assertIn("remote_cycles_bootstrap.sh",names);self.assertNotIn("recording.json",names)
        (self.root/"ray-packets/1.bin").write_bytes(packet(2))
        with self.assertRaises(ValueError):rc.validate_packets(self.root/"ray-packets")

if __name__=="__main__":unittest.main()
