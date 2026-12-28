# Neutral exact interval-plan transport qualification, existing rental only.
import array,base64,json,os,pathlib,resource,subprocess,sys,time
ROOT=pathlib.Path(__file__).resolve().parents[1]
from textile_session import Coordinator,Channel
from textile_session_placement import Placement
import vast_compute as vast,rental_cpu as cpu
def cpums():
    r=resource.getrusage(resource.RUSAGE_SELF);c=resource.getrusage(resource.RUSAGE_CHILDREN)
    return 1000*(r.ru_utime+r.ru_stime+c.ru_utime+c.ru_stime)
catalog=pathlib.Path(sys.argv[1]);data=pathlib.Path(sys.argv[2]);count=int(sys.argv[3]) if len(sys.argv)>3 else 12
release=json.loads((catalog/'release.json').read_text())
placement=Placement(vast.Settings(data),ROOT,catalog,memory_bytes=release['memory_bytes'],pids=release['pids'],timeout=release['transport_timeout_s'])
assert placement.exact
hosts=cpu.inventory(placement.settings);assert hosts
host=hosts[0]
placement._stage(host);assert host.key in placement.prepared
start=time.perf_counter();startcpu=cpums()
raw=json.loads(subprocess.check_output(['node',str(ROOT/'benchmarks/textile_session_fixture.mjs'),str(count),'direct']))
direct=dict(wallMs=(time.perf_counter()-start)*1000,cpuMs=cpums()-startcpu,computeMs=sum(x['computeMs'] for x in raw['baseline']))
def run(remote,batch):
    calls=[]
    def factory(epoch):
        c=(placement.remote if remote else placement.local)(epoch);original=c.call
        def call(q):calls.append(q['kind']);return original(q)
        c.call=call;return c
    start=time.perf_counter()
    c=Coordinator(raw['asset'],placement.kernel,factory,factory if remote else None,body_frame='fold-body-0',checkpoint_frames=45,remote_only=remote)
    init=(time.perf_counter()-start)*1000;calls.clear()
    start=time.perf_counter();owner=time.process_time()
    try:
        if batch:
            b=c.advance_batch(raw['inputs'],geometry=True);assert b['rejected'] is None
            rows=[x['receipt'] for x in b['frames']]
        else:rows=[c.advance(x,geometry=i==count-1) for i,x in enumerate(raw['inputs'])]
        elapsed=(time.perf_counter()-start)*1000;owner=(time.process_time()-owner)*1000
        stats=[x for x in c.stats if x['kind'] in ('frame','batch')]
        frames=[{k:x[k] for k in ('seq','stateHash','report','sensory','handles','seams','acceptedSeconds')} for x in rows]
        result=dict(mode='remote' if remote else 'local',batch=batch,intervals=len(rows),roundTrips=len(calls),calls=calls.copy(),initMs=init,wallMs=elapsed,ownerCpuMs=owner,computeMs=sum(x['computeMs'] for x in stats),bytesOut=sum(x['bytesOut'] for x in stats),bytesIn=sum(x['bytesIn'] for x in stats),frames=frames,geometry=rows[-1]['geometry'][0]['xyzF64LE'])
        assert len(rows)==count and len(calls)==(2 if batch else 2*count)
        return result
    finally:c.close()
runs=[]
for remote in (False,True):
    # Never restore WAN-per-frame traffic to construct the baseline.
    # The local oracle checks serial equivalence. On the rental compare two
    # independent batch owners, both with a verified prefix and group ack.
    serial=run(remote,remote);batch=run(remote,True)
    assert serial['frames']==batch['frames'] and serial['geometry']==batch['geometry'],('same-host numeric custody differs',remote)
    runs.extend([serial,batch])
a=array.array('d',base64.b64decode(runs[0]['geometry']));b=array.array('d',base64.b64decode(runs[2]['geometry']))
error=max(abs(x-y) for x,y in zip(a,b))
assert error<1e-8
for row in runs:del row['geometry']
print(json.dumps(dict(kernel=placement.kernel,bundle=placement.bundle,host=host.row['id'],acceptedSeconds=count*raw['dt'],direct=direct,maxCrossHostCoordinateErrorM=error,runs=runs)))
