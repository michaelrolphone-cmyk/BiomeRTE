"""External Mac file storage using BiomeRTE's shared worker and Pi file operations."""
import errno
import hashlib
import json
import os
from pathlib import Path
import plistlib
import signal
import socket
import sqlite3
import subprocess
import sys
import tarfile
import time
import uuid
from volumes import BASE,MOUNT,VAULT,WORKSPACE,SACRED,prepare,mounted
from backup import HEALTH,entries

HERE=Path(__file__).resolve().parent
TERMINAL=Path.home()/'.local/share/biome-mac-terminal'
sys.path[:0]=[str(HERE.parent/'pi-storage'),str(TERMINAL),str(TERMINAL/'runtime')]
import storage
from workspace_db import namespace, WorkspaceError
from usage import file_usage
import mac_provider as gateway
NAMESPACE='Shared project namespace: 1–63 lowercase ASCII letters, digits, periods or hyphens, beginning with a letter or digit. Create it with storage.namespace.create:1 first.'
DURABILITY=f'{WORKSPACE/(1024**3):g} GiB Mac workspace, unreplicated and unavailable when the Mac is offline. Paths are relative to the required namespace. '
SACRED_GUIDE='Read-only Mac backup of the authoritative 2 GiB Pi volume. Pulls every five minutes while both hosts are available. Local restore works without the Pi controller.'
EXTRA={
    'create':('storage.namespace.create',{'namespace':'str'},'Create a workspace namespace. Existing namespaces are returned unchanged.'),
    'remove':('storage.namespace.remove',{'namespace':'str'},'Remove an empty namespace with no outstanding handles.'),
    'capacity':('storage.workspace.capacity',{},'Read reserved workspace bytes, usable filesystem bytes, free bytes and durability.'),
    'replica':('storage.sacred.status',{},'Read last successful backup, source identity, freshness, retained generations and recovery instructions.')}
def good(value):return {'ok':True,'result':value}
def bad(code):return {'ok':False,'error':code}

def journal_headroom_low():
    fs=os.statvfs(MOUNT)
    return fs.f_bavail*fs.f_frsize < 16*1024**2

def operation(op,a):
    try:return file_operation(op,a)
    except OSError as exc:
        if exc.errno in (errno.ENOSPC,errno.EDQUOT):return bad('NO_SPACE')
        raise
    except sqlite3.OperationalError as exc:
        if 'database or disk is full' in str(exc):return bad('NO_SPACE')
        raise

def file_operation(op,a):
    if op=='replica':
        if not VAULT.is_file():return bad('VAULT_OFFLINE')
        h=json.loads(HEALTH.read_text()) if HEALTH.is_file() else {'state':'awaiting_first_copy'}
        if h.get('state')=='current' and time.time()-h.get('last_success',0)>660:h['state']='stale'
        with tarfile.open(VAULT,'r:') as ar:history=entries(ar)
        return good(dict(h,reserved_bytes=SACRED,writable=False,retained=[{k:g[k] for k in
                         ('id','time','sha256','size','volume')} for g in history],
                         recovery=str(BASE/'current/providers/mac-storage/backup.py')+' restore NEW_DATABASE [--generation ID]'))
    if not mounted():return bad('WORKSPACE_OFFLINE')
    if op=='capacity':
        fs=os.statvfs(MOUNT)
        return good(dict(reserved_bytes=WORKSPACE,usable_bytes=fs.f_blocks*fs.f_frsize,free_bytes=fs.f_bavail*fs.f_frsize,
                         tier='volatile_workspace',replicated=False,namespace_required=True))
    if op in ('s3_endpoint', 's3_presign'):
        from workspace_s3_config import capability
        return capability(op, a)
    ns=a.get('namespace')
    try:
        with namespace(ns, create=op=='create', remove=op=='remove') as db:
            if op in ('create','remove'):
                return good(dict(namespace=ns))
            if (op in ('write','mkdir') or (op=='open' and a.get('mode','')[:1] in ('a','x'))) and journal_headroom_low():
                return bad('NO_SPACE')
            return storage.dispatch(db,op,a)
    except WorkspaceError as exc:
        return bad(str(exc))

def definitions():
    for op,(fields,description) in storage.OPERATIONS.items():
        guide=file_usage(op)
        guide['before']=DURABILITY+guide['before'].replace('Release this contract lease before acquiring another file contract on the same resource. ','')
        guide['parameters']=dict(guide['parameters'],namespace=NAMESPACE)
        for k,v in guide['parameters'].items():guide['parameters'][k]=v.replace('storage.file.open:1','storage.file.open:2').replace('inside the shared volume','inside the selected namespace')
        guide['example_inputs']=dict(guide['example_inputs'],namespace='project-demo')
        yield op,'storage.file.'+op,2,dict(fields,namespace='str'),description,guide
    if (BASE/'s3.json').is_file():
        from workspace_s3_config import definitions as s3_definitions
        yield from s3_definitions()
    for op,(name,fields,description) in EXTRA.items():
        guide={'before':SACRED_GUIDE if op=='replica' else DURABILITY,'parameters':{'namespace':NAMESPACE} if fields else {},
               'example_inputs':{'namespace':'project-demo'} if fields else {},'read_result':'Check result.ok, then read result.result. '+description}
        yield op,name,1,fields,description,guide

