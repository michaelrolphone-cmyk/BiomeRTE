import base64,contextlib,io,json,struct,tempfile,time,unittest,http.client
from pathlib import Path
from PIL import Image
import capture_proof,studio,video_transform
from test_capture_proof import source,scene
from test_remote_cycles import recording

def image(fmt,w,h):
    b=io.BytesIO();Image.new('RGB',(w,h),(1,2,3)).save(b,format=fmt)
    return base64.b64encode(b.getvalue()).decode()

class OwnerRetainedOnePass(unittest.TestCase):
    def test_raw_and_retained_packet_are_one_exact_transfer(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);work=Path(tmp.name)
        plan=dict(recording(),kind='photo',frames=1,rawReplay=True,rawStart=0,rawEnd=1,
                  preserveOwnerRaster=True,retainOwnerRay=True,traceIndices=[0],
                  capturePhysical=source(1,[0]),stillRefinementDeadline=time.time()+60,
                  width=64,height=48,controlData=None)
        plan.pop('rayKeyframes',None)
        ray=scene(0,0,status='incomplete',material={'status':'retained-source'},contact={'status':'retained-source'})
        n=int.from_bytes(ray[:4],'little');meta=json.loads(ray[4:4+n])
        raster=dict(jpeg=image('JPEG',64,48),depth=image('PNG',64,48),
                    geometry=dict(camera=meta['camera'],pose=meta['pose']))
        blob=struct.pack('<I',len(ray))+ray+json.dumps(raster).encode()
        with studio.feed(work,plan,work,handler=video_transform.RawFeed) as server:
            with contextlib.closing(http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=4)) as c:
                c.request('POST','/frame/0',blob,{'Authorization':'Bearer '+server.key})
                r=c.getresponse();message=r.read();self.assertEqual(r.status,204,message)
            self.assertEqual(server.index,1)
        self.assertEqual((work/'retained.bin').read_bytes(),ray)
        self.assertEqual(json.loads((work/'retained.physical.json').read_bytes())['status'],'incomplete')
        self.assertEqual(json.loads((work/'owner-raster.json').read_bytes())['geometry'],raster['geometry'])
        self.assertTrue((work/'000000.png').is_file())

if __name__=='__main__':unittest.main()
