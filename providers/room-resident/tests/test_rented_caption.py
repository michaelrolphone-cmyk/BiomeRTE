import hashlib,io,json,pathlib,subprocess,tempfile,threading,time,unittest
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import rented_caption as rc
import training_caption
from training_media import TrainingLibrary
from vast_compute import lease_paths

class ParallelCaptions(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.data=pathlib.Path(self.temp.name);self.lib=TrainingLibrary(self.data)
        self.lib._start_caption_worker=lambda:None
        self.key='a'*32;self.source=self.lib.sources/self.key;self.source.mkdir();(self.source/'frames').mkdir()
        for i in range(4):Image.new('RGB',(128,64),'blue').save(self.source/'frames'/f'{i}.jpg')
        self.lib._write(self.source,dict(id=self.key,status='ready',captionContext='blue fixture',frames=[
          dict(index=i,selected=i!=3,caption='kept' if i==2 else '',rotation=0) for i in range(4)],
          captionJob=dict(id='b'*32,status='queued',pending=[dict(index=i,rotation=0) for i in range(2)],total=2,completed=0,skipped=0,errors=[],prompt='Factual prompt')))
    def test_disjoint_claims_retry_and_caption_preservation(self):
        local=self.lib.claim_caption('local');remote=self.lib.claim_caption('rented')
        self.assertEqual(local['key'][2],0);self.assertEqual(remote['key'][2],1)
        self.assertIsNone(self.lib.claim_caption('rented'))
        self.assertEqual(remote['context'],'blue fixture');self.assertEqual(remote['prompt'],'Factual prompt')
        self.assertTrue(self.lib.finish_caption(local,'local'))
        self.assertFalse(self.lib.finish_caption(local,'duplicate'))
        self.assertFalse(self.lib.finish_caption(remote,retry=True))
        self.assertEqual(self.lib._read(self.source)['captionJob']['pending'],[dict(index=1,rotation=0)])
        retried=self.lib.claim_caption('local');self.assertEqual(retried['key'],remote['key'])
        self.assertTrue(self.lib.finish_caption(retried,'retried'))
        r=self.lib._read(self.source);self.assertEqual([x['caption'] for x in r['frames']],['local','retried','kept',''])
        self.assertEqual(r['captionJob']['completed'],2)
    def test_selection_rotation_and_manual_edit_win(self):
        remote=self.lib.claim_caption('rented')
        self.lib.edit(self.key,0,dict(selected=False))
        self.assertFalse(self.lib.finish_caption(remote,'old'))
        second=self.lib.claim_caption('rented')
        self.lib.edit(self.key,1,dict(caption='manual'))
        self.assertFalse(self.lib.finish_caption(second,'overwrite'))
        self.assertEqual([x['caption'] for x in self.lib._read(self.source)['frames']],['','manual','kept',''])
    def test_rotation_and_stale_receipt_after_reclaim(self):
        claim=self.lib.claim_caption('rented')
        self.lib.edit(self.key,0,dict(rotation=90))
        self.assertFalse(self.lib.finish_caption(claim,'old orientation'))
        pending=self.lib._read(self.source)['captionJob']['pending']
        # If rotation changed the queued item, the old receipt may not consume it.
        self.assertEqual(self.lib._read(self.source)['frames'][0]['caption'],'')
        claim=self.lib.claim_caption('rented')
        self.assertIsNotNone(claim)
        self.lib.finish_caption(claim,retry=True)
        replacement=self.lib.claim_caption('rented')
        self.assertEqual(replacement['key'],claim['key'])
        self.assertNotEqual(replacement['token'],claim['token'])
        self.assertFalse(self.lib.finish_caption(claim,'late duplicate'))
        self.assertTrue(self.lib.finish_caption(replacement,'new receipt'))
        self.assertFalse(self.lib.finish_caption(replacement,'duplicate'))
        self.assertEqual(self.lib._read(self.source)['captionJob']['completed'],1)
    def test_restart_releases_unfinished_claims(self):
        self.lib.claim_caption('local');self.lib.claim_caption('rented')
        recovered=TrainingLibrary(self.data)
        self.assertEqual(recovered.claim_caption('rented')['key'][2],0)
        self.assertEqual(recovered.claim_caption('local')['key'][2],1)
    def test_allowed_snapshot_does_not_expand(self):
        allowed={(self.key,'b'*32,1):dict(index=1,rotation=0)}
        self.assertEqual(self.lib.claim_caption('rented',allowed)['key'][2],1)
        self.assertIsNone(self.lib.claim_caption('rented',allowed))
        self.assertEqual(self.lib.claim_caption('local')['key'][2],0)
    def test_transport_fixture_and_failure_returns_claim_to_mac(self):
        self.service=SimpleNamespace(data=self.data,training=self.lib,stop=threading.Event())
        rental=rc.Captions(self.service);key='c'*32;folder=rental.root/key;folder.mkdir()
        rental.state=dict(id=key,phase='preparing',completed=0)
        statuses=[];requests=[]
        class FakeLease:
            def __init__(self,settings,path):self.settings=settings;self.stop=threading.Event()
            def create(self,job,profile):statuses.append(('create',profile))
            def wait_ready(self,independent=False):return {}
            def read(self):return dict(deadline=time.time()+90,gpu='fixture-CUDA')
            def finish(self):statuses.append(('finish',True));return True
        def ssh(_,command,**kw):
            if 'health' in command:return b'ready'
            if 'grep -E' in command:return b'I load_tensors: offloaded 33/33 layers to GPU\nI load_tensors: CUDA0 model buffer size = 5200.00 MiB\nI srv server-context: initializing, n_slots = 8, n_ctx_slot = 32768, kv_unified = false\nI srv server_on_li: listening on http://localhost:18790'
            return b''
        def request(_,image,context,prompt,timeout,**kw):
            requests.append((context,prompt))
            if 'Name only' in prompt:
                with Image.open(io.BytesIO(image)) as im:return 'red' if im.getpixel((0,0))[0]>100 else 'blue'
            if len(requests)==3:return 'rented success'
            raise OSError('lost rented connection')
        with patch.object(rc,'model_files',return_value=[(n,'a'*64,1) for n in rc.FILES]),patch.object(rc.vast,'Lease',FakeLease),patch.object(rc.vast,'ssh_args',return_value=[]),patch.object(rc.vast,'run_ssh',side_effect=ssh),patch.object(rc,'request',side_effect=request):
            rental.run(key,folder)
        self.assertEqual(rental.status()['completed'],1);self.assertEqual(rental.status()['phase'],'failed')
        self.assertEqual(json.loads((folder/'gpu-proof.json').read_text())['offloadedLayers'],33)
        self.assertTrue(all(r['verified'] for r in json.loads((folder/'vision-proof.json').read_text())))
        self.assertTrue(rental.status()['released']);self.assertEqual(statuses[-1],('finish',True))
        self.assertTrue(statuses[0][1]['allowConcurrent']);self.assertTrue(statuses[0][1]['independentTarget'])
        self.assertEqual(requests[2],('blue fixture','Factual prompt'))
        self.assertEqual(sum(f['caption']=='rented success' for f in self.lib._read(self.source)['frames']),1)
        self.assertIsNotNone(self.lib.claim_caption('local'))
    def test_setup_failure_retains_sanitized_host_logs_before_release(self):
        service=SimpleNamespace(data=self.data,training=self.lib,stop=threading.Event())
        rental=rc.Captions(service);key='d'*32;folder=rental.root/key;folder.mkdir()
        rental.state=dict(id=key,phase='preparing',completed=0)
        order=[]
        class FakeLease:
            def __init__(self,settings,path):self.settings=settings;self.stop=threading.Event()
            def create(self,job,profile):pass
            def wait_ready(self,independent=False):return {}
            def read(self):return dict(deadline=time.time()+90,gpu='fixture-CUDA')
            def finish(self):order.append('release');return True
        def ssh(_,command,**kw):
            if 'ROOM_FILE' in command:
                order.append('diagnostic')
                return b'ROOM_FILE done\n1\nROOM_FILE bootstrap.log\nunsupported fixture flag\nAuthorization: Bearer secret123\nhttps://fixture.test/x?token=secret456\ndata:image/jpeg;base64,ABCDEF'
            if 'health' in command:return b'failed'
            return b''
        with patch.object(rc,'model_files',return_value=[(n,'a'*64,1) for n in rc.FILES]),patch.object(rc.vast,'Lease',FakeLease),patch.object(rc.vast,'ssh_args',return_value=[]),patch.object(rc.vast,'run_ssh',side_effect=ssh):
            rental.run(key,folder)
        self.assertEqual(order,['diagnostic','release'])
        status=rental.status()
        self.assertEqual(status['errorType'],'CloudUnavailable')
        self.assertIn('CUDA model or projector bootstrap failed',status['error'])
        diagnostic=json.loads((folder/'setup-diagnostics.json').read_text())
        logs=diagnostic['hostSetupLogs']
        self.assertIn('unsupported fixture flag',logs)
        self.assertNotIn('secret123',logs);self.assertNotIn('secret456',logs);self.assertNotIn('ABCDEF',logs)
        self.assertIn('[redacted]',logs)
        self.assertEqual(diagnostic['errorType'],'CloudUnavailable')
    def test_lease_discovery_caption_and_exact_wire_prompt(self):
        run=self.data/'mflux-training'/'rented-caption-runs'/'c'
        run.mkdir(parents=True);(run/'vast-lease.json').write_text('{}')
        self.assertIn(run/'vast-lease.json',list(lease_paths(self.data)))
        script=rc.bootstrap([(f,'a'*64,1) for f in rc.FILES])
        self.assertEqual(subprocess.run(['bash','-n'],input=script.encode()).returncode,0)
        self.assertIn('--mmproj',script);self.assertIn('--reasoning off',script);self.assertIn('127.0.0.1',script)
        self.assertLess(script.index('--list-devices'),script.index('huggingface.co/'))
        self.assertLess(script.index('--help'),script.index('huggingface.co/'))
        self.assertNotIn(chr(92)+chr(36)+'{LD_LIBRARY_PATH',script)
        image=(self.source/'frames/0.jpg').read_bytes()
        req=training_caption.caption_request(image,'blue fixture','Factual prompt')
        # Exact preprocessing checked through one synthetic HTTP response.
        sent={}
        def invoke(_,cmd,**kwargs):
            parts=cmd.split();key,sha=parts[-2:];identity=dict(requestKey=key,requestSha=sha)
            if ' submit ' in cmd:
                sent.update(json.loads(kwargs['data']));return json.dumps(dict(identity,status='submitted')).encode()
            if sent:return json.dumps(dict(identity,status='complete',response={'choices':[{'finish_reason':'stop','message':{'content':'blue'}}]})).encode()
            return json.dumps(dict(identity,status='unsubmitted')).encode()
        with patch.object(rc.vast,'run_ssh',side_effect=invoke):
            self.assertEqual(rc.request([],image,'blue fixture','Factual prompt',20,remote='/fixture',identity='one'),'blue')
        self.assertEqual(sent['messages'],req['messages'])
        self.assertEqual(sent['model'],rc.MODEL)
        with self.assertRaises(ValueError):rc.parse_caption('{"choices":[{"finish_reason":"length","message":{"content":"partial"}}]}')

class RequestReceipt(unittest.TestCase):
    def test_actual_helper_lost_submit_response_duplicate_fetch_and_real_error(self):
        import http.server,shlex,sys
        from collections import Counter
        hits=Counter();fail=threading.Event()
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                raw=self.rfile.read(int(self.headers['Content-Length']))
                hits[hashlib.sha256(raw).hexdigest()]+=1
                if fail.is_set():self.send_response(500);self.end_headers();return
                body=b'{"choices":[{"finish_reason":"stop","message":{"content":"blue fixture"}}]}'
                self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);helper=root/'receipt-worker.py'
            helper.write_text(rc.RECEIPT_WORKER.replace('127.0.0.1:18790','127.0.0.1:'+str(server.server_port)))
            image=io.BytesIO();Image.new('RGB',(128,128),'blue').save(image,'JPEG')
            lost=[False];lost_fetch=[False]
            def ssh(_,cmd,**kw):
                args=shlex.split(cmd);args[0]=sys.executable
                out=subprocess.run(args,input=kw.get('data'),capture_output=True,check=True).stdout
                state=json.loads(out).get('status')
                if ' submit ' in cmd and not lost[0]:lost[0]=True;raise OSError('response lost after remote accepted')
                if state=='complete' and not lost_fetch[0]:lost_fetch[0]=True;raise OSError('response lost after completed generation')
                return out
            def call(identity):
                return rc.request([],image.getvalue(),'fixture','Describe color.',20,remote=tmp,identity=identity)
            with patch.object(rc.vast,'run_ssh',side_effect=ssh):
                self.assertEqual(call('first'),'blue fixture');self.assertTrue(lost[0]);self.assertTrue(lost_fetch[0])
                self.assertEqual(call('first'),'blue fixture');self.assertEqual(sum(hits.values()),1)
                fail.set()
                with self.assertRaises(rc.RemoteCaptionFailed):call('second')
                with self.assertRaises(rc.RemoteCaptionFailed):call('second')
                self.assertEqual(sum(hits.values()),2)
            self.assertEqual(len(list(root.glob('requests/*/receipt.json'))),2)
            self.assertFalse(list(root.glob('requests/*/request.json')))


