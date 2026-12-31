"""Verify the native Z-Image adapter loader and a fresh optimizer on a tiny model."""
import subprocess
import unittest
from pathlib import Path
from mflux_jobs import executable

class NativeParentWeights(unittest.TestCase):
    def test_exact_weights_are_trainable_and_source_is_immutable(self):
        try:python=Path(executable("mflux-train")).resolve().parent/"python"
        except ValueError:self.skipTest("MFLUX is not installed")
        code=r"""
import mlx.core as mx
import mlx.nn as nn
from mlx.optimizers import AdamW
from types import SimpleNamespace
from pathlib import Path
import tempfile,hashlib
from mflux.models.z_image.training_adapter.z_image_training_adapter import ZImageTrainingAdapter
from mflux.models.common.training.trainer import TrainingTrainer
from mlx.utils import tree_flatten
class Tiny(nn.Module):
 def __init__(self):
  super().__init__();self.cap_embedder=[nn.Identity(),nn.Linear(3,4,bias=False)]
 def __call__(self,x):return self.cap_embedder[1](x)
with tempfile.TemporaryDirectory() as tmp:
 p=Path(tmp)/"parent.safetensors"
 A=mx.array([[1.,2.,3.],[4.,5.,6.]])
 B=mx.array([[.1,.2],[.3,.4],[.5,.6],[.7,.8]])
 mx.save_safetensors(str(p),{"diffusion_model.cap_embedder.1.lora_A.weight":A,"diffusion_model.cap_embedder.1.lora_B.weight":B},metadata={"model":"z-image-turbo"})
 before=hashlib.sha256(p.read_bytes()).hexdigest()
 t=Tiny();adapter=ZImageTrainingAdapter.__new__(ZImageTrainingAdapter);adapter._z=SimpleNamespace(transformer=t)
 adapter.load_lora_adapter(path=p)
 t.freeze();TrainingTrainer._unfreeze_lora_layers(t)
 weights=dict(tree_flatten(t.trainable_parameters()))
 assert len(weights)==2
 a=next(v for k,v in weights.items() if k.endswith("lora_A"));b=next(v for k,v in weights.items() if k.endswith("lora_B"))
 assert bool(mx.allclose(a,A.T).item()) and bool(mx.allclose(b,B.T).item())
 start=mx.array(b)
 opt=AdamW(learning_rate=.01);fn=nn.value_and_grad(t,lambda x:mx.mean(t(x)**2));loss,grad=fn(mx.ones((1,3)));opt.update(t,grad);mx.eval(t.parameters(),opt.state)
 after=next(v for k,v in tree_flatten(t.trainable_parameters()) if k.endswith("lora_B"))
 assert not bool(mx.allclose(start,after).item())
 assert hashlib.sha256(p.read_bytes()).hexdigest()==before
 print("Native parent weights exact; child updated; parent unchanged.")
"""
        proc=subprocess.run([str(python),"-B","-c",code],capture_output=True,text=True,timeout=90)
        self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
        self.assertIn("parent unchanged",proc.stdout)
