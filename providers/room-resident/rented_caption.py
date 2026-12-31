"""One separately authorized parallel caption rental; Mac owns all claims."""
from __future__ import annotations
import hashlib,io,json,math,os,re,shlex,subprocess,threading,time,uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
import brain,training_caption
import vast_compute as vast
from mflux_jobs import atomic_json

MODEL='huihui-qwen3.5-9b-abliterated'
REPO='mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF'
FILES=('Huihui-Qwen3.5-9B-abliterated.Q4_K_M.gguf','mmproj-Huihui-Qwen3.5-9B-abliterated-f16.gguf')
REVISION='419ca34f424adbd9276c09e0271cb6b718e8da1d'
PUBLISHED={
 FILES[0]: (FILES[0],'ea1858ef4dc4b648b8dbb44612962a0333e945060dd0545ac0f28d7c4416e4b3',5627045248),
 FILES[1]: ('Huihui-Qwen3.5-9B-abliterated.mmproj-f16.gguf','56f07ff42fc9ab24fc06a93dce5a48fb2dbe08bff1a1c6e519d50af450820148',918166016)}
TAG='b13713'
ASSETS=(
 ('llama-b13713-bin-ubuntu-cuda-12.8-x64.tar.gz','5993197f497e3e9d9ad878c87122f26076702385a8a057ae8c6ca8647018a285',244413483),
 ('cudart-llama-b13713-bin-ubuntu-cuda-12.8-x64.tar.gz','b71332c237b55e3993bf1dab460db14f578b638fdfdc81f4b70162d5a09c91bd',594379777))
def model_files(data):
    if brain.read_config(data)['model']!=MODEL:raise ValueError('Configured caption model has no verified CUDA artifact mapping')
    root=Path.home()/'.lmstudio/models'/REPO
    result=[]
    for name in FILES:
        f=root/name
        with f.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        if (digest,f.stat().st_size)!=PUBLISHED[name][1:]:raise ValueError('Local caption model artifact differs from pinned public weights')
        result.append((name,digest,f.stat().st_size))
    return result

# Ubuntu Noble packages from a checksum-verified DT_NEEDED audit of both
# b13713 archives: glibc (loader/libc/libdl/libm/libpthread/librt), OpenSSL
# (libssl/libcrypto), GCC (libgcc_s/libgomp/libstdc++). The release also
# requires libcuda.so.1 from the host driver, not an Ubuntu apt package.
# The NVIDIA host injects libcuda/driver libraries; do not install a driver
# into the container. The CUDA toolkit libraries arrive in pinned ASSETS.
RUNTIME_PACKAGES=('curl','ca-certificates','python3','libc6','libssl3t64','libgomp1','libstdc++6','libgcc-s1')
SETUP_TRAP=r"""trap 'rc=$?; printf "exit=%s command=%s\n" "$rc" "$BASH_COMMAND" > setup-failure; exit "$rc"' ERR"""
def dependency_commands():
    """Check the actual package set independent of utility binaries."""
    packages=' '.join(shlex.quote(x) for x in RUNTIME_PACKAGES)
    return ["printf 'ROOM_SETUP dependencies\n'",'missing=()',
            "for pkg in "+packages+"; do if ! dpkg-query -W -f='${Status}' \"$pkg\" 2>/dev/null | grep -qx 'install ok installed'; then missing+=(\"$pkg\"); fi; done",
            'if [ -n "${missing[0]:-}" ]; then apt-get update -qq; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "${missing[@]}"; fi']

# Pinned llama.cpp b13713 common/log.cpp maps GGML_LOG_LEVEL_INFO to
# LOG_LEVEL_TRACE (4), while common/log.h's default is LOG_LEVEL_INFO (3).
# Model-loader offloaded-layer receipts use LLAMA_LOG_INFO, so explicitly
# request TRACE during startup. The relay discards subsequent inference logs.
SLOT_CONTEXT=32768
DEFAULT_PARALLEL=8

def validate_parallel(value):
    # llama.cpp's CLI parses context size as a signed integer. No arbitrary
    # software slot cap; the actual GPU/context admission is authoritative.
    if type(value)!=int or value<1 or value*SLOT_CONTEXT>2147483647:
        raise ValueError('Provide a positive caption slot count within llama.cpp context capacity')
    return value

LOG_RELAY_FUNCTION = """import pathlib,sys
def relay(stream):
    marker=pathlib.Path('setup-logging-complete')
    with pathlib.Path('server-setup.log').open('ab',buffering=0) as log:
        for line in stream:
            if not marker.exists():
                log.write(line)
"""
STARTUP_LOG_RELAY = LOG_RELAY_FUNCTION+"\nrelay(sys.stdin.buffer)\n"
# Every launch has a cooperative stop marker. The owner controller drains
# all admitted receipt requests before signalling it; supervisor alone owns
# its child, so no PID guessing or external process/service management.
SERVER_SUPERVISOR = LOG_RELAY_FUNCTION+"""import subprocess,threading,time
child=subprocess.Popen(sys.argv[1:],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
reader=threading.Thread(target=relay,args=(child.stdout,),daemon=True)
reader.start()
while child.poll() is None:
    if pathlib.Path('stop-server').exists():
        child.terminate()
        break
    time.sleep(.1)
code=child.wait()
reader.join()
sys.exit(code if code>=0 else 128-code)
"""