class BootstrapDependencies(unittest.TestCase):
    def test_existing_utilities_do_not_skip_missing_runtime_package_and_exit_127_is_preserved(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);tools=root/'bin';tools.mkdir()
            def tool(name,body):
                path=tools/name;path.write_text('#!/bin/bash\n'+body+'\n');path.chmod(0o755)
            tool('dpkg-query','if [ "${!#}" = libgomp1 ]; then exit 1; fi; printf "install ok installed"')
            tool('apt-get','printf "%s\n" "$*" >> "$CAPTION_APT_CALLS"')
            # Existing curl and python do not imply runtime libs.
            tool('curl','exit 0');tool('python3','exit 0')
            env={**os.environ,'PATH':str(tools)+':'+os.environ['PATH'],'CAPTION_APT_CALLS':str(root/'apt.log')}
            script='\n'.join(['set -Eeuo pipefail',rc.SETUP_TRAP,*rc.dependency_commands(),"bash -c 'exit 127'","printf unexpected"])
            result=subprocess.run(['bash','-c',script],cwd=root,env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,127,result.stderr)
            self.assertEqual((root/'apt.log').read_text().splitlines(),['update -qq','install -y -qq --no-install-recommends libgomp1'])
            failure=(root/'setup-failure').read_text()
            self.assertIn('exit=127',failure);self.assertIn("bash -c 'exit 127'",failure)
    def test_linker_failure_blocks_weight_download_but_success_reaches_server(self):
        import os
        for missing in (True,False):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as tmp:
                root=pathlib.Path(tmp);tools=root/'bin';tools.mkdir()
                def tool(name,body):
                    path=tools/name;path.write_text('#!/bin/bash\n'+body+'\n');path.chmod(0o755)
                tool('dpkg-query','printf "install ok installed"')
                tool('apt-get','exit 9') # installed packages must not invoke apt
                tool('curl','printf "%s\n" "$*" >> "$CAPTION_DOWNLOADS"; while [ "$#" -gt 1 ]; do if [ "$1" = -o ]; then : > "$2"; fi; shift; done')
                tool('sha256sum','cat >/dev/null; exit 0')
                tool('tar',"""mkdir -p runtime/fake
cat > runtime/fake/llama-server <<'EOF'
#!/bin/bash
case "$1" in
--list-devices) echo CUDA0;;
--version) echo fixture;;
--help) echo '--mmproj --reasoning --reasoning-budget --gpu-layers --ctx-size --parallel --alias --no-webui --log-verbosity';;
*) printf '%s\n' "$*" > "$CAPTION_SERVER";;
esac
EOF
chmod +x runtime/fake/llama-server
: > runtime/fake/libggml-cuda.so
""")
                tool('ldd','if [ "$CAPTION_LINK_MISSING" = yes ]; then echo "libgomp.so.1 => not found"; else echo "libgomp.so.1 => /usr/lib/libgomp.so.1"; fi')
                env={**os.environ,'PATH':str(tools)+':'+os.environ['PATH'],'CAPTION_DOWNLOADS':str(root/'downloads.log'),'CAPTION_SERVER':str(root/'server.log'),'CAPTION_LINK_MISSING':'yes' if missing else 'no'}
                script=rc.bootstrap([(f,'a'*64,1) for f in rc.FILES])
                result=subprocess.run(['bash'],input=script,cwd=root,env=env,capture_output=True,text=True)
                downloads=(root/'downloads.log').read_text()
                if missing:
                    self.assertNotEqual(result.returncode,0)
                    self.assertNotIn('huggingface.co',downloads)
                    self.assertIn('libgomp.so.1 => not found',(root/'linkage.log').read_text())
                else:
                    self.assertEqual(result.returncode,0,result.stderr)
                    self.assertIn('huggingface.co',downloads)
                    self.assertIn('--mmproj',(root/'server.log').read_text());self.assertIn('--log-verbosity 4',(root/'server.log').read_text())


