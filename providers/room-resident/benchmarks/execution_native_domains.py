'''Actual hosted loopback route with existing renderer candidate/endpoint fixtures.

No live Room, rental, user data, or new physics implementation is involved.
'''
import argparse, contextlib, json, os, pathlib, subprocess, tempfile
from unittest.mock import patch
from execution_authority import ExecutionAuthority
from execution_director import Channel,local,Director
import execution_host as host
ROOT=pathlib.Path(__file__).resolve().parents[1]

def run(catalog,exclusive=False):
    opener,device,memory=Director(None,"neutral",root=ROOT).local_physics(local_physical_catalog=catalog,device="portable")
    assert opener and device=="portable" and memory
    with contextlib.ExitStack() as stack:
        tmp=pathlib.Path(stack.enter_context(tempfile.TemporaryDirectory()))
        authority=stack.enter_context(ExecutionAuthority(tmp/'mac'))
        w=host.World(tmp/'origin')
        try:authority.seed(host.seed(w.s,source='neutral-native-domains'))
        finally:w.db.close()
        epoch=authority.acquire('test',ttl=110)
        cfg=dict(host_id='test',key='x'*36,view_key='y'*36,sense_key='z'*36,source='neutral-native-domains')
        stack.enter_context(patch.object(host.Room,'launch'))
        stack.enter_context(patch.object(host.server,'owner_page',return_value=b'neutral'))
        url,r=stack.enter_context(local(cfg,epoch,physical_opener=opener,
                                      physical_device=device,physical_memory=memory))
        r.local_physical.exclusive_device=exclusive
        cfg['local_url']=url
        ch=Channel(url,cfg,epoch,authority);ch.pulse(110)
        ch.call('start',authority.restore('test',epoch)['snapshot'])
        r.sample(True)
        # These are the neutral JS fixture's exact observed owner fields,
        # not fabricated live observations. The genuine route still checks
        # current sample, busy state, grant, and renderer authentication.
        r.current.update(roomRevision='neutral-room',physicalEpoch='neutral-epoch',actionId='actual-neutral-step')
        history=[]
        original=r.numerical
        def numerical(q,size):
            reply=original(q,size)
            domain=q.get('domain','wardrobe')
            receipt=reply.get('receipt') or {}
            history.append(dict(domain=domain,kind=q['kind'],session=q.get('session'),
                fresh='asset' in q,mode=reply['mode'],accepted=reply.get('accepted'),
                acceptedSeconds=receipt.get('acceptedSeconds'),numerical=receipt.get('localNumerical'),
                timing=(r.local_physical.latest or {}).get('timing')))
            return reply
        r.numerical=numerical
        # Only authentication string is changed to this disposable renderer
        # grant. Run exact existing renderer client source, same route body.
        env=dict(os.environ,LOCAL_PHYSICAL_FIXTURE=url+'/api/textile-local-physical',
                 LOCAL_PHYSICAL_AUTH=r.keys['renderer'])
        results={}
        for script in ('device-local-browser.mjs','device-local-room.mjs'):
            ch.pulse(110)
            result=subprocess.run(['node',str(ROOT/'benchmarks'/script)],cwd=ROOT,env=env,
                                  capture_output=True,text=True,timeout=180)
            if result.returncode:raise RuntimeError(result.stderr+'\n'+json.dumps(history))
            results[script]=json.loads(result.stdout)
        status=ch.call('status')
        assert set(status['solverDomains'])=={'wardrobe','room','cross'}
        assert status['solver']['portableIntervals']>0 and status['solver']['contacts']>0
        assert status['solver']['declined']>0 and not status['solver']['cpuFallbacks']
        summary=dict(exclusiveDevice=exclusive,results={k:{x:v.get(x) for x in ('geometryError','historyError','previousError','commits','rejectedCommits','accepted','rejected','nativeWallMs','cpuWallMs')} for k,v in results.items()},
                     history=history,solver=status['solver'],domains=status['solverDomains'])
    summary['retired']=all(d.session is None for d in r.local_physical.domains.values())
    return summary

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--catalog',required=True,type=pathlib.Path);p.add_argument('--exclusive-device',action='store_true')
    a=p.parse_args();print(json.dumps(run(a.catalog,a.exclusive_device),allow_nan=False))
