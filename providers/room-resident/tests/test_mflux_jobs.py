import json,tempfile,unittest,zipfile,subprocess
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from mflux_jobs import Jobs,export_adapter,latest_checkpoint,executable,atomic_json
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

    def test_new_continue_fork_preserve_source_and_replay_selected_samples(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);d1=self.fixture(root);jobs=Jobs(root);parent="c"*32
            source=root/"mflux-training"/"datasets"/("d"*32);source.mkdir(parents=True)
            image="e"*32+"_1.jpg";Image.new("RGB",(128,128),"blue").save(source/image)
            caption="fixture, blue square";(source/image).with_suffix(".txt").write_text(caption)
            atomic_json(source/"manifest.json",dict(id="d"*32,count=1,trigger="fixture",frames=[dict(image=image,caption=caption)]))
            with patch.object(jobs,"ensure_worker"):
                original=jobs.queue_training(dict(requestId=parent,dataset=d1,epochs=2,rank=8,resolution=512,modelName="Original"))
                self.assertEqual(original["modelVersion"],1)
                path=jobs.folder(parent)
                # The native adapter format uses A and B matrices with the inherited rank.
                names=[f"layers.{i}.{l}" for i in range(30) for l in ("attention.to_q","attention.to_k","attention.to_v","attention.to_out.0","feed_forward.w1","feed_forward.w2","feed_forward.w3")]+["cap_embedder.1","all_final_layer.2-1.linear"]
                tensors={"__metadata__":{"model":"z-image-turbo"}};offset=0
                for name in names:
                    for side,shape in (("A",[8,1]),("B",[1,8])):
                        tensors[f"diffusion_model.{name}.lora_{side}.weight"]={"dtype":"F32","shape":shape,"data_offsets":[offset,offset+32]};offset+=32
                header=json.dumps(tensors).encode();raw=len(header).to_bytes(8,"little")+header+b"0"*offset
                (path/"adapter.safetensors").write_bytes(raw)
                out=path/"output"/"checkpoints";out.mkdir(parents=True)
                with zipfile.ZipFile(out/"0000002_checkpoint.zip","w") as z:
                    z.writestr("checkpoint.json",json.dumps({"files":{"lora_adapter":"adapter.safetensors"}}));z.writestr("adapter.safetensors",raw)
                jobs.change(parent,status="complete")
                continued=jobs.queue_training(dict(requestId="1"*32,dataset="d"*32,epochs=3,rank=8,trainingMode="continue",parentRun=parent,includeHistory=True))
                self.assertEqual((continued["modelId"],continued["modelName"],continued["modelVersion"],continued["images"],continued["totalSteps"]),(parent,"Original",2,2,6))
                cp=jobs.folder(continued["id"])
                self.assertEqual((cp/"parent-adapter.safetensors").read_bytes(),raw)
                self.assertEqual(set((cp/"dataset").glob("*.jpg")),{cp/"dataset"/("b"*32+"_0.jpg"),cp/"dataset"/image})
                self.assertEqual(jobs.describe(continued)["historyImageCount"],2)
                fork=jobs.queue_training(dict(requestId="2"*32,dataset="d"*32,epochs=1,rank=8,trainingMode="fork",modelName="Experiment",parentRun=parent,parentCheckpoint=2))
                self.assertEqual((fork["modelId"],fork["modelName"],fork["modelVersion"],fork["parentRun"],fork["parentCheckpoint"]),("2"*32,"Experiment",1,parent,2))
                self.assertEqual((jobs.folder(fork["id"])/"parent-adapter.safetensors").read_bytes(),raw)
                self.assertEqual((path/"adapter.safetensors").read_bytes(),raw)
                with self.assertRaisesRegex(ValueError,"rank"):
                    jobs.queue_training(dict(requestId="3"*32,dataset=d1,trainingMode="continue",parentRun=parent,rank=16))
                # Real MFLUX parser and native warm-start entry point, no model loaded.
                exe=Path(executable("mflux-train")).resolve().parent/"python"
                proc=subprocess.run([str(exe),str(Path(__file__).resolve().parents[1]/"mflux_warm_start.py"),"--config",str(cp/"train.json"),"--adapter",str(cp/"parent-adapter.safetensors"),"--dry-run"],capture_output=True,text=True,timeout=90)
                self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
                self.assertIn("Warm-start configuration and parent adapter validated",proc.stdout)
