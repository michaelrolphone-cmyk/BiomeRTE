"""Neutral authored hair optics through production Cycles batch and actual curves."""
import bpy,numpy as np,tempfile,sys,json,struct
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cycles_scene import Studio,HAIR_OPTICS_PROFILE
import cycles_batch
IDENTITY=np.eye(4).ravel().tolist()
PIGMENTS=[(.335,.232,.110),(.09,.043,.020),(.55,.48,.35)]
GAIN=.2126*1.84+.7152*1.81+.0722*1.75

def packet(lens,groom):
    raw=bytearray();parts=[]
    def put(a,dtype=np.float32):
        blob=np.asarray(a,dtype).tobytes();offset=len(raw);raw.extend(blob);return [offset,len(blob)]
    def surface(label,character,color,x0,x1,z,curves=False):
        # Indexed two-column hair guide with 7 rows. Neutral geometry only.
        ys=np.linspace(-.8,.8,7);xyz=[(x,y,z) for y in ys for x in (x0,x1)]
        indices=[v for r in range(6) for v in (2*r,2*r+1,2*r+3,2*r,2*r+3,2*r+2)]
        m=dict(id=len(parts),name=label,matrix=IDENTITY,position=put(xyz),index=put(indices,np.uint32),
            material=dict(name=label,system="HairLoose" if character else "",character=character,map=None,mirror=False,unlit=False,
                          color=[1.,1.,1.],opacity=1.,metalness=0.,roughness=.71,emissive=[0.,0.,0.]),
            color=put([color]*len(xyz)))
        if character:m["hairOptics"]=dict(profile=HAIR_OPTICS_PROFILE,gain=put([GAIN]*len(xyz)),mask=put([1.]*len(xyz)))
        if curves:
            # Fine strands actually traced; keep raw pigments and optical
            # response independent. Guide geometry is synthetic and clothed.
            count=100
            m["strands"]=dict(points=9,guide=put([[0,2,7,(i+.5)/count] for i in range(count)]),
              variation=put([[.35,i*.13,.3,.05] for i in range(count)]),
              pigment=put([[*color,0.]]*count))
            m["toHead"]=IDENTITY
        parts.append(m)
    surface("Neutral background",False,(.20,.20,.20),-4,4,-3.6)
    for i,(color,x0,x1) in enumerate(zip(PIGMENTS,(-1.7,-.52,.6),(-.6,.52,1.7))):
        surface(("Blonde pigment","Brown pigment","Ash pigment")[i],True,color,x0,x1,-3.,curves=groom and i==0)
    hdr=dict(index=0,camera=dict(lens=lens,matrix=IDENTITY,fov=50,near=.05,far=40,focus=3.),textures=[],
             lights=[dict(name="Warm key",type="PointLight",intensity=6.,position=[0,1.,-.5],color=[1.,.888,.738]),
                     dict(name="Ring LED",type="SpotLight",intensity=2.88,position=[-1.,.1,-1.],target=[0,0,-3.],angle=.7,penumbra=.5,color=[1.,.485,.207])],
             meshes=parts)
    meta=json.dumps(hdr).encode();return struct.pack("<I",len(meta))+meta+raw
def read(path):
    im=bpy.data.images.load(str(path),check_existing=False)
    try:
        a=np.empty(len(im.pixels),np.float32);im.pixels.foreach_get(a)
        return a.reshape(im.size[1],im.size[0],4)[::-1,:,:3].copy()
    finally:bpy.data.images.remove(im)
def measure(a,b):
    result={}
    for name,(x0,x1,y0,y1) in {"blonde":(17,39,28,50),"brown":(47,73,28,50),"ash":(82,103,28,50),"background":(20,100,5,12)}.items():
        x=a[y0:y1,x0:x1].mean((0,1));y=b[y0:y1,x0:x1].mean((0,1))
        Y=lambda v:float(v@np.array([.2126,.7152,.0722]))
        result[name]=dict(before=Y(x),after=Y(y),ratio=Y(y)/Y(x),rgbBefore=x.tolist(),rgbAfter=y.tolist(),
                          chromaShift=float(np.max(np.abs(x/x.sum()-y/y.sum()))))
    result["clipping"]=[float(np.mean(a>=.999)),float(np.mean(b>=.999))]
    return result

with tempfile.TemporaryDirectory() as t:
    root=Path(t)
    for lens in ("rear","front"):
        for groom in (False,True):
            images=[]
            for profile in (None,HAIR_OPTICS_PROFILE):
                folder=root/(lens+"-"+str(groom)+"-"+str(profile));folder.mkdir()
                plan=dict(width=120,height=80,frames=1,device="CPU",samples=64,resume=0,renderProfile="v2",
                    subjectLightScale=2.,retainPackets=True,forcePNG=True,cyclesQuality="photo")
                if profile:plan["hairOpticsProfile"]=profile
                (folder/"plan.json").write_text(json.dumps(plan));(folder/"0.bin").write_bytes(packet(lens,groom))
                cycles_batch.main(folder)
                rec=json.loads((folder/"cycles-receipt.json").read_text());assert rec["subjectLightScale"]==2.
                assert rec["hairOpticsReceivers"]==(3 if profile else 0)
                images.append(read(folder/"000000.png"))
            r=measure(*images);print("HAIR",lens,"groom",groom,json.dumps(r),flush=True)
            assert r["blonde"]["ratio"]>1.18,r
            assert r["brown"]["after"]<r["blonde"]["after"]*.5,r
            assert r["blonde"]["chromaShift"]<.07,r
            assert abs(r["background"]["ratio"]-1)<.08,r
            assert r["clipping"][1]<=r["clipping"][0]+.002,r
    # Exact ray-import pigment evidence, including raw curve pigment and
    # response attribute. No gamma transfer or baked emission.
    s=Studio(120,80,8,"CPU",hair_optics_profile=HAIR_OPTICS_PROFILE,subject_light_scale=2.)
    path=root/"inspect.bin";path.write_bytes(packet("rear",True));s.apply_frame(path,0)
    mesh=s.objects[1].data
    np.testing.assert_allclose(mesh.color_attributes["filmColor"].data[0].color[:3],PIGMENTS[0],atol=1e-6)
    assert abs(mesh.attributes["filmHairGain"].data[0].value-GAIN)<1e-5
    material=mesh.materials[0];assert material.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value==0
    curve=s.grooms[1].obj.data
    np.testing.assert_allclose(curve.attributes["pigment"].data[0].color[:3],PIGMENTS[0],atol=1e-6)
    np.testing.assert_allclose(curve.attributes["pigmentResponse"].data[0].color[:3],np.array(PIGMENTS[0])*GAIN,atol=1e-6)
    assert s.grooms[1].obj.data.materials[0].node_tree.nodes["Principled Hair BSDF"].inputs["Color"].is_linked
    # Scene-linear rear case verifies the authored relative gain, rather than
    # claiming an AgX display tone curve doubles pixel RGB.
    linear=[]
    for profile in (None,HAIR_OPTICS_PROFILE):
        s=Studio(120,80,64,"CPU",hair_optics_profile=profile,subject_light_scale=2.)
        s.scene.render.image_settings.file_format="OPEN_EXR";s.scene.render.image_settings.color_depth="32";s.scene.view_settings.view_transform="Raw"
        dest=root/("linear-"+str(profile)+".exr");s.render(path,dest,0);linear.append(read(dest))
    r=measure(*linear);print("LINEAR",GAIN,json.dumps(r),flush=True)
    assert 1.3<r["blonde"]["ratio"]<GAIN*1.15,r
print("Authored pigment, neutral ray response, groom strands and lens parity passed",flush=True)
