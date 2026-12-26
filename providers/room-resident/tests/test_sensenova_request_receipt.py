import base64,io,json,re,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch

import sensenova_resident_worker as worker
import remote_sensenova as remote
import vast_compute as vast
from mflux_jobs import atomic_json


CHILD = r'''
import json,sys,time
print('{"ready":true}',flush=True)
for line in sys.stdin:
 x=json.loads(line)
 print('llama_context: n_ctx = 1536',file=sys.stderr,flush=True)
 print('llama_context: n_batch = 1536',file=sys.stderr,flush=True)
 print('llama_context: n_ubatch = 1536',file=sys.stderr,flush=True)
 print('llama_context: CUDA0 compute buffer size = 91.25 MiB',file=sys.stderr,flush=True)
 time.sleep(.25)
 if x.get("failure"):
  print('ggml_backend_cuda_buffer_type_alloc_buffer: allocating 117.25 MiB cuda error out of memory',file=sys.stderr,flush=True)
  result={"error":"could not allocate inference context (1536 tokens) PRIVATE_PAYLOAD_DO_NOT_LOG","code":"out_of_memory","status":500}
 elif x.get("bad"):
  result={"error":"PRIVATE_PAYLOAD_DO_NOT_LOG","status":400}
 else:result={"answers":{"result":{"choice":"x"}},"usage":{"input_tokens":1247,"output_tokens":0}}
 print(json.dumps(result),flush=True)
'''


