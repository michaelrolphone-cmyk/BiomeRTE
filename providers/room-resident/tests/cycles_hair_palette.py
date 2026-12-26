"""Native pre-inference pigment calibration through the production ray entry point."""
import bpy,numpy as np,tempfile,sys,json,struct,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cycles_scene import Studio,HAIR_OPTICS_PROFILE,HAIR_PALETTE_PROFILE,HAIR_PALETTE_CALIBRATION
import cycles_batch
# Reuse the neutral production geometry generator without running the original A/B.
fixture=(Path(__file__).with_name("cycles_hair_optics.py")).read_text().split("with tempfile.TemporaryDirectory() as t:")[0]
exec(compile(fixture,"neutral optical fixture","exec"))
PIGMENTS[0]=(.341,.235,.114)
EXPS=tuple(json.loads((Path(__file__).resolve().parents[1]/"web"/"hair_pigment.json").read_text())["density"])
def make(lens,groom):
    blob=packet(lens,groom);n=struct.unpack_from("<I",blob)[0];doc=json.loads(blob[4:4+n]);data=blob[4+n:]
    m=doc["meshes"][1];start,size=m["color"]
    digest=hashlib.sha256(data[start:start+size]).hexdigest()
    # The test deliberately enrolls only one neutral authored pigment.
    HAIR_PALETTE_CALIBRATION[digest]=("HairLoose",EXPS,((0,2),))
    return blob
def rgb(a):return (np.asarray(a)*255).round(1).tolist()
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    for lens in ("rear","front"):
        for groom in (False,True):
            imgs=[]
            for profile in (HAIR_OPTICS_PROFILE,HAIR_PALETTE_PROFILE):
                folder=root/(lens+"-"+str(groom)+"-"+profile);folder.mkdir()
                plan=dict(width=120,height=80,frames=1,device="CPU",samples=32,resume=0,renderProfile="v2",subjectLightScale=2.,retainPackets=True,forcePNG=True,cyclesQuality="photo",hairOpticsProfile=profile)
                (folder/"plan.json").write_text(json.dumps(plan));(folder/"0.bin").write_bytes(make(lens,groom))
                cycles_batch.main(folder)
                rec=json.loads((folder/"cycles-receipt.json").read_text())
                assert rec["subjectLightScale"]==2. and rec["hairOpticsReceivers"]==3
                assert rec["hairPigmentReceivers"]==(1 if profile==HAIR_PALETTE_PROFILE else 0)
                imgs.append(read(folder/"000000.png"))
            r=measure(*imgs);print("PIGMENT",lens,groom,json.dumps(r),flush=True)
            assert r["blonde"]["ratio"]>1.15,r
            assert abs(r["background"]["ratio"]-1)<.05,r
            assert abs(r["brown"]["ratio"]-1)<.05,r
            assert abs(r["ash"]["ratio"]-1)<.05,r
            assert r["clipping"][1]<=r["clipping"][0]+.005,r
    path=root/"actual.bin";path.write_bytes(make("rear",True))
    s=Studio(120,80,8,"CPU",hair_optics_profile=HAIR_PALETTE_PROFILE,subject_light_scale=2.)
    s.apply_frame(path,0);mesh=s.objects[1].data
    np.testing.assert_allclose(mesh.color_attributes["filmColor"].data[4].color[:3],PIGMENTS[0],atol=1e-6)
    np.testing.assert_allclose(mesh.color_attributes["filmHairPigment"].data[4].color[:3],np.power(PIGMENTS[0],EXPS),atol=1e-6)
    np.testing.assert_allclose(mesh.color_attributes["filmHairPigment"].data[0].color[:3],PIGMENTS[0],atol=1e-6)
    assert "filmHairPigment" not in s.objects[2].data.color_attributes
    assert mesh.materials[0].node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value==0
    curve=s.grooms[1].obj.data;np.testing.assert_allclose(curve.attributes["pigment"].data[0].color[:3],PIGMENTS[0],atol=1e-6)
    dye=np.power(PIGMENTS[0],EXPS);np.testing.assert_allclose(curve.attributes["pigmentResponse"].data[0].color[:3],dye*min(GAIN,1./max(dye)),atol=1e-6)
print("Hair source material correction, accessory preservation, other pigments and native curves passed",flush=True)