class Remote:
    realm='site'
    def __init__(self):
        terminal=json.loads((TERMINAL/'identity/node.json').read_text())['node']
        self.site=json.loads((TERMINAL/'terminal-manifest.json').read_text())['site']
        self.node=hashlib.sha256(('biomerte/mac/storage/v1/'+terminal).encode()).hexdigest()
        self.suffix=terminal[:20]
    def call(self,name,args,rid=None):return gateway.invoke_provider(name,args,rid,self.realm,self.node)

def register_definition(remote, definition):
    from biomerte.worker import unavailable_transport
    request_id = uuid.uuid4().hex
    delay = 2
    while True:
        try:
            return remote.call('cap.define', definition, request_id)
        except (ConnectionError, TimeoutError, RuntimeError) as error:
            if not isinstance(error, (ConnectionError, TimeoutError)) and not unavailable_transport(error):
                raise
            print('Registration paused for', definition['name'], file=sys.stderr, flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 20)

def serve():
    from biomerte.worker import Worker,ActionPool
    remote=Remote()
    prepare()
    offers=[]
    for op,name,version,fields,description,guide in definitions():
        try:
            register_definition(remote, dict(name=name, version=version, inputs=fields,
                                             outputs=storage.OUTPUTS, description=description, usage=guide))
        except RuntimeError as error:
            if not name.startswith('storage.s3.') or 'Contract outside machine provider grant' not in str(error):
                raise
            print('S3 registration awaits scoped enrollment:', name, file=sys.stderr, flush=True)
            continue
        replica=op=='replica'
        config=dict(tier='sacred_replica' if replica else 'volatile_workspace',reserved_bytes=SACRED if replica else WORKSPACE,
                    namespace_required=not replica,replicated=replica,read_only=replica,host=socket.gethostname())
        offers.append(dict(contract=name+':'+str(version),resource=('sacred.mac.' if replica else 'workspace.mac.')+remote.suffix,
                           service='sacred-replica' if replica else 'workspace-storage',capacity=4 if replica else 16,usage=guide,
                           configuration=config,argv=[sys.executable,str(HERE/'provider.py'),'execute',op]))
    worker=Worker(str(BASE/'worker.sqlite'),remote,offers,120);pool=ActionPool(worker,20)
    stop=False
    def stopped(*unused):
        nonlocal stop
        stop=True
    signal.signal(signal.SIGTERM,stopped)
    states={}
    from workspace_s3_config import available as s3_available
    has_s3=any(o['contract'].startswith('storage.s3.') for o in offers)
    try:
        while not stop:
            try:
                s3_ready = has_s3 and s3_available()
                for o in offers:
                    state='ready' if (VAULT.exists() if o['service']=='sacred-replica' else mounted()) else 'offline'
                    if o['contract'].startswith('storage.s3.') and not s3_ready:
                        state='offline'
                    if states.get(o['contract'])!=state:
                        remote.call('cap.offer',dict({k:v for k,v in o.items() if k!='argv'},provider=remote.node,state=state))
                        states[o['contract']]=state
                count=worker.once(pool)
                time.sleep(.3 if count else 2)
            except Exception as e:
                print('Worker retry:',str(e)[:300],file=sys.stderr,flush=True);time.sleep(4)
    finally:
        pool.executor.shutdown(wait=True)
        for o in offers:remote.call('cap.offer',dict({k:v for k,v in o.items() if k!='argv'},provider=remote.node,state='offline'))
        worker.db.close()

def install():
    # Use the login domain also used by the Mac Docker provider.
    target='gui/'+str(os.getuid())
    for suffix,argv,policy in [('replica',[str(HERE/'backup.py'),'sync'],dict(StartInterval=300)),
                              ('storage',[str(HERE/'provider.py'),'serve'],dict(KeepAlive=True,ThrottleInterval=20))]:
        label='org.biomerte.mac-'+suffix
        job=target+'/'+label
        path=Path.home()/'Library/LaunchAgents'/(label+'.plist');path.parent.mkdir(parents=True,exist_ok=True)
        spec=dict(policy,Label=label,ProgramArguments=[sys.executable]+argv,WorkingDirectory=str(BASE),
                  RunAtLoad=True,Umask=0o077,StandardOutPath=str(BASE/(suffix+'.log')),StandardErrorPath=str(BASE/(suffix+'-error.log')),
                  EnvironmentVariables=dict(HOME=str(Path.home()),PATH='/usr/bin:/bin:/usr/sbin:/sbin',PYTHONUNBUFFERED='1'))
        if subprocess.run(['/bin/launchctl','print',job],capture_output=True).returncode==0:
            subprocess.run(['/bin/launchctl','bootout',job],check=True)
        tmp=path.with_suffix('.tmp');tmp.write_bytes(plistlib.dumps(spec));os.replace(tmp,path)
        subprocess.run(['/bin/launchctl','enable',job],check=True)
        for i in range(31):
            p=subprocess.run(['/bin/launchctl','bootstrap',target,str(path)],capture_output=True)
            if not p.returncode:break
            if p.returncode!=5 or i==30:raise RuntimeError(p.stderr.decode())
            time.sleep(1)
        print(label,flush=True)

if __name__=='__main__':
    os.umask(0o077)
    if sys.argv[1]=='execute':print(json.dumps(operation(sys.argv[2],json.load(sys.stdin)['inputs'])))
    elif sys.argv[1]=='serve':serve()
    elif sys.argv[1]=='install':install()
