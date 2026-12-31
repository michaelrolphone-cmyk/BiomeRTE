"""Actual neutral two-frame Cycles render; no resident media or models."""
import json,sys,tempfile
from pathlib import Path
import bpy,numpy as np
from mathutils import Matrix
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cycles_scene import Studio

with tempfile.TemporaryDirectory() as td:
    root=Path(td);studio=Studio(64,48,1,'CPU',video=True)
    studio.camera.matrix_world=Matrix.Identity(4)
    studio.camera.data.lens=28
    studio.camera.data.clip_start=.05;studio.camera.data.clip_end=35
    mesh=bpy.data.meshes.new('Neutral plane')
    mesh.from_pydata([(-4,-4,0),(4,-4,0),(4,4,0),(-4,4,0)],[],[(0,1,2,3)])
    mesh.update();plane=studio._add('Neutral plane',mesh)
    def frame(path,index):
        plane.location.z=-(2+index)
        studio.number=index
        return {'index':index,'camera':{'far':35,'matrix':list(np.eye(4).flatten())},
                'pose':{'UpperArmR':{'world':[0,0,-2],'pixel':[16,10],'inFrame':True},
                        'UpperArmL':{'world':[0,0,-2],'pixel':[48,10],'inFrame':True}}}
    studio.apply_frame=frame
    for index in range(2):
        studio.render(root/'unused',root/f'{index:06d}.jpg',index,controls=root/'controls')
        assert (root/f'{index:06d}.jpg').stat().st_size>0
        m=json.loads((root/'controls'/f'{index:06d}.pose.json').read_text())
        assert m['frame']==index
        # Decode the exact PNG (16-bit) via Blender rather than relying on Pillow.
        import struct,zlib
        raw=(root/'controls'/f'{index:06d}.depth-mm.png').read_bytes()
        assert raw[:8]==b'\x89PNG\r\n\x1a\n'
        pos=8;chunks=[]
        while pos<len(raw):
            n,tag=struct.unpack('>I4s',raw[pos:pos+8])
            if tag==b'IDAT':chunks.append(raw[pos+8:pos+8+n])
            pos+=12+n
        encoded=np.frombuffer(zlib.decompress(b''.join(chunks)),np.uint8).reshape(48,129)
        assert (encoded[:,0]==1).all()
        pixels=encoded[:,1:].copy()
        for off in range(2):pixels[:,off::2]=np.cumsum(pixels[:,off::2],axis=1,dtype=np.uint64).astype(np.uint8)
        mm=pixels.view('>u2').reshape(48,64)
        print('DEPTH',index,'center',mm[24,32],flush=True)
        assert abs(int(mm[24,32])-(2+index)*1000)<30,mm[24,32]
    print('Neutral two-frame RGB, actual depth and aligned pose sidecars passed.',flush=True)
