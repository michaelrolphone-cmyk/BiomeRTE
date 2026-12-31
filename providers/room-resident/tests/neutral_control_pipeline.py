"""Run the complete browser/Cycles/encoder path on a neutral built-in scene."""
import os,sys,pathlib,tempfile,threading,json,zipfile
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import studio,capture_control as control

with tempfile.TemporaryDirectory(prefix='neutral-room-controls-') as td:
    data=pathlib.Path(td)/'data';data.mkdir()
    for frames in (1,2):
        work=data/f'work-{frames}'
        plan=dict(state=dict(x=.24,z=.32,yaw=.1,phoneHeld=True,posture='standing',clock=23.4,outfit='rose',hour=14,lamp=True,room=dict(daylight=0,ceiling=35,ceilingColor='#ff0000')),frames=frames,fps=24,lens='front',width=128,height=192,samples=2,models=[],portraitDigest=None,renderProfile='v2',controlData='union-v1',kind='photo' if frames==1 else 'video')
        assert studio.render(data,plan,work,threading.Event(),lambda n:False)
        master,poster=studio.encode(work,plan)
        bundle=control.bundle(work/'controls',plan,work/'controls.zip')
        with zipfile.ZipFile(bundle) as z:
            m=json.loads(z.read('manifest.json'))
            assert (m['frames'],m['width'],m['height'])==(frames,128,192)
            assert len(z.namelist())==1+4*frames and z.testzip() is None
            print('Neutral full pipeline',frames,master.stat().st_size,poster.stat().st_size,bundle.stat().st_size,m['depth']['rangeMm'],flush=True)