def launch_command(parallel):
    parallel=validate_parallel(parallel)
    return ('python3 -u -c '+shlex.quote(SERVER_SUPERVISOR)+' "$server" --model '+shlex.quote(FILES[0])+
            ' --mmproj '+shlex.quote(FILES[1])+' --host 127.0.0.1 --port 18790 --alias '+MODEL+
            ' --gpu-layers 999 --ctx-size '+str(parallel*SLOT_CONTEXT)+' --parallel '+str(parallel)+
            ' --reasoning off --reasoning-budget 0 --no-webui --log-verbosity 4')

def runtime_discovery():
    return ['server=$(find runtime -type f -name llama-server -print -quit); test -n "$server"',
            'export LD_LIBRARY_PATH="$(find "$(pwd)/runtime" -type f -name "*.so*" -exec dirname {} \\; | sort -u | paste -sd: -):'+chr(36)+'{LD_LIBRARY_PATH:-}"']

def relaunch_script(parallel):
    # Reuse the very same files whose hashes passed initial bootstrap.
    # Nothing here downloads or installs anything.
    commands=['set -Eeuo pipefail','umask 077',SETUP_TRAP,*runtime_discovery()]
    for name,(_,digest,_) in PUBLISHED.items():
        commands.append('printf "%s  %s\n" '+digest+' '+shlex.quote(name)+' | sha256sum -c -')
    return '\n'.join(commands+[launch_command(parallel)])+'\n'

def offload_receipt(log):
    """Read the actual upstream layer placement receipt, not device discovery."""
    matches=[]
    for line in log.splitlines():
        hit=re.search(r'offloaded ([0-9]+)/([0-9]+) layers to GPU',line)
        if hit:
            count,total=map(int,hit.groups())
            matches.append((count,total,line))
    if not matches:return None
    count,total,line=matches[-1]
    slot=re.search(r'n_slots\s*=\s*([0-9]+),\s*n_ctx_slot\s*=\s*([0-9]+)',log)
    return dict(offloadedLayers=count,totalLayers=total,verified=0<count<=total,
                slots=int(slot[1]) if slot else None,contextPerSlot=int(slot[2]) if slot else None,
                evidence=sanitize_diagnostic(line),
                allocationEvidence=[sanitize_diagnostic(x) for x in log.splitlines()
                    if 'model buffer size' in x or 'CUDA' in x and 'buffer' in x])

def verify_offload(ssh,remote,check,parallel=None):
    # A ready health response may precede the asynchronous trace logger.
    # Wait for an actual receipt or the known upstream listening marker;
    # never reject a healthy GPU because log delivery was a few ms late.
    command='cd '+shlex.quote(remote)+'; if [ -f done ]; then echo ROOM_SERVER_EXIT; fi; if [ -f server-setup.log ]; then grep -E "offloaded [0-9]+/[0-9]+ layers to GPU|model buffer size|CUDA.*buffer|n_slots = [0-9]+, n_ctx_slot = [0-9]+|listening on http" server-setup.log || true; fi'
    while True:
        timeout=min(30,check())
        try:raw=vast.run_ssh(ssh,command,timeout=timeout).decode(errors='replace')
        except (vast.CloudUnavailable,subprocess.TimeoutExpired,OSError):
            time.sleep(min(1,check()));continue
        if 'ROOM_SERVER_EXIT' in raw:raise vast.CloudUnavailable('Model server ended before GPU offload was confirmed')
        if 'listening on http' in raw:
            proof=offload_receipt(raw)
            if not proof:raise vast.CloudUnavailable('TRACE startup complete but no model GPU-offload receipt was emitted')
            if not proof['verified']:raise vast.CloudUnavailable('CUDA model reported zero or invalid GPU-offloaded layers: '+proof['evidence'])
            if parallel is not None and (proof['slots']!=parallel or (proof['contextPerSlot'] or 0)<SLOT_CONTEXT):
                raise vast.CloudUnavailable('Server slot/context receipt differs from requested capacity: '+str(proof['slots'])+' slots, '+str(proof['contextPerSlot'])+' tokens per slot')
            return proof
        time.sleep(min(1,check()))

def neutral_color_verified(caption,expected):
    # Accept natural wording/punctuation, but not a reply naming both
    # alternatives or merely containing a matching substring.
    return set(re.findall(r'\b(red|blue)\b',caption.lower()))=={expected}

