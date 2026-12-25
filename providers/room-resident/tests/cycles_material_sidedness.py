"""Neutral scene packet exercises sidedness in final Cycles RGB and actual Z."""
import json,struct,sys,tempfile,zlib
from pathlib import Path
import bpy,numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cycles_scene import Studio

def depth_png(path,w,h):
    raw=path.read_bytes();pos=8;chunks=[]
    while pos<len(raw):
        n,tag=struct.unpack('>I4s',raw[pos:pos+8])
        if tag==b'IDAT':chunks.append(raw[pos+8:pos+8+n])
        pos+=12+n
    encoded=np.frombuffer(zlib.decompress(b''.join(chunks)),np.uint8).reshape(h,1+2*w)
    assert (encoded[:,0]==1).all()
    pixels=encoded[:,1:].copy()
    for off in range(2):pixels[:,off::2]=np.cumsum(pixels[:,off::2],axis=1,dtype=np.uint64).astype(np.uint8)
    return pixels.view('>u2').reshape(h,w)

def material(color,side=None):
    m=dict(name='Neutral paint',color=color,emissive=[0,0,0],roughness=.75,metalness=0,opacity=1,
           map=None,mirror=False,unlit=True,character=False,transparent=False,alphaTest=0)
    if side is not None:m['side']=side
    return m

def packet(path,index,side):
    chunks=[];meshes=[]
    def plane(z,orientation,color,side):
        # CCW faces +Z; reverse winding for the exterior wall facing -Z.
        p=np.array([[-4,-4,z],[4,-4,z],[4,4,z],[-4,-4,z],[4,4,z],[-4,4,z]],dtype='<f4')
        if orientation<0:p=p.reshape(2,3,3)[:,::-1,:].copy().reshape(-1,3)
        data=p.tobytes();offset=sum(map(len,chunks));chunks.append(data)
        meshes.append(dict(id=len(meshes),name='Neutral plane',matrix=np.eye(4).T.ravel().tolist(),
                          position=[offset,len(data)],material=material(color,side)))
    plane(-1,-1,[1,0,0],side)
    plane(-3,1,[0,0,1],'double')
    doc=dict(index=index,camera=dict(lens='owner',matrix=np.eye(4).T.ravel().tolist(),fov=50,near=.05,far=35,focus=3),
             lights=[],textures=[],meshes=meshes,pose={'UpperArmR':{'world':[0,0,-3],'pixel':[24,16],'inFrame':True}})
    body=json.dumps(doc).encode();path.write_bytes(struct.pack('<I',len(body))+body+b''.join(chunks))

with tempfile.TemporaryDirectory() as td:
    root=Path(td)
    for side,expected in [('front',3000),('back',1000),('double',1000),(None,1000)]:
        studio=Studio(48,32,1,'CPU')
        shot=root/'packet.bin';packet(shot,0,side)
        output=root/'rgb.jpg';controls=root/'controls';controls.mkdir(exist_ok=True)
        studio.render(shot,output,0,controls=controls)
        depth=depth_png(controls/'000000.depth-mm.png',48,32)[16,24]
        image=bpy.data.images.load(str(output),check_existing=False)
        px=np.array(image.pixels[:]).reshape(32,48,4)[16,24,:3]
        bpy.data.images.remove(image)
        print('Visibility',side,'center RGB',px.tolist(),'depth',depth,flush=True)
        assert abs(int(depth)-expected)<40, (side,depth,expected)
        assert (px[2]>px[0] if expected==3000 else px[0]>px[2]),(side,px)
        bpy.data.scenes.remove(studio.scene)
    print('Neutral front/back/double/legacy RGB and depth parity passed.',flush=True)