class WorkerReceipts(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.dir=Path(self.tmp.name)
        self.rid='a'*32;self.did='b'*32
        worker._REQUEST_CONTEXT.request=self.rid;worker._REQUEST_CONTEXT.decision=self.did
        self.addCleanup(setattr,worker._REQUEST_CONTEXT,'request',None)
        self.addCleanup(setattr,worker._REQUEST_CONTEXT,'decision',None)
        self.sample={"devices":[{"uuid":"fixture","name":"GPU fixture","deviceUsedMiB":6211,"deviceTotalMiB":8192}],
                     "workerAllocations":[{"gpuUUID":"fixture","usedMiB":6031}]}
        self.patcher=patch.object(worker,'gpu_snapshot',return_value=self.sample);self.patcher.start();self.addCleanup(self.patcher.stop)
        self.w=worker.NativeWorker([sys.executable,'-u','-c',CHILD],diagnostic_dir=self.dir,
          session_id='c'*32,attempt='d'*32,model_identity={"quantization":"fixture"})
        self.addCleanup(self.w.close)

    def request(self,**extra):
        from PIL import Image
        b=io.BytesIO();Image.new('RGB',(18,24)).save(b,'PNG')
        return {"state":{"secret":"PRIVATE_PAYLOAD_DO_NOT_LOG"},
                "questions":{"result":{"type":"choice","criteria":{"x":"PRIVATE_PAYLOAD_DO_NOT_LOG","y":"toy"}}},
                "assets":{"image":{"data_base64":base64.b64encode(b.getvalue()).decode()}},**extra}

    def read(self):
        data=(self.dir/(self.rid+'.json')).read_text()
        self.assertNotIn('PRIVATE_PAYLOAD_DO_NOT_LOG',data);self.assertNotIn('data_base64',data)
        return json.loads(data)

    def test_success_records_actual_native_shape_allocator_sample_and_token_count(self):
        req=self.request()
        result=self.w.infer(req);row=self.read()
        self.assertEqual(row['status'],'complete');self.assertEqual(row['requestId'],self.rid)
        self.assertEqual(row['decisionTraceId'],self.did);self.assertEqual(row['sessionId'],'c'*32)
        self.assertEqual(row['attempt'],'d'*32);self.assertEqual(row['sequence'],1)
        self.assertEqual(row['shape']['serializedBytes'],len(json.dumps(req,separators=(',',':'),ensure_ascii=False).encode())+1)
        self.assertEqual(row['shape']['questions'],[{'type':'choice','choices':2}])
        self.assertEqual(row['shape']['assets'],[{'dimensions':[18,24]}])
        self.assertEqual(row['usage']['input_tokens'],1247)
        self.assertEqual(row['nativeAllocator']['n_ctx'],1536);self.assertEqual(row['nativeAllocator']['n_ubatch'],1536)
        self.assertEqual(row['nativeAllocator']['computeBufferMiB'],91.25)
        self.assertEqual(row['gpu']['devices']['fixture']['peakUsedMiB'],6211)
        self.assertEqual(row['gpu']['workerAllocations']['fixture'],6031)
        self.assertEqual(result['providerMetrics']['diagnostic']['usage']['input_tokens'],1247)
        self.assertTrue(result['providerMetrics']['diagnostic']['persisted'])

    def test_oom_failure_propagates_without_replay_and_records_numeric_evidence(self):
        req=self.request(failure=True)
        with self.assertRaises(worker.WorkerFailure):self.w.infer(req)
        row=self.read()
        self.assertEqual(row['status'],'failed');self.assertEqual(row['nativeError']['code'],'out_of_memory')
        self.assertEqual(row['nativeError']['contextAllocationTokens'],1536)
        self.assertEqual(row['inferredAllocation']['n_batch'],1536)
        self.assertEqual(row['nativeAllocator']['allocationRequestedMiB'],117.25)
        self.assertIn('out_of_memory',row['nativeDiagnostics'])
        self.assertIsNotNone(row['workerExitCode']);self.assertFalse(self.w.available())

    def test_input_rejection_keeps_stream_available_and_no_private_error(self):
        with self.assertRaises(worker.WorkerInputError):self.w.infer(self.request(bad=True))
        row=self.read();self.assertEqual(row['status'],'rejected')
        self.assertEqual(row['nativeError']['code'],'invalid_input');self.assertTrue(self.w.available())


class ControllerReceipts(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name);self.sid='e'*32
        self.path=remote.sessions(self.data)/self.sid;self.path.mkdir(parents=True)
        atomic_json(self.path/'session.json',dict(id=self.sid,status='ready',currentAttempt='f'*32,connection={}))
        atomic_json(self.path/'vast-lease.json',dict(state='active',id=24,deadline=time.time()+1000))
        self.provider=remote.RemoteDecisionProvider(self.data,self.sid)
        self.payload={"state":"PRIVATE_PAYLOAD_DO_NOT_LOG","questions":{"result":{"type":"choice","criteria":{"x":"PRIVATE_PAYLOAD_DO_NOT_LOG"}}}}

    def ids(self,cmd):
        rid=re.search(r"X-Biome-SenseNova-Request-ID: ([0-9a-f]{32})",cmd).group(1)
        did=re.search(r"X-Biome-SenseNova-Decision-ID: ([0-9a-f]{32})",cmd).group(1)
        return rid,did

    def test_success_one_inference_durable_safe_receipt(self):
        def send(ssh,cmd,data,**kw):
            rid,did=self.ids(cmd)
            self.assertNotIn('PRIVATE_PAYLOAD_DO_NOT_LOG',cmd)
            return json.dumps({"answers":{"result":{"choice":"x"}},"usage":{"input_tokens":987},
                "providerMetrics":{"requestId":rid,"decisionTraceId":did,
                "diagnostic":{"nativeAllocator":{"n_ctx":1280},"gpu":{"available":False},"shape":{"serializedBytes":33}}}}).encode()
        with patch.object(remote,'local_ssh',return_value=['fixture']),patch.object(remote,'send',side_effect=send) as fake:
            r=self.provider.predict(self.payload)
        self.assertEqual(fake.call_count,1)
        files=list((self.path/'inference-receipts').glob('*.json'));self.assertEqual(len(files),1)
        text=files[0].read_text();self.assertNotIn('PRIVATE_PAYLOAD_DO_NOT_LOG',text)
        row=json.loads(text);self.assertEqual(row['status'],'complete')
        self.assertEqual(row['requestId'],r['transportMetrics']['requestId'])
        self.assertEqual(row['nativeReceipt']['nativeAllocator']['n_ctx'],1280)
        self.assertEqual(row['usage']['input_tokens'],987)

    def test_failure_one_inference_one_readonly_remote_receipt_no_retry(self):
        state={}
        def send(ssh,cmd,data=None,**kw):
            if '/v1/decisions' in cmd:
                state['rid'],state['did']=self.ids(cmd)
                raise vast.CloudUnavailable("Private transport error text omitted from receipt")
            self.assertTrue(cmd.startswith('cat '));self.assertIn(state['rid'],cmd);self.assertIsNone(data)
            return json.dumps(dict(schema=1,sessionId=self.sid,requestId=state['rid'],decisionTraceId=state['did'],
                    status='failed',nativeError={'code':'out_of_memory'},nativeAllocator={'n_ctx':16384},gpu={'available':True})).encode()
        with patch.object(remote,'local_ssh',return_value=['fixture']),patch.object(remote,'send',side_effect=send) as fake:
            with self.assertRaises(vast.CloudUnavailable):self.provider.predict(self.payload)
        self.assertEqual(fake.call_count,2)
        file=self.path/'inference-receipts'/(state['rid']+'.json')
        text=file.read_text();self.assertNotIn('PRIVATE_PAYLOAD_DO_NOT_LOG',text);self.assertNotIn('Private transport error text',text)
        row=json.loads(text);self.assertEqual(row['status'],'failed')
        self.assertEqual(row['nativeReceipt']['nativeError']['code'],'out_of_memory')
        self.assertEqual(row['nativeReceipt']['nativeAllocator']['n_ctx'],16384)


class PublicCapacityQualification(unittest.TestCase):
    def test_full_public_fixture_runs_original_and_maximum_axis_stage_before_ready(self):
        import sensenova_qualify_worker as qual
        fixture=json.loads((Path(__file__).parent/'fixtures/sensenova_public_room_capacity.json').read_text())
        full=fixture['fullArticulation']
        self.assertEqual(full['objectCount'],97);self.assertEqual(full['jointAxisCount'],81)
        self.assertEqual(full['faceChannelCount'],54);self.assertEqual(full['tactileProbeCount'],58)
        self.assertEqual(full['additionalStages'][0]['choiceCount'],82)
        # Real subprocess wire/worker lifecycle with a deliberately neutral
        # fake decision engine. This validates the qualification protocol,
        # not model accuracy, token throughput or actual GPU memory.
        with tempfile.TemporaryDirectory() as root:
            binary=Path(root)/'neutral-qualification-engine'
            binary.write_text('#!'+sys.executable+'\n'+r'''
import base64,io,json,sys
from PIL import Image
def answer(req):
 out={}
 for key,q in req['questions'].items():
  if key=='side':
   asset=next(iter(req['assets'].values()))
   with Image.open(io.BytesIO(base64.b64decode(asset['data_base64']))) as img:
    r,g,b=img.getpixel((0,0));selected='left' if r>b else 'right'
  else:selected=next(iter(q['criteria']))
  out[key]={'choice':selected,'scores':{}}
 return {'answers':out,'usage':{'input_tokens':len(json.dumps(req.get('state',{})))//4}}
if '--worker' in sys.argv:
 print('{"ready":true}',flush=True)
 for line in sys.stdin:print(json.dumps(answer(json.loads(line))),flush=True)
else:print(json.dumps(answer(json.load(sys.stdin))),flush=True)
''')
            binary.chmod(0o700)
            route={'questions':{'route':{'type':'choice','criteria':{'review':'neutral route'}}}}
            snap={'devices':[{'deviceUsedMiB':7000}],'workerAllocations':[{'usedMiB':6500}]}
            with patch.object(qual,'gpu_snapshot',return_value=snap):
                r=qual.qualify(binary,'public-language','public-projector','public-packed',route,fixture)
            self.assertTrue(r['fixturePass']);self.assertTrue(r['sameWorkerAllCalls'])
            self.assertTrue(r['gpuAttributionConfirmed']);self.assertEqual(len(r['fullArticulationCapacity']),2)
            self.assertEqual(r['fullArticulationCapacity'][1]['choiceCount'],82)
            self.assertEqual(r['fullArticulationCapacity'][0]['tactileProbeCount'],58)
            self.assertEqual(len(r['results']),7)
            full['payload']['state']['appearance']['articulation']['tactile']['hands']['left']['probePositions'].pop()
            with self.assertRaisesRegex(ValueError,'incomplete sensor capacity'):
                qual.qualify(binary,'a','b','c',route,fixture)


if __name__=='__main__':unittest.main()