def bootstrap(files,parallel=DEFAULT_PARALLEL):
    """Pin official CUDA binary and verify exact GGUF/projector before launch."""
    commands=['set -Eeuo pipefail','umask 077',SETUP_TRAP,*dependency_commands(),'mkdir -p runtime']
    for name,sha,_ in ASSETS:
        url=f'https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/{name}'
        commands.extend([f'printf "ROOM_SETUP download %s\\n" {shlex.quote(name)}',f'curl -fL --retry 2 -o {shlex.quote(name)} {shlex.quote(url)}',
                         f'printf "%s  %s\\n" {sha} {shlex.quote(name)} | sha256sum -c -',f'tar -xzf {shlex.quote(name)} -C runtime'])
    commands.extend(["printf 'ROOM_SETUP CUDA discovery and CLI verification\\n'",'server=$(find runtime -type f -name llama-server -print -quit); test -n "$server"',
                     'export LD_LIBRARY_PATH="$(find "$(pwd)/runtime" -type f -name "*.so*" -exec dirname {} \\; | sort -u | paste -sd: -):${LD_LIBRARY_PATH:-}"',
                     "printf 'ROOM_SETUP linked runtime libraries\\n'",
                     'ldd "$server" > linkage.log 2>&1',
                     'while IFS= read -r library; do printf "\\nROOM_LINKAGE %s\\n" "$library" >> linkage.log; ldd "$library" >> linkage.log 2>&1; done < <(find runtime -type f \\( -name "libggml-cuda.so*" -o -name "libmtmd.so*" \\))',
                     'if grep -q "not found" linkage.log; then cat linkage.log >&2; false; fi',
                     '"$server" --list-devices > devices.log 2>&1; grep -q CUDA devices.log' ])
    commands.extend(['"$server" --version > version.log 2>&1','"$server" --help > help.log 2>&1'])
    for flag in ('--mmproj','--reasoning','--reasoning-budget','--gpu-layers','--ctx-size','--parallel','--alias','--no-webui','--log-verbosity'):
        commands.append('printf "ROOM_SETUP verify flag %s\\n" '+shlex.quote(flag));commands.append('grep -q -- '+shlex.quote(flag)+' help.log')
    for name,sha,_ in files:
        url=f'https://huggingface.co/{REPO}/resolve/{REVISION}/{PUBLISHED[name][0]}'
        commands.extend([f'printf "ROOM_SETUP download %s\\n" {shlex.quote(name)}',f'curl -fL --retry 2 -o {shlex.quote(name)} {shlex.quote(url)}',
                         f'printf "%s  %s\\n" {sha} {shlex.quote(name)} | sha256sum -c -'])
    commands.extend(["printf 'ROOM_SETUP load exact model and projector\\n'",launch_command(parallel)])
    return '\n'.join(commands)+'\n'

class CaptionResultInvalid(ValueError):
    """One completed response did not contain a usable caption."""
    def __init__(self,reason,finish_reason=None):
        super().__init__(reason)
        self.reason=reason
        # Preserve an actual standard finish reason, not arbitrary response
        # strings that might contain private text.
        standard={'stop','length','tool_calls','content_filter','function_call'}
        self.finish_reason=(finish_reason if isinstance(finish_reason,str) and finish_reason in standard
                            else 'missing' if finish_reason is None else 'unexpected')