class PinnedOffloadProof(unittest.TestCase):
    # b13713 common/log.h defines TRACE=4, INFO=3, default=3;
    # common/log.cpp maps GGML_LOG_LEVEL_INFO to TRACE and the model's
    # LLAMA_LOG_INFO is routed through that callback.
    def test_genuine_default_trace_mapping_and_negative_gpu_proof(self):
        actual_default='I srv server_run_i: model loaded\nI srv server_on_li: listening on http://localhost:18790\n'
        genuine_trace=('I load_tensors: offloaded 33/33 layers to GPU\n'
                      'I load_tensors: CUDA0 model buffer size = 5200.00 MiB\n'+actual_default)
        # Faithful fixture: at default verbosity the model allocation receipt
        # is omitted; TRACE emits it without changing calculation.
        def upstream_log(verbosity):return genuine_trace if verbosity>=4 else actual_default
        for v in (3,4):
            with patch.object(rc.vast,'run_ssh',return_value=upstream_log(v).encode()):
                if v==3:
                    with self.assertRaises(rc.vast.CloudUnavailable):rc.verify_offload([], '/fixture',lambda:30)
                else:
                    receipt=rc.verify_offload([], '/fixture',lambda:30)
                    self.assertEqual(receipt['offloadedLayers'],33);self.assertTrue(receipt['verified'])
                    self.assertIn('5200.00 MiB',receipt['allocationEvidence'][0])
        zero=genuine_trace.replace('33/33','0/33')
        with patch.object(rc.vast,'run_ssh',return_value=zero.encode()):
            with self.assertRaises(rc.vast.CloudUnavailable):rc.verify_offload([], '/fixture',lambda:30)
        with patch.object(rc.vast,'run_ssh',side_effect=[b'',OSError('transient read'),genuine_trace.encode()]),patch.object(rc.time,'sleep'):
            self.assertEqual(rc.verify_offload([], '/fixture',lambda:30)['offloadedLayers'],33)
        self.assertIsNone(rc.offload_receipt(actual_default))
        self.assertIn('--log-verbosity 4',rc.bootstrap([(f,'a'*64,1) for f in rc.FILES]))
    def test_setup_log_relay_stops_before_private_sentinel(self):
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp)
            process=subprocess.Popen([sys.executable,'-u','-c',rc.STARTUP_LOG_RELAY],cwd=root,stdin=subprocess.PIPE)
            try:
                process.stdin.write(b'offloaded 33/33 layers to GPU\n');process.stdin.flush()
                log=root/'server-setup.log';until=time.monotonic()+3
                while (not log.exists() or not log.read_bytes()) and time.monotonic()<until:time.sleep(.02)
                self.assertIn('offloaded 33/33',log.read_text())
                (root/'setup-logging-complete').touch()
                process.stdin.write(b'PRIVATE_SENTINEL_NOT_RETAINED\n');process.stdin.close()
                self.assertEqual(process.wait(timeout=3),0)
                self.assertNotIn('PRIVATE_SENTINEL',log.read_text())
            finally:
                if process.poll() is None:process.kill();process.wait()
    def test_neutral_color_reply_and_finish_receipt(self):
        self.assertTrue(rc.neutral_color_verified('The dominant color is RED.','red'))
        self.assertTrue(rc.neutral_color_verified('Blue.','blue'))
        self.assertFalse(rc.neutral_color_verified('not red, blue','red'))
        self.assertFalse(rc.neutral_color_verified('credit','red'))
        self.assertFalse(rc.neutral_color_verified('red and blue','red'))
        self.assertEqual(rc.parse_caption(b'{"choices":[{"finish_reason":"stop","message":{"content":"Red."}}]}'),'Red.')
        with self.assertRaises(ValueError):rc.parse_caption(b'{"choices":[{"finish_reason":"length","message":{"content":"Red"}}]}')


