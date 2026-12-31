"""Offline replay transport and source admission. No model weights or rental."""
import base64,contextlib,hashlib,http.client,io,json,os,sqlite3,struct,tempfile,threading,types,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from PIL import Image
import auto_media_pipeline as auto
import camera_roll as roll
import capture_control
from photo_transform import PhotoJobs
import production_video
import studio
from test_remote_cycles import packet


def encoded(color,fmt):
    stream=io.BytesIO()
    Image.new('RGB',(64,48),color).save(stream,format=fmt)
    return base64.b64encode(stream.getvalue()).decode()


class SparseCapture(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.data=Path(tmp.name)
        self.db=sqlite3.connect(self.data/'room.sqlite');self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)')
        roll.init(self.db)
        self.uid='d'*32
        self.db.execute('INSERT INTO photos VALUES(?,?,?)',(self.uid,b'poster','renderer'))
        auto.set_settings(self.db,dict(enabled=True,raySamples=1,useControls=False))
        recipe=dict(kind='video',lens='rear',frames=96,fps=24,width=64,height=48,samples=12,
                    renderProfile='v2',models=[],portraitDigest=None,state=dict(clock=1.0))
        roll.enqueue(self.db,self.uid,1,recipe)
        self.plan=json.loads(self.db.execute('SELECT recipe FROM renders').fetchone()[0])
        self.work=self.data/'frames'
        self.runs=[]
        self.real_child=studio.child
        self.bad=False

    @contextlib.contextmanager
    def process(self,cmd,log):
        if '--background' in cmd:
            folder=Path(cmd[-1]);settings=json.loads((folder/'plan.json').read_text())
            self.runs.append((settings['resume'],settings['frames']))
            self.assertEqual(settings['rayKeyframes'],self.plan['rayKeyframes'])
            self.assertIsNone(settings['controlData'])
            if os.environ.get('ROOM_TEST_SPARSE_CYCLES')=='1':
                with self.real_child(cmd,log) as child:yield child
                return
            for i in range(settings['resume'],settings['frames']):
                Image.new('RGB',(64,48),(i,7,5)).save(folder/f'{i:06d}.png')
        else:
            self.runs.append('replay')
            url=urlsplit(cmd[-1])
            headers={'Authorization':'Bearer '+url.fragment}
            conn=http.client.HTTPConnection(url.hostname,url.port,timeout=5)
            conn.request('GET','/job',headers=headers);job=json.loads(conn.getresponse().read())
            self.assertEqual(job['traceIndices'],self.plan['rayKeyframes'])
            rgb=encoded((8,9,10),'JPEG')
            for i in range(job['frames']):
                geometry=dict(camera=dict(far=35),pose={'Nose':dict(pixel=[10,10],inFrame=True)})
                body=json.dumps(dict(jpeg=rgb,depth=encoded((4,i,0),'PNG'),geometry=geometry)).encode()
                if i in job['traceIndices']:
                    ray=packet(job['traceIndices'].index(i)+int(self.bad))
                    body=struct.pack('<I',len(ray))+ray+body
                conn.request('POST',f'/frame/{i}',body=body,headers=headers)
                response=conn.getresponse();response.read()
                self.assertEqual(response.status,500 if self.bad else 204)
                if self.bad:break
            conn.close()
        yield types.SimpleNamespace(poll=lambda:0,returncode=0)

    def render(self):
        def command(name,*args):
            if name=='blender' and os.environ.get('ROOM_TEST_SPARSE_CYCLES')=='1':return 'blender'
            return name
        with patch.object(studio,'command',command),patch.object(studio,'child',self.process):
            return studio.render(self.data,self.plan,self.work,threading.Event(),lambda i:False)

    def test_complete_motion_sparse_exposures_and_resume(self):
        self.assertTrue(self.render())
        self.assertEqual(self.runs,['replay',(0,3)])
        self.assertEqual(studio.sparse_progress(self.work,self.plan),96)
        rays=self.work/'rays'
        self.assertEqual(len(list(rays.glob('*.png'))),3)
        first=(rays/'000000.png').stat().st_mtime_ns
        (rays/'000002.png').unlink()
        self.assertEqual(studio.sparse_progress(self.work,self.plan),95)
        self.assertTrue(self.render())
        self.assertEqual(self.runs,['replay',(0,3),(2,3)])
        self.assertEqual((rays/'000000.png').stat().st_mtime_ns,first)
        master,_=studio.encode(self.work,self.plan)
        info=dict(self.plan,sourceCaptureId=self.uid,sourceSha256=hashlib.sha256(master.read_bytes()).hexdigest())
        item=roll.items(self.db,self.uid)
        roll.gallery(self.data).mkdir(exist_ok=True)
        master.replace(roll.path(self.data,item))
        archive=capture_control.bundle(self.work/'controls',info,roll.control_path(self.data,item),ray_folder=rays)
        with zipfile.ZipFile(archive) as z:
            meta=json.loads(z.read('manifest.json'))
            self.assertEqual([row['index'] for row in meta['rayKeyframes']],[0,48,95])
            self.assertEqual(meta['depth']['surface'],'Raster camera true depth')
            for i in range(96):
                self.assertEqual(json.loads(z.read(f'pose/{i:06d}.json'))['frame'],i)
                with Image.open(io.BytesIO(z.read(f'depth-mm/{i:06d}.png'))) as depth:
                    self.assertEqual(depth.getpixel((10,10)),1024+i)
        self.db.execute("UPDATE renders SET status='ready',completed=96");self.db.commit()
        world=types.SimpleNamespace(db=self.db,lock=threading.RLock())
        with patch('photo_transform.executable'),patch('photo_transform.model_snapshot'),patch.object(PhotoJobs,'ensure_worker'):
            self.assertTrue(auto.queue_ready(world,self.data))
        jobs=PhotoJobs(self.data);job=jobs.read(self.plan['autoPipelineJob'])
        self.assertEqual(job['wanWindowPolicy'],'continuity-v2')
        self.assertEqual(job['rayKeyframes'],[0,48,95])
        path=jobs.folder(job['id'])
        files,_=production_video.ray_inputs(path,job,job['rayKeyframes'],lambda:None)
        self.assertEqual([f.read_bytes() for f in files],[(rays/f'{i:06d}.png').read_bytes() for i in range(3)])
        with self.assertRaisesRegex(ValueError,'frozen recording'):
            production_video.ray_inputs(path,dict(job,sourceCaptureId='e'*32),job['rayKeyframes'],lambda:None)
        files[1].write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'changed'):
            production_video.ray_inputs(path,job,job['rayKeyframes'],lambda:None)

    def test_extra_contact_exposures_reach_cycles(self):
        from test_adaptive_keyframes import recording
        recipe=recording(lambda i:dict(grip=dict(id='brush',contact=20<=i<64)))
        self.plan=auto.prepare(self.db,self.uid,dict(recipe,width=64,height=48))
        self.assertEqual(self.plan['rayKeyframes'],[0,20,48,64,95])
        self.assertTrue(self.render())
        self.assertEqual(self.runs,['replay',(0,5)])
        self.assertEqual(studio.sparse_progress(self.work,self.plan),96)
        self.assertEqual(len(list((self.work/'rays').glob('*.png'))),5)

    def test_invalid_packet_stops_before_blender(self):
        self.bad=True
        with self.assertRaises(studio.CameraError):self.render()
        self.assertEqual(self.runs,['replay'])
        self.assertFalse((self.work/'000000.png').exists())

    def test_wrong_boundaries_rejected_before_replay(self):
        self.plan['rayKeyframes']=[0,80,95]
        with self.assertRaises(studio.CameraError):self.render()
        self.assertFalse(self.runs)
