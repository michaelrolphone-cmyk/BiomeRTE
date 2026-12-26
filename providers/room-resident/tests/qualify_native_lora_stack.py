"""Optional MFLUX-runtime qualification: tiny neutral tensors, no model/data load."""
import tempfile,unittest
from pathlib import Path
import mlx.core as mx
import mlx.nn as nn
from mflux.models.common.lora.mapping.lora_loader import LoRALoader
from mflux.models.common.lora.mapping.lora_mapping import LoRATarget

class Neutral(nn.Module):
    def __init__(self):
        super().__init__();self.proj=nn.Linear(4,3,bias=False);self.proj.weight=mx.ones((3,4))
    def __call__(self,x):return self.proj(x)

class NativeStack(unittest.TestCase):
    def test_actual_native_loader_weighted_sum_and_incompatible_file(self):
        mx.set_default_device(mx.cpu)
        mapping=[LoRATarget("proj",["proj.lora_B.weight"],["proj.lora_A.weight"])]
        with tempfile.TemporaryDirectory() as t:
            a=Path(t)/"a.safetensors";b=Path(t)/"b.safetensors"
            A1=mx.array([[1.,0,2,0]]);B1=mx.array([[1.],[2.],[3.]])
            A2=mx.array([[0.,1,0,1],[1.,1,0,0]]);B2=mx.array([[1.,0],[2.,1],[3.,2]])
            for path,aa,bb in ((a,A1,B1),(b,A2,B2)):
                mx.save_safetensors(str(path),{"proj.lora_A.weight":aa,"proj.lora_B.weight":bb})
            x=mx.array([[2.,3.,4.,5.]])
            expected=Neutral()(x)+.5*(x@A1.T@B1.T)+1.25*(x@A2.T@B2.T)
            for paths,scales in (([a,b],[.5,1.25]),([b,a],[1.25,.5])):
                model=Neutral()
                p,s=LoRALoader.load_and_apply_lora(mapping,model,[str(v) for v in paths],scales,bake_lora=False)
                self.assertEqual(s,scales);self.assertEqual([Path(y) for y in p],paths)
                self.assertTrue(mx.allclose(model(x),expected).item())
            invalid=Path(t)/"invalid.safetensors";mx.save_safetensors(str(invalid),{"unknown.weight":mx.ones((2,2))})
            with self.assertRaisesRegex(ValueError,"No LoRA layers"):
                LoRALoader.load_and_apply_lora(mapping,Neutral(),[str(a),str(invalid)],[.5,1.],bake_lora=False)
if __name__=="__main__":unittest.main()