class MultiSlotCaptions(unittest.TestCase):
    def test_eight_simultaneous_claims_local_overlap_and_warm_scale_without_rerent(self):
        import re
        with tempfile.TemporaryDirectory() as tmp:
            data=pathlib.Path(tmp);lib=TrainingLibrary(data);lib._start_caption_worker=lambda:None
            key='a'*32;job='b'*32;source=lib.sources/key;source.mkdir();(source/'frames').mkdir()
            for i in range(14):Image.new('RGB',(128,64),'blue').save(source/'frames'/f'{i}.jpg')
            lib._write(source,dict(id=key,status='ready',captionContext='neutral fixture',frames=[
                dict(index=i,selected=True,caption='',rotation=0) for i in range(14)],captionJob=dict(id=job,status='queued',
                pending=[dict(index=i,rotation=0) for i in range(14)],total=14,completed=0,skipped=0,errors=[],prompt='Factual prompt')))
            service=SimpleNamespace(data=data,training=lib,stop=threading.Event());rental=rc.Captions(service)
            run='c'*32;folder=rental.root/run;folder.mkdir();rental.state=dict(id=run,phase='preparing',completed=0)
            events=[];scripts=[];slots=[0];first_started=threading.Event();release=threading.Event()
            mutex=threading.Lock();active=0;peak={8:0,4:0};ids=set();first_count=0
            class FakeLease:
                def __init__(self,settings,path):self.settings=settings;self.stop=threading.Event()
                def create(self,job,profile):events.append('create')
                def wait_ready(self,independent=False):return {}
                def read(self):return dict(deadline=time.time()+90,gpu='fixture-CUDA')
                def finish(self):events.append('release');return True
            def ssh(_,command,**kw):
                if 'cat > bootstrap.sh' in command:
                    script=kw['data'].decode();scripts.append(script)
                    slots[0]=int(re.search(r'--parallel ([0-9]+)',script)[1]);events.append('launch-'+str(slots[0]))
                if 'touch stop-server' in command:
                    self.assertEqual(len(ids),8)
                    self.assertEqual(lib._read(source)['captionJob']['completed'],9)
                    events.append('stop-child')
                if 'test -f done' in command:return b'stopped'
                if 'health' in command:return b'ready'
                if 'grep -E' in command:
                    return f'I offloaded 33/33 layers to GPU\nI initializing, n_slots = {slots[0]}, n_ctx_slot = 32768\nI listening on http://localhost:18790'.encode()
                return b''
            def request(_,image,context,prompt,timeout,**kw):
                nonlocal active,first_count
                if kw['identity'].startswith('fixture:'):
                    with Image.open(io.BytesIO(image)) as im:return 'red' if im.getpixel((0,0))[0]>100 else 'blue'
                with mutex:
                    self.assertNotIn(kw['identity'],ids);ids.add(kw['identity'])
                    active+=1;peak[slots[0]]=max(peak[slots[0]],active)
                    if slots[0]==8:
                        first_count+=1
                        if first_count==8:first_started.set()
                if slots[0]==8:
                    if not release.wait(10):raise RuntimeError('fixture not released')
                else:time.sleep(.05)
                with mutex:active-=1
                return 'remote '+kw['identity']
            with patch.object(rc,'model_files',return_value=[(n,'a'*64,1) for n in rc.FILES]),patch.object(rc.vast,'Lease',FakeLease),patch.object(rc.vast,'ssh_args',return_value=[]),patch.object(rc.vast,'run_ssh',side_effect=ssh),patch.object(rc,'request',side_effect=request):
                thread=threading.Thread(target=rental.run,args=(run,folder),daemon=True);rental.thread=thread;thread.start()
                try:
                    self.assertTrue(first_started.wait(10),rental.status())
                    r=lib._read(source);self.assertEqual(len(r['captionJob']['remoteCurrents']),8)
                    local=lib.claim_caption('local');self.assertNotIn(local['key'][2],r['captionJob']['remoteCurrents'])
                    self.assertTrue(lib.finish_caption(local,'local result'))
                    self.assertEqual(rental.control({'parallel':4})['requestedParallel'],4)
                    self.assertEqual(rental.status()['activeParallel'],8)
                finally:release.set()
                thread.join(20);self.assertFalse(thread.is_alive(),rental.status())
            self.assertEqual(events,['create','launch-8','stop-child','launch-4','release'])
            self.assertEqual(peak[8],8);self.assertGreaterEqual(peak[4],2);self.assertLessEqual(peak[4],4)
            self.assertIn('--ctx-size 262144 --parallel 8',scripts[0])
            self.assertIn('--ctx-size 131072 --parallel 4',scripts[1])
            self.assertNotIn('huggingface.co',scripts[1]);self.assertNotIn('github.com',scripts[1]);self.assertNotIn('apt-get',scripts[1])
            self.assertEqual(rental.status()['phase'],'complete');self.assertEqual(rental.status()['completed'],13)
            self.assertEqual(lib._read(source)['captionJob']['completed'],14)
            self.assertEqual(len(ids),13);self.assertEqual(CaptionsParallelSetting(service),4)

    def test_only_verified_capacity_failure_restarts_same_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=pathlib.Path(tmp);lib=TrainingLibrary(data);service=SimpleNamespace(data=data,training=lib,stop=threading.Event())
            rental=rc.Captions(service);key='d'*32;folder=rental.root/key;folder.mkdir();rental.state=dict(id=key,phase='preparing',completed=0)
            attempts=[]
            def launch(ssh,remote,script,lease,first=False):attempts.append((script,first))
            def qualify(ssh,remote,lease,folder,parallel,generation):
                if parallel==8:raise rc.vast.CloudUnavailable('startup failed')
            with patch.object(rental,'launch',side_effect=launch),patch.object(rental,'qualify',side_effect=qualify),patch.object(rc,'capture_setup_diagnostic',return_value={'hostSetupLogs':'CUDA error: out of memory'}),patch.object(rc.vast,'run_ssh',return_value=b'stopped'):
                value=rental.launch_requested([], '/fixture',None,folder,[(n,'a'*64,1) for n in rc.FILES],8,first=True)
            self.assertEqual(value,7);self.assertEqual(len(attempts),2);self.assertTrue(attempts[0][1]);self.assertFalse(attempts[1][1])
            self.assertNotIn('huggingface.co',attempts[1][0]);self.assertEqual(rental.status()['requestedParallel'],8)
            self.assertEqual(rental.status()['capacityFallbacks'][0]['attempted'],8)
            self.assertFalse(rental.capacity_failure({'hostSetupLogs':'TLS connection failed'}))
            self.assertRaises(ValueError,rc.validate_parallel,0);self.assertRaises(ValueError,rc.validate_parallel,1.5)
            self.assertEqual(rc.validate_parallel(9),9)

