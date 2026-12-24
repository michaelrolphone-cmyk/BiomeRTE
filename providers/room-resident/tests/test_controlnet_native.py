"""Native prepared-hint encoding and independent multi-control residual injection."""
from pathlib import Path
import subprocess,unittest
from mflux_jobs import executable

class NativeControlNet(unittest.TestCase):
    def test_prepared_depth_and_pose_use_native_latents_without_preprocessors(self):
        try:python=Path(executable("mflux-train")).resolve().parent/"python"
        except ValueError:self.skipTest("MFLUX is not installed")
        fixture=r"""
import sys,tempfile
from pathlib import Path
from PIL import Image
import mlx.core as mx
sys.path.insert(0,sys.argv[1])
from mflux_control_transform import encode_prepared_hints,merge_residuals
class VAE:
 def __init__(self):self.seen=[]
 def encode(self,a):
  self.seen.append(a);return mx.zeros((1,16,1,8,8))
class Model:
 def __init__(self):self.calls=[]
 def controlnet(self,**kw):
  self.calls.append(kw["conditioning_scale"]);return {2:mx.array(kw["conditioning_scale"]),3:mx.array(2*kw["conditioning_scale"])}
with tempfile.TemporaryDirectory() as tmp:
 p=Path(tmp);depth=p/"depth.png";pose=p/"pose.png";Image.new("RGB",(64,64),"gray").save(depth);Image.new("RGB",(64,64),"red").save(pose)
 vae=VAE();hints=encode_prepared_hints(vae,[(depth,.7),(pose,.8)],64,64,33)
 assert len(hints)==2 and len(vae.seen)==2 and all(x[0].shape[0]==33 for x in hints)
 assert not bool(mx.allclose(vae.seen[0],vae.seen[1]).item())
 model=Model();result=merge_residuals(model,None,None,None,None,hints)
 assert model.calls==[.7,.8] and abs(float(result[2])-1.5)<1e-5 and abs(float(result[3])-3.)<1e-5
 print("Prepared hints encoded independently and residuals summed.")
"""
        proc=subprocess.run([str(python),"-B","-c",fixture,str(Path(__file__).resolve().parents[1])],capture_output=True,text=True,timeout=90)
        self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
        self.assertIn("residuals summed",proc.stdout)
