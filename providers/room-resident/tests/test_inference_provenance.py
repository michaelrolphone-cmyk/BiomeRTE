"""Immutable per-result provenance on the real publish/detail paths; no inference."""
import hashlib,json,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image

import camera_roll as roll
import inference_provenance as prov
from photo_transform import PhotoJobs,publish
from mflux_jobs import atomic_json
from test_photo_transform import capture

SOURCE="a"*32
RESULT="b"*32
RUN="c"*32
IMPORTED="d"*32
REV="e"*40
HASH="f"*64
PROMPT="old exact prompt"

class ResultProvenanceTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);self.data=Path(td.name)
        self.db=sqlite3.connect(self.data/"room.sqlite");self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)")
        roll.init(self.db);capture(self.db,self.data,SOURCE);self.db.commit()
        self.folder=prov._job_folder(self.data,RESULT);self.folder.mkdir(parents=True)
        self.train=self.data/"mflux-jobs"/"jobs"/RUN;self.train.mkdir(parents=True)
        atomic_json(self.train/"manifest.json",dict(id=RUN,kind="train",modelName="Original trainer name",modelVersion=2,modelId="family-id",trigger="old_trigger"))
        self.recipe=dict(kind="photo",variant="photorealistic",sourceCaptureId=SOURCE,sourceVariant="raw",model="Z-Image Turbo (4-bit)",
                         width=576,height=1024,seed=42,steps=9,strength=.45,generationPrompt=PROMPT,actualPhotoBackend="local",controlsUsed=[],
                         adapterStack=[dict(kind="trained",runId=RUN,model="chosen-version",checkpointStep=108,scale=.5,file="original.safetensors"),
                                       dict(kind="imported",id=IMPORTED,scale=0.0,trigger="import_token")])
        self.job=dict(id=RESULT,status="complete",resultId=RESULT,sourceCaptureId=SOURCE,sourceVariant="raw",
                      prompt=PROMPT,width=576,height=1024,seed=42,steps=9,strength=.45,
                      importedLoras=[dict(id=IMPORTED,filename="Original imported adapter.safetensors",repo="org/original",revision=REV,sha256=HASH,scale=0.)])
        self.item=dict(id=RESULT,variant="photorealistic",status="ready")
    def save(self):
        atomic_json(self.folder/"manifest.json",self.job)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO renders(id,created,recipe,status,completed,phone) VALUES(?,?,?,?,?,?)",
                            (RESULT,123,json.dumps(self.recipe),"ready",1,0))
    def test_historic_job_exact_stack_log_and_unknown_revision(self):
        self.save()
        (self.folder/"run.log").write_text("Fetching 40 files: 100%|aaa| 40/40 [00:00]\nLoading 2 LoRA file(s)\nApplying LoRA: original.safetensors (scale=0.5)\nApplying LoRA: "+IMPORTED+".safetensors (scale=0.0)\nAll LoRA weights applied successfully\n100%|aaa| 5/5 [00:02]\n")
        # Contradictory globals and unrelated jobs may not supply history.
        atomic_json(self.data/"lora-settings.json",dict(defaultModel="future",adapterStack=[dict(kind="primary",scale=9)]))
        p=prov.result_details(self.db,self.data,self.item);self.assertEqual(p["status"],"recovered")
        s=p["stages"][0];self.assertEqual((s["configuredSteps"],s["actualSteps"],s["baseRevision"]),(9,5,None))
        self.assertEqual(s["prompt"],PROMPT);self.assertEqual(s["controls"],[])
        self.assertEqual([(r["order"],r["weight"]) for r in s["adapters"]],[(1,.5),(2,0.)])
        a,b=s["adapters"];self.assertEqual((a["name"],a["trainingModelVersion"],a["checkpointStep"],a["trigger"]),("Original trainer name",2,108,"old_trigger"))
        self.assertEqual((b["name"],b["repository"],b["revision"],b["sha256"]),("Original imported adapter.safetensors","org/original",REV,HASH))
        self.assertIn("log",s["adapterOrderEvidence"]);self.assertNotIn("future",json.dumps(p))
    def test_missing_or_mismatched_history_is_unknown(self):
        self.recipe.pop("adapterStack");self.recipe.pop("steps");self.recipe.pop("actualPhotoBackend")
        self.job["sourceCaptureId"]="9"*32;self.job["prompt"]="wrong source secret";self.save()
        p=prov.result_details(self.db,self.data,self.item);s=p["stages"][0]
        self.assertEqual(p["status"],"partial");self.assertIsNone(s["adapters"]);self.assertIsNone(s["configuredSteps"])
        self.assertIsNone(s["actualSteps"]);self.assertIsNone(s["backend"]);self.assertNotIn("wrong source",json.dumps(p))
        self.job["sourceCaptureId"]=SOURCE;self.job["sourceVariant"]="rendered";self.save()
        self.assertEqual(prov.result_details(self.db,self.data,self.item)["status"],"partial")
    def test_conflicting_worker_counts_are_not_one_completed_step_total(self):
        self.save()
        (self.folder/"run.log").write_text("Download: 100%|hi| 7/7 [00:00]\n100%|hi| 5/5 [00:00]\n100%|hi| 9/9 [00:00]\n")
        s=prov.result_details(self.db,self.data,self.item)["stages"][0]
        self.assertEqual(s["observedCompletedDenoiseCounts"],[5,9]);self.assertIsNone(s["actualSteps"])
    def test_remote_verified_exact_actual_receipt(self):
        self.recipe["actualPhotoBackend"]="rented-cuda";self.job["remotePhotoVerified"]=True;self.save()
        layers=[dict(file="adapter-0.safetensors",scale=.5,sha256="1"*64),dict(file="adapter-1.safetensors",scale=0.,sha256=HASH)]
        manifest=self.folder/"photo-manifest.json";atomic_json(manifest,dict(id=RESULT,layers=layers))
        receipt=dict(backend="rented-cuda",resolution=[576,1024],manifestSHA256=hashlib.sha256(manifest.read_bytes()).hexdigest(),layers=layers,baseRevision=REV)
        atomic_json(self.folder/"remote-photo-receipt.json",receipt);atomic_json(self.folder/"photo-progress.json",dict(stepsCompleted=5,totalSteps=5))
        s=prov.result_details(self.db,self.data,self.item)["stages"][0]
        self.assertEqual((s["baseRevision"],s["actualSteps"]),(REV,5));self.assertEqual(s["adapters"][0]["sha256"],"1"*64)
        self.assertEqual(s["adapters"][1]["weight"],0.)
        receipt["manifestSHA256"]="0"*64;atomic_json(self.folder/"remote-photo-receipt.json",receipt)
        s=prov.result_details(self.db,self.data,self.item)["stages"][0]
        self.assertIsNone(s["baseRevision"]);self.assertIsNone(s["actualSteps"]);self.assertIsNone(s["adapters"][0]["sha256"])
    def test_native_wan_is_not_a_zimage_adapter_run(self):
        self.recipe.update(kind="video",actualVideoBackend="rented-wan",frames=8,fps=24,adapterStack=[],trainedAdapterWeight=0)
        self.recipe.update(appearanceAdapterStack=[],appearanceCheckpointTrain=RUN,appearanceCheckpointSteps=108,
             referenceReceipt=dict(jobId=RESULT,sha256=HASH,modelSnapshot="/private/models--org--z-image/snapshots/"+REV,model="Z-Image Turbo (4-bit)",
                                    adapterLayers=[dict(file="checkpoint-adapter.safetensors",scale=1.,sha256="1"*64)],steps=9,strength=.4,seed=12,resolution=[576,1024],prompt="appearance exact"))
        self.job.update(actualVideoBackend="rented-wan",referenceInferenceVerified=False,trainedAdapterWeight=1.,remoteFramesCompleted=8,importedLoras=[])
        self.job["referenceReceipt"]=self.recipe["referenceReceipt"];self.save()
        (self.folder/"remote-run.log").write_text("WAN 0:8 STEP 13\n")
        stages=prov.result_details(self.db,self.data,self.item)["stages"];self.assertEqual(len(stages),2)
        final,appearance=stages;self.assertEqual(final["adapters"],[]);self.assertIsNone(final["actualSteps"])
        self.assertEqual(final["observedWindowLastStep"],[dict(start=0,end=8,lastLoggedStep=13)])
        self.assertEqual(appearance["baseRevision"],REV);self.assertEqual(appearance["prompt"],"appearance exact")
        a=appearance["adapters"][0];self.assertEqual((a["runId"],a["checkpointStep"],a["weight"],a["sha256"]),(RUN,108,1.,"1"*64))
        self.job["referenceInferenceVerified"]=True;self.save()
        atomic_json(self.folder/"reference-inference-receipt.json",dict(referenceSha256=HASH,sourceFrames=8,model="Wan VACE",revision=REV,numInferenceSteps=30,seed=22,guidanceScale=5.))
        final=prov.result_details(self.db,self.data,self.item)["stages"][0]
        self.assertEqual((final["actualSteps"],final["guidance"],final["seed"]),(30,5.,22))
    def test_fresh_publication_freezes_actual_runtime_and_bytes(self):
        jobs=PhotoJobs(self.data)
        with patch.object(jobs,"ensure_worker"):
            j=jobs.queue_photo(self.db,SOURCE,dict(requestId="7"*32,variant="raw"))
        folder=jobs.folder(j["id"]);adapter=folder/"neutral.safetensors";adapter.write_bytes(b"neutral fixture weights")
        j=jobs.change(j["id"],adapterStack=[dict(kind="trained",runId=RUN,model="v2",checkpointStep=108,scale=.37,file=adapter.name)])
        model="/private/models--org--z-image/snapshots/"+REV
        prov.capture_local_execution(folder,j,model,[(adapter,.37)],"/missing/python",guidance=0.,scheduler="linear")
        (folder/"run.log").write_text("100%|hi| 5/5 [00:00]\n")
        Image.new("RGB",(j["width"],j["height"]),"green").save(folder/"result.png")
        publish(jobs,j);item=roll.items(self.db,j["id"]);p=prov.result_details(self.db,self.data,item)
        self.assertEqual(p["status"],"frozen")
        s=p["stages"][0];self.assertEqual(s["baseRevision"],REV);self.assertEqual(s["guidance"],0.)
        self.assertEqual(s["adapters"][0]["sha256"],hashlib.sha256(adapter.read_bytes()).hexdigest())
        adapter.write_bytes(b"changed future bytes");(folder/"inference-execution.json").unlink()
        self.assertEqual(prov.result_details(self.db,self.data,item),p)
    def test_optional_metadata_failure_does_not_block_publication(self):
        jobs=PhotoJobs(self.data)
        with patch.object(jobs,"ensure_worker"):
            j=jobs.queue_photo(self.db,SOURCE,dict(requestId="8"*32,variant="raw"))
        Image.new("RGB",(j["width"],j["height"]),"green").save(jobs.folder(j["id"])/"result.png")
        with patch.object(prov,"build",side_effect=ValueError("bad optional metadata")):publish(jobs,j)
        p=prov.result_details(self.db,self.data,roll.items(self.db,j["id"]))
        self.assertEqual(p["status"],"partial");self.assertIsNone(p["stages"][0]["adapters"])
        self.assertEqual(jobs.read(j["id"])["status"],"complete")
