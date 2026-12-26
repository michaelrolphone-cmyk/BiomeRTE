"""Actual neutral frozen geometry through the production Cycles batch, no resident."""
from pathlib import Path
import json,struct,sys,tempfile
import bpy
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cycles_scene import Studio
import cycles_batch

IDENTITY=[1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.]

def packet(index=0,lens='rear'):
    raw=bytearray();parts=[]
    def surface(name,character,points,matrix=IDENTITY):
        xyz=np.asarray(points,np.float32).tobytes()
        spec=dict(id=len(parts),name=name,matrix=matrix,position=[len(raw),len(xyz)])
        raw.extend(xyz)
        if not index:spec["material"]=dict(name="Neutral gray",character=character,system="",map=None,mirror=False,
           unlit=False,color=[.27,.27,.27],opacity=1.,metalness=0.,roughness=1.,emissive=[0.,0.,0.])
        parts.append(spec)
    def plane(name,character,x0,x1,y0,y1,z):
        surface(name,character,[(x0,y0,z),(x1,y0,z),(x1,y1,z),(x0,y0,z),(x1,y1,z),(x0,y1,z)])
    plane("Backdrop",False,-3,3,-3,3,-3.5)
    plane("Subject cloth",True,-1.3,-.15,-.75,.75,-3.)
    # Side panel and floor bounce light back onto the actual subject/backdrop.
    surface("Neutral floor",False,[(-3,-1.05,-4),(3,-1.05,-.8),(3,-1.05,-4),(-3,-1.05,-4),(-3,-1.05,-.8),(3,-1.05,-.8)])
    hdr=dict(index=index,camera=dict(lens=lens,matrix=IDENTITY,fov=50,near=.05,far=35,focus=3.),
        textures=[],lights=[dict(name="Neutral lamp",type="PointLight",intensity=6.,position=[0,.4,-.5],color=[1.,1.,1.])],meshes=parts)
    encoded=json.dumps(hdr).encode()
    return struct.pack("<I",len(encoded))+encoded+raw

def image(path):
    im=bpy.data.images.load(str(path),check_existing=False)
    try:
        n=np.empty(len(im.pixels),np.float32);im.pixels.foreach_get(n)
        return n.reshape(im.size[1],im.size[0],4)[::-1,:,:3].copy()
    finally:bpy.data.images.remove(im)

def luminance(rgb):return rgb @ np.array([.2126,.7152,.0722])

def metrics(a,b,mode):
    # Top-down pixel regions: inner subject panel and opposite backdrop.
    y0,y1=26,45
    A,B=luminance(a),luminance(b)
    result={}
    for name,(x0,x1) in {"subject":(19,43),"background":(57,81)}.items():
        base=A[y0:y1,x0:x1];bright=B[y0:y1,x0:x1]
        result[name]={"baseline":float(base.mean()),"bright":float(bright.mean()),"ratio":float(bright.mean()/base.mean())}
    result["clipping"]=[float(np.mean(a>=.999)),float(np.mean(b>=.999))]
    print(mode,json.dumps(result),flush=True)
    return result

with tempfile.TemporaryDirectory() as t:
    root=Path(t)
    # Real production batch entrypoint, frozen plans, real PNG output.
    for lens in ("rear","front"):
        actual=[]
        for scale in (1.,2.):
            folder=root/(lens+"-"+str(scale));folder.mkdir()
            plan=dict(width=96,height=72,frames=1,device="CPU",samples=64,resume=0,renderProfile="v2",retainPackets=True,
                      cyclesQuality="photo",forcePNG=True,subjectLightScale=scale)
            (folder/"plan.json").write_text(json.dumps(plan));(folder/"0.bin").write_bytes(packet(lens=lens))
            cycles_batch.main(folder)
            receipt=json.loads((folder/"cycles-receipt.json").read_text())
            assert receipt["subjectLightScale"]==scale and receipt["samples"]==64
            actual.append(image(folder/"000000.png"))
        real=metrics(*actual,f"Production AgX PNG {lens} (decoded to linear RGB)")
        assert real["subject"]["ratio"]>1.2,real
        assert abs(real["background"]["ratio"]-1)<.08,real
        assert real["clipping"][1]<=real["clipping"][0]+.001,real
    front=Studio(96,72,1,"CPU",subject_light_scale=2.)
    front.apply_frame(root/"front-2.0"/"0.bin",0)
    assert len(front.capture_lights)==len(front.subject_lights)==2
    assert front.subject_lights[-1].parent==front.camera
    assert front.subject_lights[-1].location==front.capture_lights[-1].location
    assert front.subject_lights[-1].data.energy==front.capture_lights[-1].data.energy
    # Scene-linear, same frozen packet and actual Studio geometry importer.
    # Compare no diffuse-bounce lighting versus full production bounces;
    # preserve the real material nodes and lighting, only vary test bounce count.
    for diffuse in (0,4):
        compared=[]
        for scale in (1.,2.):
            s=Studio(96,72,64,"CPU",subject_light_scale=scale)
            s.scene.world.color=(0.,0.,0.)
            s.scene.cycles.diffuse_bounces=diffuse
            s.scene.render.image_settings.file_format="OPEN_EXR"
            s.scene.render.image_settings.color_depth="32"
            s.scene.view_settings.view_transform="Raw"
            s.scene.render.image_settings.color_mode="RGB"
            f=root/f"linear-{diffuse}-{scale}.exr"
            s.render(root/"rear-1.0"/"0.bin",f,0)
            if scale==2:
                assert len(s.subject_lights)==len(s.capture_lights)==1
                assert {o.name for o in s.subject_receivers.objects}=={s.objects[1].name}
                assert s.subject_lights[0].data.energy==s.capture_lights[0].data.energy
                assert s.subject_lights[0].light_linking.receiver_collection==s.subject_receivers
                second=root/"delta.bin";second.write_bytes(packet(1))
                s.apply_frame(second,1)
                assert len(s.subject_lights)==1 and len(s.subject_receivers.objects)==1
            compared.append(image(f))
        r=metrics(*compared,f"Scene-linear diffuse bounces={diffuse}")
        assert r["subject"]["ratio"]>1.4,r
        assert abs(r["background"]["ratio"]-1)<.12,r
print("Subject-light packet, render profile and measured illumination passed",flush=True)