def CaptionsParallelSetting(service):
    return rc.Captions(service).status()['requestedParallel']

class IndependentConcurrentReceipts(unittest.TestCase):
    def test_eight_actual_remote_helpers_inflight(self):
        import http.server,shlex,sys
        from concurrent.futures import ThreadPoolExecutor
        barrier=threading.Barrier(8);lock=threading.Lock();active=0;peak=0;hits=0
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                nonlocal active,peak,hits
                self.rfile.read(int(self.headers['Content-Length']))
                with lock:active+=1;peak=max(peak,active);hits+=1
                barrier.wait(timeout=10)
                body=b'{"choices":[{"finish_reason":"stop","message":{"content":"blue fixture"}}]}'
                self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
                with lock:active-=1
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        server.request_queue_size=16
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);helper=root/'receipt-worker.py';helper.write_text(rc.RECEIPT_WORKER.replace('127.0.0.1:18790','127.0.0.1:'+str(server.server_port)))
            image=io.BytesIO();Image.new('RGB',(128,128),'blue').save(image,'JPEG')
            def ssh(_,cmd,**kw):
                args=shlex.split(cmd);args[0]=sys.executable
                return subprocess.run(args,input=kw.get('data'),capture_output=True,check=True).stdout
            def run(i):return rc.request([],image.getvalue(),'fixture','Describe color.',25,remote=tmp,identity='distinct-'+str(i))
            with patch.object(rc.vast,'run_ssh',side_effect=ssh):
                with ThreadPoolExecutor(max_workers=8) as pool:values=list(pool.map(run,range(8)))
            self.assertEqual(values,['blue fixture']*8);self.assertEqual(peak,8);self.assertEqual(hits,8)
            self.assertEqual(len(list(root.glob('requests/*/receipt.json'))),8)
            self.assertFalse(list(root.glob('requests/*/request.json')))