class CaptionFrameInvalid(ValueError):
    """One exact source frame cannot be prepared by the rented worker."""
    def __init__(self,reason,error_type):
        super().__init__(reason)
        self.reason=reason
        self.error_type=error_type if isinstance(error_type,str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',error_type) else 'UnknownError'

def parse_caption(raw):
    try:result=json.loads(raw)
    except (json.JSONDecodeError,UnicodeError) as exc:raise CaptionResultInvalid('malformed_completed_response') from None
    choices=result.get('choices') if isinstance(result,dict) else None
    if not isinstance(choices,list) or not choices or not isinstance(choices[0],dict):
        raise CaptionResultInvalid('missing_caption_choice')
    c=choices[0];finish=c.get('finish_reason')
    if finish!='stop':raise CaptionResultInvalid('incomplete_caption',finish)
    message=c.get('message')
    value=message.get('content') if isinstance(message,dict) else None
    if not isinstance(value,str):raise CaptionResultInvalid('invalid_caption_content',finish)
    value=value.strip()
    if not value:raise CaptionResultInvalid('empty_caption',finish)
    return value

# Standalone remote helper, transferred through the existing authenticated SSH
# route. One exact body produces at most one inference. A receipt survives
# interruption of the SSH session; user images are removed once complete.
RECEIPT_WORKER = r'''import fcntl,hashlib,json,os,pathlib,subprocess,sys,urllib.request
mode,base,key,sha=sys.argv[1:5]
if any(len(v)!=64 or any(c not in '0123456789abcdef' for c in v) for v in (key,sha)):raise SystemExit(2)
root=pathlib.Path(base)/'requests'/key
root.mkdir(parents=True,exist_ok=True,mode=0o700)
os.umask(0o077)
receipt=root/'receipt.json';request=root/'request.json';started=root/'started'
def atomic(path,data):
    tmp=path.with_name(path.name+'.'+str(os.getpid())+'.tmp')
    try:
        with tmp.open('wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)
def record(status,**extra):
    atomic(receipt,json.dumps(dict(requestKey=key,requestSha=sha,status=status,**extra)).encode())
if mode=='status':
    if started.exists() and not receipt.is_file():
        # If no process still holds the inference lock, the original call
        # was interrupted. Do not waste compute by guessing it never ran.
        with (root/'lock').open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:pass
            else:
                if not receipt.is_file():
                    record('error',error='Original inference process ended without a response')
                    request.unlink(missing_ok=True)
    if receipt.is_file():sys.stdout.buffer.write(receipt.read_bytes())
    else:print(json.dumps(dict(requestKey=key,requestSha=sha,status='running' if started.exists() else 'unsubmitted')))
elif mode=='submit':
    data=sys.stdin.buffer.read()
    if hashlib.sha256(data).hexdigest()!=sha:raise SystemExit(3)
    if not receipt.is_file():
        atomic(request,data)
        # If submit dies before spawning, status remains unsubmitted and the
        # Mac safely retries. Duplicate helpers serialize on this frame lock.
        subprocess.Popen([sys.executable,__file__,'work',base,key,sha],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    print(json.dumps(dict(requestKey=key,requestSha=sha,status='submitted')))
elif mode=='work':
    with (root/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if receipt.is_file():request.unlink(missing_ok=True);sys.exit(0)
        if started.exists():
            record('error',error='Original inference process ended without a response')
            request.unlink(missing_ok=True);sys.exit(0)
        try:
            data=request.read_bytes()
            if hashlib.sha256(data).hexdigest()!=sha:raise ValueError('Request integrity mismatch')
            atomic(started,b'1')
            req=urllib.request.Request('http://127.0.0.1:18790/v1/chat/completions',data=data,headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=None) as response:
                result=json.load(response)
            record('complete',response=result)
        except Exception as error:
            record('error',error=type(error).__name__)
        finally:request.unlink(missing_ok=True)
else:raise SystemExit(4)
'''

class RemoteCaptionFailed(ValueError):pass

def request(ssh,image,context,prompt,timeout,*,remote,identity,check=None):
    try:body=training_caption.caption_request(image,context,prompt)
    except training_caption.CaptionImageInvalid as exc:
        raise CaptionFrameInvalid('frame_image_preprocessing_failed',exc.error_type) from None
    # llama.cpp implements reasoning off at the server; omit LM Studio extension.
    body.pop('thinking_budget_tokens',None);body.pop('reasoning_effort',None);body['model']=MODEL
    wire=json.dumps(body,sort_keys=True,separators=(',',':')).encode()
    sha=hashlib.sha256(wire).hexdigest();key=hashlib.sha256((identity+':'+sha).encode()).hexdigest();deadline=time.monotonic()+timeout
    cmd='python3 '+shlex.quote(remote+'/receipt-worker.py')
    address=' '+shlex.quote(remote)+' '+key+' '+sha
    def remaining():
        # The only inference deadline is the existing rental budget. Poll
        # transport timeouts are recoverable, not generation time limits.
        value=deadline-time.monotonic()
        if check is not None:value=min(value,check())
        if value<=0:raise vast.CloudUnavailable('Rented caption budget exhausted')
        return max(0.01,min(30.,value))
    failure=(vast.CloudUnavailable,subprocess.TimeoutExpired,OSError)
    read_failure=failure+(json.JSONDecodeError,)
    while True:
        limit=remaining()
        try:
            receipt=json.loads(vast.run_ssh(ssh,cmd+' status'+address,timeout=limit))
        except read_failure:
            time.sleep(min(1.,remaining()));continue
        if receipt.get('requestSha')!=sha or receipt.get('requestKey')!=key:raise RemoteCaptionFailed('Rented caption response identity mismatch')
        status=receipt.get('status')
        if status=='complete':return parse_caption(json.dumps(receipt.get('response')).encode())
        if status=='error':raise RemoteCaptionFailed('Rented inference failed: '+str(receipt.get('error','unknown')))
        if status=='unsubmitted':
            try:vast.run_ssh(ssh,cmd+' submit'+address,data=wire,timeout=remaining())
            except failure:pass # A lost submit receipt is resolved by status; never blindly regenerate.
        elif status!='running':raise RemoteCaptionFailed('Unknown rented caption receipt state')
        time.sleep(min(1.,remaining()))

def sanitize_diagnostic(value):
    text=str(value)
    text=re.sub(r'(https?://[^\s?]+)\?[^\s]+',r'\1?[redacted]',text)
    text=re.sub(r'(?i)(authorization\s*[:=]\s*(?:bearer\s+)?|(?:api[-_]?key|token|secret|password)\s*[:=]\s*)[^\s,;]+',r'\1[redacted]',text)
    text=re.sub(r'data:[^\s,]+;base64,[A-Za-z0-9+/=]+','[image data omitted]',text)
    return text.replace(chr(13),'\n')


def capture_setup_diagnostic(folder,ssh,remote,lease,phase,error):
    receipt=dict(phase=phase,errorType=type(error).__name__,error=sanitize_diagnostic(error),at=time.time())
    # Local status retains the exact sanitized exception even if the provider
    # already stopped the host. Never request logs after real images begin.
    if phase=='loading' and ssh is not None and remote is not None:
        try:
            remaining=lease.read()['deadline']-time.time() if lease and lease.read() else 0
            if remaining<=0:raise ValueError('Rental budget expired before diagnostic retrieval')
            command='cd '+shlex.quote(remote)+'; for f in done setup-failure bootstrap.log linkage.log devices.log version.log help.log server-setup.log; do printf "\\nROOM_FILE %s\\n" "$f"; if [ -f "$f" ]; then tail -c 24000 "$f"; else printf "(not present)\\n"; fi; done'
            command+='; printf "\\nROOM_GPU_PROOF\\n"; if [ -f server-setup.log ]; then grep -E "offloaded [0-9]+/[0-9]+ layers to GPU|model buffer size|CUDA.*buffer|n_slots = [0-9]+, n_ctx_slot = [0-9]+|listening on http" server-setup.log || true; fi'
            raw=vast.run_ssh(ssh,command,timeout=min(30,remaining))
            receipt['hostSetupLogs']=sanitize_diagnostic(raw.decode(errors='replace'))
        except Exception as exc:
            receipt['hostSetupLogsUnavailable']=sanitize_diagnostic(type(exc).__name__+': '+str(exc))
    atomic_json(Path(folder)/'setup-diagnostics.json',receipt)
    return receipt


class Captions:
    def __init__(self,service):
        self.service=service;self.training=service.training;self.root=self.training.root/'rented-caption-runs'
        self.root.mkdir(mode=0o700,exist_ok=True);self.lock=threading.RLock();self.thread=None;self.stop=threading.Event()
        self.settings_path=self.root/'settings.json'
        self.requested_parallel=validate_parallel(json.loads(self.settings_path.read_text()).get('parallel',DEFAULT_PARALLEL) if self.settings_path.exists() else DEFAULT_PARALLEL)
        self.state={'phase':'idle','completed':0};self.lease=None
        prior=sorted(self.root.glob('*/status.json'),key=lambda x:x.stat().st_mtime)
        if prior:
            self.state=json.loads(prior[-1].read_text())
            if self.state['phase'] not in ('complete','stopped','failed'):
                self.state.update(phase='interrupted',current=None)
    def status(self):
        with self.lock:
            state=dict(self.state,requestedParallel=self.requested_parallel,contextPerSlot=SLOT_CONTEXT)
            if state.get('phase') in ('releasing','interrupted') and state.get('id'):
                receipt=self.root/state['id']/'vast-lease.json'
                if receipt.is_file() and json.loads(receipt.read_text()).get('state')=='released':
                    state.update(phase='stopped',released=True)
            return state
    def update(self,**values):
        with self.lock:
            self.state.update(values)
            if self.state.get('id'):atomic_json(self.root/self.state['id']/'status.json',self.state)
    def control(self,spec):
        enabled=spec.get('enabled')
        if enabled is not None and type(enabled)!=bool:raise ValueError('Specify rented caption worker enabled')
        if enabled is None and 'parallel' not in spec:raise ValueError('Specify caption slot count or worker enabled')
        with self.lock:
            if 'parallel' in spec:
                self.requested_parallel=validate_parallel(spec['parallel'])
                atomic_json(self.settings_path,dict(parallel=self.requested_parallel))
                self.update(requestedParallel=self.requested_parallel)
            if enabled is None:return self.status()
            if not enabled:
                self.stop.set()
                if self.lease:self.lease.stop.set()
                if self.thread and self.thread.is_alive():self.update(phase='stopping')
                return self.status()
            if self.thread and self.thread.is_alive():return self.status()
            if not self.training.caption_pending():raise ValueError('No pending selected captions')
            for receipt in self.root.glob('*/vast-lease.json'):
                if json.loads(receipt.read_text()).get('state')!='released':raise ValueError('Previous caption rental is still awaiting confirmed release')
            if not vast.Settings(self.service.data).read()['configured']:raise ValueError('Rented GPU is not configured')
            key=uuid.uuid4().hex;folder=self.root/key;folder.mkdir(mode=0o700)
            self.stop.clear();self.state=dict(id=key,phase='preparing',completed=0,requestedParallel=self.requested_parallel);self.update()
            self.thread=threading.Thread(target=self.run,args=(key,folder),daemon=True,name='rented-captions')
            self.thread.start();return self.status()
    def check(self,lease):
        if self.stop.is_set() or self.service.stop.is_set():raise vast.Handoff()
        if lease.stop.is_set() or time.time()>=lease.read()['deadline']:raise vast.CloudUnavailable('Rented caption budget exhausted')
        return max(1,math.floor(lease.read()['deadline']-time.time()))
    def desired(self):
        with self.lock:return self.requested_parallel

    def launch(self,ssh,remote,script,lease,*,first=False):
        self.check(lease)
        if not first:
            # Prior server is already stopped and all requests drained.
            # Preserve its logs, never touch downloaded artifacts or receipts.
            archive='launch-archive-'+uuid.uuid4().hex
            vast.run_ssh(ssh,'set -e; cd '+remote+'; mkdir -p '+archive+
                         '; for f in done stop-server setup-logging-complete server-setup.log bootstrap.log setup-failure; do [ ! -f "$f" ] || mv "$f" '+archive+'/; done')
        # The same wrapper is used for initial bootstrap and warm relaunch.
        vast.run_ssh(ssh,'cd '+remote+" && cat > bootstrap.sh && (nohup sh -c 'bash bootstrap.sh; echo $? > done' > bootstrap.log 2>&1 </dev/null &)",data=script.encode())

    def await_ready(self,ssh,remote,lease,parallel):
        while True:
            self.check(lease)
            if not self.training.caption_pending():raise vast.Handoff()
            status=vast.run_ssh(ssh,'cd '+remote+'; if [ -f done ]; then echo failed; elif curl -fsS http://127.0.0.1:18790/health >/dev/null 2>&1; then echo ready; else echo loading; fi').strip()
            if status==b'failed':raise vast.CloudUnavailable('CUDA model or projector bootstrap failed')
            if status==b'ready':return verify_offload(ssh,remote,lambda:self.check(lease),parallel)
            time.sleep(2)

    def qualify(self,ssh,remote,lease,folder,parallel,generation):
        proof=self.await_ready(ssh,remote,lease,parallel)
        launch_folder=folder/'launches'/generation;launch_folder.mkdir(parents=True,exist_ok=True)
        atomic_json(launch_folder/'gpu-proof.json',proof);atomic_json(folder/'gpu-proof.json',proof)
        self.update(gpuProof=proof,activeParallel=parallel)
        from PIL import Image
        vision=[]
        for color in ('red','blue'):
            image=io.BytesIO();Image.new('RGB',(128,128),color).save(image,'JPEG')
            caption=request(ssh,image.getvalue(),'','Name only the dominant visible color, choosing red or blue.',self.check(lease),remote=remote,
                            identity='fixture:'+generation+':'+color,check=lambda:self.check(lease))
            verified=neutral_color_verified(caption,color)
            vision.append(dict(expected=color,response=sanitize_diagnostic(caption),verified=verified))
            atomic_json(launch_folder/'vision-proof.json',vision);atomic_json(folder/'vision-proof.json',vision)
            if not verified:raise vast.CloudUnavailable('Rented vision fixture did not recognize '+color)
        vast.run_ssh(ssh,'cd '+remote+' && touch setup-logging-complete && test -f setup-logging-complete')
        self.update(phase='captioning',visionVerified=True)

    @staticmethod
    def capacity_failure(diagnostic):
        # Back off only for an actual allocation-capacity error, not for
        # networking, incompatible binaries, or a failed vision fixture.
        logs=diagnostic.get('hostSetupLogs','')
        return bool(re.search(r'(?i)(?:CUDA[^\n]*(?:out of memory|allocation failed)|(?:out of memory|failed to allocate)[^\n]*CUDA)',logs))

    def launch_requested(self,ssh,remote,lease,folder,files,requested,*,first=False):
        actual=requested
        while True:
            gen=uuid.uuid4().hex;launch_folder=folder/'launches'/gen;launch_folder.mkdir(parents=True)
            self.update(phase='loading',attemptedParallel=actual,activeParallel=0,launch=gen,visionVerified=False)
            self.launch(ssh,remote,bootstrap(files,actual) if first else relaunch_script(actual),lease,first=first)
            first=False
            try:self.qualify(ssh,remote,lease,folder,actual,gen)
            except vast.CloudUnavailable as exc:
                diagnostic=capture_setup_diagnostic(launch_folder,ssh,remote,lease,'loading',exc)
                if actual<=1 or not self.capacity_failure(diagnostic):
                    atomic_json(folder/'setup-diagnostics.json',diagnostic);raise
                # Capacity failure must have actually ended startup before
                # another server can use this same GPU.
                if vast.run_ssh(ssh,'cd '+remote+'; test -f done && echo stopped || true').strip()!=b'stopped':raise
                history=list(self.state.get('capacityFallbacks',[]))
                history.append(dict(attempted=actual,reason='Verified CUDA allocation capacity failure',next=actual-1,launch=gen))
                self.update(capacityFallbacks=history);actual-=1;continue
            return actual

    def stop_server(self,ssh,remote,lease):
        # Called only after every active caption future has a settled local
        # receipt or its exact claim is returned. No active inference killed.
        self.update(phase='scaling',activeRequests=0,current=[])
        vast.run_ssh(ssh,'cd '+remote+' && touch stop-server')
        while True:
            self.check(lease)
            if vast.run_ssh(ssh,'cd '+remote+'; test -f done && echo stopped || true').strip()==b'stopped':return
            time.sleep(1)

    def item_failure_receipt(self,claim,error,stage,disposition):
        """Durable metadata only: never store a private prompt, frame or reply."""
        source,job,index=claim['key'];token=claim['token']
        receipt=dict(source=source,job=job,index=index,claimToken=token,at=time.time(),
                     stage=stage,errorType=type(error).__name__,disposition=disposition)
        if isinstance(error,CaptionResultInvalid):
            receipt.update(reason=error.reason,finishReason=error.finish_reason)
        elif isinstance(error,CaptionFrameInvalid):
            receipt.update(reason=error.reason,frameErrorType=error.error_type)
        elif isinstance(error,vast.Handoff):receipt['reason']='owner_or_service_stop'
        elif isinstance(error,vast.CloudUnavailable):receipt['reason']='lease_or_transport_failure'
        elif isinstance(error,RemoteCaptionFailed):receipt['reason']='remote_receipt_or_inference_failure'
        elif isinstance(error,subprocess.TimeoutExpired):receipt['reason']='transport_timeout'
        elif isinstance(error,OSError):receipt['reason']=stage+'_io_failure'
        else:receipt['reason']='unclassified_'+stage+'_failure'
        folder=self.root/self.state['id']/'item-failures';folder.mkdir(mode=0o700,exist_ok=True)
        atomic_json(folder/(token+'.json'),receipt)
        return receipt

    def defer_item(self,claim,error,allowed):
        # Snapshot exclusion affects this rental only, not the manifest or
        # selection. The exact pending item remains available to the Mac.
        allowed.pop(claim['key'],None)
        receipt=self.item_failure_receipt(claim,error,'frame' if isinstance(error,CaptionFrameInvalid) else 'model_output','local_retry')
        self.training.finish_caption(claim,retry=True)
        self.update(deferredLocal=self.state.get('deferredLocal',0)+1,lastDeferred=receipt)

    def work_slots(self,ssh,remote,lease,allowed,active,requested):
        """Bound concurrent requests to actual verified server slots."""
        futures={};failure=None;executor=ThreadPoolExecutor(max_workers=active)
        def perform(claim):
            return request(ssh,claim['image'],claim['context'],claim['prompt'],self.check(lease),remote=remote,
                           identity=claim['token'],check=lambda:self.check(lease))
        def stop_for_claim(claim,exc,stage):
            nonlocal failure
            try:self.item_failure_receipt(claim,exc,stage,'local_retry_and_drain')
            except Exception as metadata_error:
                if failure is None:failure=metadata_error
            try:self.training.finish_caption(claim,retry=True)
            except Exception as release_error:
                if failure is None:failure=release_error
            if failure is None:failure=exc
        def settle(future,claim):
            try:label=future.result()
            except (CaptionResultInvalid,CaptionFrameInvalid) as exc:
                try:self.defer_item(claim,exc,allowed)
                except Exception as record_error:stop_for_claim(claim,record_error,'receipt')
                return
            except Exception as exc:
                stop_for_claim(claim,exc,'request');return
            # Persistence failure is not a malformed model result. Drain
            # safely rather than broadly swallowing ValueError.
            try:
                if self.training.finish_caption(claim,label):self.update(completed=self.state['completed']+1)
            except Exception as exc:stop_for_claim(claim,exc,'commit')
        def status():
            self.update(activeRequests=len(futures),current=[dict(source=c['key'][0],index=c['key'][2]) for c in futures.values()])
        try:
            while True:
                # The existing stop/budget guard governs all simultaneous
                # requests, but any already-completed result still commits.
                if failure is None:
                    try:self.check(lease)
                    except Exception as exc:failure=exc
                if failure is None and self.desired()==requested:
                    while len(futures)<active and self.desired()==requested:
                        claim=self.training.claim_caption('rented',allowed)
                        if claim is None:break
                        if not claim['eligible']:
                            self.training.finish_caption(claim);continue
                        if claim['error']:
                            try:self.defer_item(claim,CaptionFrameInvalid('frame_claim_image_failed',claim['error']),allowed)
                            except Exception as exc:
                                stop_for_claim(claim,exc,'receipt');break
                            continue
                        try:futures[executor.submit(perform,claim)]=claim
                        except Exception:
                            self.training.finish_caption(claim,retry=True);raise
                    status()
                if not futures:
                    if failure is not None:raise failure
                    return 'scale' if self.desired()!=requested else 'complete'
                done,_=wait(tuple(futures),timeout=.5,return_when=FIRST_COMPLETED)
                if done:
                    for future in done:settle(future,futures.pop(future))
                    status()
        finally:
            # Even an unexpected controller exception does not discard an
            # already completed individual result or leave a duplicate claim.
            for future,claim in list(futures.items()):settle(future,claim)
            executor.shutdown(wait=True);self.update(activeRequests=0,current=[])

    def run(self,key,folder):
        lease=None;ssh=None;remote=None
        try:
            files=model_files(self.service.data)
            if self.stop.is_set() or not self.training.caption_pending():raise vast.Handoff()
            # Reserve exact queue snapshot before spending. Newly queued work
            # remains local until the owner starts another rental.
            with self.training.lock:
                allowed={}
                image_bytes=0
                for path,r in self.training._records():
                    job=r.get('captionJob') or {}
                    if job.get('status') not in ('running','queued'):continue
                    for i in job['pending']:
                        k=(path.name,job['id'],i['index']);f=path/'frames'/f"{i['index']}.jpg"
                        if k not in self.training._caption_claims and f.is_file():
                            allowed[k]=dict(i);image_bytes+=f.stat().st_size
            count=len(allowed);self.update(queued=count)
            if not count:raise vast.Handoff()
            public_bytes=sum(x[2] for x in files)+sum(x[2] for x in ASSETS)
            net=(public_bytes+image_bytes*2+count*(768*768*3*2))/1e9
            lease=vast.Lease(vast.Settings(self.service.data),folder);self.lease=lease
            profile=dict(networkGB=net,diskGB=math.ceil(public_bytes/1e9+12),purpose='caption',allowConcurrent=True,independentTarget=True)
            self.update(phase='renting');lease.create({'id':key},profile)
            self.check(lease);inst=lease.wait_ready(independent=True);ssh=vast.ssh_args(inst,lease.settings)
            remote='/workspace/room-caption-'+key
            self.update(phase='loading',gpu=lease.read()['gpu'])
            # SSH availability may lag provider readiness; no duplicate rentals.
            while True:
                self.check(lease)
                try:vast.run_ssh(ssh,'mkdir -p '+remote);break
                except vast.CloudUnavailable:time.sleep(2)
            vast.run_ssh(ssh,'cd '+remote+' && cat > receipt-worker.py',data=RECEIPT_WORKER.encode())
            requested=self.desired()
            actual=self.launch_requested(ssh,remote,lease,folder,files,requested,first=True)
            while True:
                result=self.work_slots(ssh,remote,lease,allowed,actual,requested)
                if result=='complete':break
                self.stop_server(ssh,remote,lease)
                requested=self.desired()
                actual=self.launch_requested(ssh,remote,lease,folder,files,requested)
            self.update(phase='complete',current=None)
        except vast.Handoff:self.update(phase='stopped',current=None)
        except Exception as e:
            phase=self.state.get('phase')
            # Keep the exact safe provider/CLI diagnostic before lease teardown.
            # User-media inference logs are intentionally never collected.
            if phase in ('preparing','renting','loading'):
                try:
                    if not (folder/'setup-diagnostics.json').exists():capture_setup_diagnostic(folder,ssh,remote,lease,phase,e)
                except Exception as exc:self.update(diagnosticUnavailable=sanitize_diagnostic(type(exc).__name__+': '+str(exc)))
            detail=sanitize_diagnostic(e) if phase in ('preparing','renting','loading') else type(e).__name__
            # Caption failures can contain user content in raw exception
            # strings; the receipt helper reports only explicit server errors.
            if isinstance(e,RemoteCaptionFailed):detail=sanitize_diagnostic(e)
            self.update(phase='stopped' if self.stop.is_set() or self.service.stop.is_set() else 'failed',
                        error=type(e).__name__+(': '+detail if detail and detail!=type(e).__name__ else ''),
                        errorType=type(e).__name__,failedDuring=phase,current=None)
        finally:
            if lease:
                released=lease.finish()
                self.update(released=released,lastParallel=self.state.get('activeParallel'),activeParallel=0,activeRequests=0)
                if not released:self.update(phase='releasing')
            self.lease=None
