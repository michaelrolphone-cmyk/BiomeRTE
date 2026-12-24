import json,tempfile,unittest,zipfile,subprocess
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from mflux_jobs import Jobs,export_adapter,latest_checkpoint,executable
class TrainingJobs(unittest.TestCase):
    def fixture(self,root):
        did="a"*32;source=root/"mflux-training"/"datasets"/did;source.mkdir(parents=True)
        name="b"*32+"_0.jpg";Image.new("RGB",(128,128),"red").save(source/name)
        text="fixture, red square";(source/name).with_suffix(".txt").write_text(text)
        (source/"manifest.json").write_text(json.dumps(dict(id=did,count=1,trigger="fixture",frames=[dict(image=name,caption=text)])))
        return did
    def test_prepare_training_and_cancel_without_model(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);did=self.fixture(root);jobs=Jobs(root);rid="c"*32
            with patch.object(jobs,"ensure_worker"):
                job=jobs.queue_training(dict(requestId=rid,dataset=did,epochs=2,rank=8,resolution=512,learningRate=.0001))
                self.assertEqual(job["totalSteps"],2);self.assertEqual(jobs.queue_training(dict(requestId=rid,dataset=did,epochs=2,rank=8,resolution=512,learningRate=.0001))["id"],rid)
                p=jobs.folder(rid);cfg=json.loads((p/"train.json").read_text())
                self.assertEqual(cfg["model"],"z-image-turbo");self.assertTrue(cfg["gradient_checkpointing"]);self.assertEqual(cfg["training_loop"]["num_epochs"],2)
                self.assertEqual(len(list((p/"dataset").glob("*.jpg"))),1)
                # Use the actual installed MFLUX configuration parser, without loading weights or training.
                proc=subprocess.run([executable("mflux-train"),"--config",str(p/"train.json"),"--dry-run"],capture_output=True,text=True,timeout=90)
                self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
                self.assertIn("Training config validated",proc.stdout)
                self.assertEqual(jobs.stop_job(rid)["status"],"stopped")
    def test_final_checkpoint_adapter_extracted(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder);out=p/"output"/"checkpoints";out.mkdir(parents=True)
            header=json.dumps({"diffusion_model.layers.0.attention.to_q.lora_A":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}).encode()
            raw=len(header).to_bytes(8,"little")+header+b"0000"
            name="0000002_lora_adapter.safetensors"
            with zipfile.ZipFile(out/"0000002_checkpoint.zip","w") as z:
                z.writestr("checkpoint.json",json.dumps({"files":{"lora_adapter":name}}));z.writestr(name,raw)
            self.assertEqual(latest_checkpoint(p)[0],2)
            with self.assertRaises(ValueError):export_adapter(p,3)
            self.assertEqual(export_adapter(p,2),2);self.assertEqual((p/"adapter.safetensors").read_bytes(),raw)