class IndependentFrameFailures(unittest.TestCase):
    def fixture(self,tmp,count=12):
        data=pathlib.Path(tmp);lib=TrainingLibrary(data);lib._start_caption_worker=lambda:None
        source_id='a'*32;job_id='b'*32;source=lib.sources/source_id;source.mkdir();(source/'frames').mkdir()
        for i in range(count):Image.new('RGB',(64,64),'blue').save(source/'frames'/f'{i}.jpg')
        pending=[dict(index=i,rotation=0) for i in range(count)]
        lib._write(source,dict(id=source_id,status='ready',frames=[dict(index=i,selected=True,caption='',rotation=0) for i in range(count)],
                              captionJob=dict(id=job_id,status='queued',pending=pending,total=count,completed=0,skipped=0,errors=[],prompt='Factual prompt')))
        rental=rc.Captions(SimpleNamespace(data=data,training=lib,stop=threading.Event()))
        run='c'*32;folder=rental.root/run;folder.mkdir();rental.state=dict(id=run,phase='captioning',completed=0)
        allowed={(source_id,job_id,i['index']):dict(i) for i in pending}
        lease=SimpleNamespace(stop=threading.Event(),read=lambda:dict(deadline=time.time()+90))
        return lib,source,rental,folder,allowed,lease

    def test_invalid_model_result_and_frame_claim_defer_only_their_own_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib,source,rental,folder,allowed,lease=self.fixture(tmp)
            original=lib._oriented;lock=threading.Lock();calls=[]
            def oriented(path,rotation):
                if pathlib.Path(path).stem=='10':raise OSError('private sentinel not stored')
                return original(path,rotation)
            def request(*args,**kwargs):
                with lock:
                    calls.append(kwargs['identity']);first=len(calls)==1
                if first:raise rc.CaptionResultInvalid('incomplete_caption','length')
                return 'valid independent caption'
            with patch.object(lib,'_oriented',side_effect=oriented),patch.object(rc,'request',side_effect=request):
                self.assertEqual(rental.work_slots([], '/fixture',lease,allowed,8,8),'complete')
            self.assertEqual(len(calls),11) # one claim failed before inference; no duplicate compute
            self.assertEqual(len(set(calls)),11)
            self.assertEqual(rental.status()['completed'],10);self.assertEqual(rental.status()['deferredLocal'],2)
            receipts=[json.loads(f.read_text()) for f in (folder/'item-failures').glob('*.json')]
            self.assertEqual(len(receipts),2)
            output=next(x for x in receipts if x['stage']=='model_output')
            claim=next(x for x in receipts if x['stage']=='frame')
            self.assertEqual(output['finishReason'],'length');self.assertEqual(output['reason'],'incomplete_caption')
            self.assertEqual(claim['reason'],'frame_claim_image_failed');self.assertEqual(claim['frameErrorType'],'OSError')
            self.assertEqual(claim['index'],10);self.assertTrue(all(x['disposition']=='local_retry' for x in receipts))
            self.assertNotIn('private sentinel',json.dumps(receipts));self.assertNotIn('valid independent caption',json.dumps(receipts))
            r=lib._read(source);indices={x['index'] for x in r['captionJob']['pending']}
            self.assertEqual(indices,{x['index'] for x in receipts});self.assertEqual(r['captionJob']['errors'],[])
            for item in receipts:self.assertNotIn((item['source'],item['job'],item['index']),allowed)
            self.assertFalse(r['captionJob'].get('remoteCurrents'))
            while (local:=lib.claim_caption('local')) is not None:
                self.assertTrue(lib.finish_caption(local,'local completion'))
            self.assertEqual(lib._read(source)['captionJob']['completed'],12)

    def test_unspecified_valueerror_still_drains_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib,source,rental,folder,allowed,lease=self.fixture(tmp)
            lock=threading.Lock();calls=[]
            def request(*args,**kwargs):
                with lock:
                    calls.append(kwargs['identity']);first=len(calls)==1
                if first:raise ValueError('private unknown detail must not persist')
                return 'valid caption'
            with patch.object(rc,'request',side_effect=request):
                with self.assertRaises(ValueError):rental.work_slots([], '/fixture',lease,allowed,2,8)
            self.assertLessEqual(len(calls),2)
            self.assertEqual(rental.status().get('deferredLocal',0),0)
            receipt=json.loads(next((folder/'item-failures').glob('*.json')).read_text())
            self.assertEqual(receipt['errorType'],'ValueError');self.assertEqual(receipt['stage'],'request')
            self.assertEqual(receipt['disposition'],'local_retry_and_drain')
            self.assertNotIn('private unknown detail',json.dumps(receipt))
            self.assertIsNotNone(lib.claim_caption('local'))

    def test_model_receipt_types_and_image_preprocessing_boundary(self):
        for body,reason,finish in (
            (b'{"choices":[{"finish_reason":"length","message":{"content":"private partial"}}]}','incomplete_caption','length'),
            (b'{"choices":[{"finish_reason":"stop","message":{"content":" "}}]}','empty_caption','stop'),
            (b'{"choices":[{"finish_reason":"private unusual value","message":{"content":"secret"}}]}','incomplete_caption','unexpected'),
            (b'{"choices":[]}','missing_caption_choice','missing'),
            (b'{"choices":[{"finish_reason":"stop","message":{"content":null}}]}','invalid_caption_content','stop'),
        ):
            with self.assertRaises(rc.CaptionResultInvalid) as exc:rc.parse_caption(body)
            self.assertEqual(exc.exception.reason,reason);self.assertEqual(exc.exception.finish_reason,finish)
            self.assertNotIn('private',str(exc.exception))
        self.assertEqual(rc.parse_caption(b'{"choices":[{"finish_reason":"stop","message":{"content":"blue fixture"}}]}'),'blue fixture')
        with patch.object(rc.vast,'run_ssh') as ssh:
            with self.assertRaises(rc.CaptionFrameInvalid) as exc:rc.request([],b'not a jpeg','','fixture',20,remote='/fixture',identity='bad-frame')
            self.assertEqual(exc.exception.reason,'frame_image_preprocessing_failed');ssh.assert_not_called()
