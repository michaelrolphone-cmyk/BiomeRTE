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
            if 'grep -E' in command:return b'I load_tensors: offloaded 33/33 layers to GPU\nI load_tensors: CUDA0 model buffer size = 5200.00 MiB\nI srv server_on_li: listening on http://localhost:18790'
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
        self.assertEqual(self.lib._read(self.source)['frames'][0]['caption'],'rented success')
        self.assertEqual(self.lib.claim_caption('local')['key'][2],1)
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
