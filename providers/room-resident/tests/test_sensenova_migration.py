import hashlib,json,pathlib,subprocess,tempfile,unittest,sys
from unittest.mock import patch,Mock
import threading
import remote_sensenova as remote
import sensenova_cache as cache
import sensenova_migrate as migrate
import vast_compute as vast

def sha(b):return hashlib.sha256(b).hexdigest()
def row(b):return dict(size=len(b),sha256=sha(b))
IDENTITY={"cc":"61","nvcc":"cuda12.8","cxx":"gcc13","arch":"x86_64","glibc":"glibc 2.39","nativeTarget":"gcc exact target features","packages":{"libc6":"2.39"}}

def local_send(_ssh,command,data=None,timeout=180,phase=None):
 p=subprocess.run(["bash","-c",command],input=data,capture_output=True,timeout=timeout)
 if p.returncode:raise RuntimeError(p.stderr.decode())
 return p.stdout

class Migration(unittest.TestCase):
 def test_verified_stage_cache_activation_exact_abi(self):
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td);key=cache.identity_key(IDENTITY);folder=root/"public-cache"/"builds"/key;folder.mkdir(parents=True);artifacts={}
   for stage,(name,relative) in cache.BUILD_FILES.items():
    b=("public "+name).encode();(folder/name).write_bytes(b);artifacts[name]=row(b)
    m=json.dumps(dict(schema=1,stage=stage,inputSHA256="a"*64,outputs={relative:sha(b)})).encode()
    (folder/(stage+".ok.json")).write_bytes(m);artifacts[stage+".ok.json"]=row(m)
   manifest=dict(schema=1,runtimeRevision=cache.RUNTIME_REV,key=key,identity=IDENTITY,artifacts=artifacts)
   (folder/"manifest.json").write_text(json.dumps(manifest))
   self.assertFalse(cache.activate(root,{**IDENTITY,"cc":"86"}))
   self.assertFalse(cache.activate(root,{**IDENTITY,"glibc":"glibc 2.40"}))
   self.assertFalse(cache.activate(root,{**IDENTITY,"nativeTarget":"different CPU ISA"}))
   self.assertTrue(cache.activate(root,IDENTITY))
   for stage,(name,relative) in cache.BUILD_FILES.items():
    self.assertEqual((root/relative).read_bytes(),(folder/name).read_bytes())
    self.assertTrue((root/relative).stat().st_mode&0o100)
    self.assertTrue((root/"stages"/(stage+".ok.json")).is_file())
   self.assertFalse((root/"qualification.json").exists())
   (folder/"sensenova-decision-infer").write_bytes(b"bad")
   with self.assertRaises(ValueError):cache.verify_build(folder,manifest,IDENTITY)

 @unittest.skipUnless(sys.platform.startswith('linux'),'actual target command is GNU/Linux; qualified in cached Linux Docker')
 def test_resume_download_and_upload_real_shell(self):
  with tempfile.TemporaryDirectory() as td,patch.object(migrate,"CHUNK",8):
   p=pathlib.Path(td);source=p/"source";target=p/"target";source.mkdir();target.mkdir()
   payload=b"public frozen artifact exactly after a lost acknowledgement"
   (source/"file").write_bytes(payload)
   staged=p/"cache";part=p/"cache.part";part.write_bytes(payload[:8])
   calls=[]
   def download(*a,**kw):
    calls.append(a[1]);return local_send(*a,**kw)
   migrate.downloaded(None,str(source),"file",staged,row(payload),download,lambda:None,lambda _:None,lambda *a:None)
   self.assertEqual(staged.read_bytes(),payload)
   self.assertIn("skip=8",calls[0])
   (target/"file.part").write_bytes(payload[:11]) # interrupted partial chunk
   injected=False
   def lost(ssh,cmd,data=None,**kw):
    nonlocal injected
    result=local_send(ssh,cmd,data,**kw)
    if data is not None and not injected:
     injected=True;raise vast.TransientCloudUnavailable("lost ACK after append")
    return result
   migrate.upload(None,str(target),"file",staged,sha(payload),lost,lambda:None,lambda _:None,lambda *a:None)
   self.assertTrue(injected);self.assertEqual((target/"file").read_bytes(),payload)
   self.assertFalse((target/"file.part").exists())
   # Repeat confirmed final upload must not send any more payload.
   def no_data(ssh,cmd,data=None,**kw):
    self.assertIsNone(data);return local_send(ssh,cmd,data,**kw)
   migrate.upload(None,str(target),"file",staged,sha(payload),no_data,lambda:None,lambda _:None,lambda *a:None)

 def test_old_source_preserved_until_full_verification(self):
  with tempfile.TemporaryDirectory() as td:
   d=pathlib.Path(td);key="1"*32;target="2"*32;p=d/"sensenova-decision"/"runs"/key;p.mkdir(parents=True)
   (p/"vast-lease.json").write_text(json.dumps(dict(id=22,state="active")))
   proof=dict(fixturePass=True,gpuAttributionConfirmed=True,sameWorkerAllCalls=True,fullArticulationCapacity=[])
   with self.assertRaises(ValueError):migrate.retire_source(d,key,22,target,proof)
   self.assertFalse((p/"stop").exists())
   fixture=json.loads((pathlib.Path(migrate.__file__).parent/"tests/fixtures/sensenova_public_room_capacity.json").read_text())["fullArticulation"]
   proof["fullArticulationCapacity"]=[{**{k:v for k,v in f.items() if k in ("kind","objectCount","physicalActionCount","imageDimensions","jointCount","jointAxisCount","faceChannelCount","tactileProbeCount","serializedStateBytes","choiceCount")},"fixtureSha256":sha(json.dumps(f["payload"],ensure_ascii=False).encode()),"nativeInputTokens":4096,"splitInputTokens":4096,"sampledDevicePeakMiB":11000} for f in [fixture,*fixture.get("additionalStages",[])]]
   with patch.object(vast,"Settings",return_value=object()),patch.object(vast,"shared_stop_fact",return_value=None):
    with self.assertRaises(ValueError):migrate.retire_source(d,key,99,target,proof)
    self.assertFalse((p/"stop").exists())
    got=migrate.retire_source(d,key,22,target,proof)
    self.assertEqual(got["destination"],target)
    self.assertEqual(json.loads((p/"stop").read_text())["sourceInstance"],22)
    self.assertTrue(migrate.retire_source(d,key,22,target,proof)["alreadyRetiring"])
 def test_published_weights_cannot_be_substituted(self):
  with tempfile.TemporaryDirectory() as td:
   p=pathlib.Path(td);file=p/"cache";file.write_bytes(b"wrong")
   with self.assertRaises(ValueError):migrate.downloaded(None,"/public","known",file,row(b"expected"),None,lambda:None,lambda _:None,lambda *a:None)
 def test_real_start_entry_does_not_rent_before_cache_and_fences_duplicate(self):
  with tempfile.TemporaryDirectory() as td:
   data=pathlib.Path(td);source="1"*32;dest="2"*32
   fake=Mock();fake.stop=threading.Event();fake.read.return_value=None
   source_state=dict(contextTokens=None)
   with patch.object(migrate,"session",return_value=(data,source_state,dict(id=77))),patch.object(migrate,"collect",side_effect=vast.CloudUnavailable("source transfer interrupted")) as collect,patch.object(remote.repair,"source_bundle",return_value=({"files":{}},b"")),patch.object(remote.vast,"Lease",return_value=fake),patch.object(remote.vast,"shared_stop_fact",return_value=None):
    result=remote.start(data,None,None,qualify_persistent=True,migrate_from=source,migration_id=dest,min_gpu_ram=12000,gpu_names=["Titan Xp"],max_rate=.045)
    self.assertEqual(result,dest);collect.assert_called_once();fake.create.assert_not_called()
    p=remote.sessions(data)/dest;state=json.loads((p/"session.json").read_text())
    self.assertEqual(state["status"],"migration-blocked");self.assertEqual(state["profile"]["quotePolicy"]["minGpuRam"],12000)
    self.assertEqual(state["profile"]["quotePolicy"]["selection"],"lowest-rate");self.assertEqual(state["profile"]["quotePolicy"]["gpuNames"],["Titan Xp"]);self.assertEqual(state["profile"]["quotePolicy"]["maxRate"],.045)
    # Same no-lease request can resume with explicitly revised public transfer mode.
    result=remote.start(data,None,None,qualify_persistent=True,migrate_from=source,migration_id=dest,min_gpu_ram=12000,gpu_names=["Titan Xp"],max_rate=.045,migration_direct_weights=True)
    self.assertEqual(result,dest);self.assertFalse(collect.call_args.kwargs["include_weights"]);fake.create.assert_not_called()
    state=json.loads((p/"session.json").read_text());self.assertEqual(state["migrationWeightsMode"],"direct-pinned-download");self.assertIn("migrationPriorStage",state)
    (p/"vast-lease.json").write_text("{}")
    with self.assertRaisesRegex(ValueError,"no second contract"):
     remote.start(data,None,None,qualify_persistent=True,migrate_from=source,migration_id=dest,min_gpu_ram=12000,gpu_names=["Titan Xp"],max_rate=.045)
    fake.create.assert_not_called()
if __name__=="__main__":unittest.main()
