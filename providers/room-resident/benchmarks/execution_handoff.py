"""Isolated enrolled qualification for a two-way migration and abrupt loss.

Use a private, disposable journal. Never issue a stop to a rental, primary
model, live Room service or production renderer. Fail on unavailable hardware.
"""
import argparse
from pathlib import Path
import json
import tempfile
import time

from benchmarks.execution_replay import enrolled, physical_seed, stage
from execution_authority import ExecutionAuthority, Fenced
from execution_director import Director
from execution_gateway import ViewGateway
from execution_service import discover
import execution_host as host
import execution_placement as placement
import server
import vast_compute


def require(proof,reason):
    if not proof:
        raise RuntimeError(reason)


def advance(ch,timeout):
    end = time.monotonic()+timeout
    initial = ch.call('status')['materialClock'].get('acceptedSteps')
    require(type(initial) is int,'no actual quilt receipt')
    while time.monotonic()<end:
        if ch.failure:
            raise ch.failure
        state = ch.call('status')
        count = state['materialClock'].get('acceptedSteps')
        if type(count) is int and count>initial and state['sequence']>ch.loaded['sequence']:
            snapshot = ch.authority.restore(ch.host_id,ch.epoch)
            receipt = host.unpack(snapshot['snapshot'])['state']['quiltSurface']['materialClock']
            if receipt['acceptedSteps']>initial:
                return receipt['acceptedSteps']-initial
        time.sleep(.75)
    raise TimeoutError('no new durable accepted interval')


def qualify(d,candidate,timeout,emit=print,*,catalog=None):
    a = d.authority
    gateway = ViewGateway(a)
    previous = None
    with gateway.listen():
        for leg,target in [('origin',None),('outbound',candidate),('return',None),
                           ('loss',candidate),('recovery',None)]:
            start = time.monotonic()
            before = a.status()
            failure = channel = None
            try:
                with d.run(target,timeout=timeout,physical_catalog=catalog if target else None) as channel:
                    gateway.bind(channel)
                    require(all(channel.loaded[k]==before[k] for k in channel.loaded),'wrong recovery point')
                    if previous:
                        require(channel.epoch>previous.epoch and not previous.current(),'previous epoch live')
                        require(not a.admit(previous.host_id,previous.epoch,'delayed',10**9,10**9),
                                'late frame accepted')
                        try:
                            previous.submit('expired-'+leg,dict(kind='message',text='late'),'retired',1)
                        except Fenced:
                            pass
                        else:
                            raise RuntimeError('late input admitted')
                    loaded_ms = (time.monotonic()-start)*1000
                    delta = advance(channel,timeout)
                    if target and catalog:
                        require(channel.call('status')['solver']['deviceIntervals']>0,'No CUDA interval')
                    drain_start=time.monotonic()
                    if leg=='loss':
                        # Terminate only the dedicated, nonce-scoped auxiliary
                        # command. No drain or final sync. Guard reaps its tree.
                        channel.endpoint.proc.terminate()
                        require(channel.done.wait(65) and channel.failure,'failure undetected')
                    else:
                        channel.drain(timeout)
            except Exception as exc:
                if leg!='loss' or not channel or exc is not channel.failure:
                    raise
                failure = type(exc).__name__
            while a.status()['active']:
                time.sleep(.2)
            drain_ms=(time.monotonic()-drain_start)*1000
            final = a.status()
            require(final['sequence']>before['sequence'] and final['clock']>=before['clock'],
                    'clock regression or no durable progress')
            emit(json.dumps(dict(leg=leg,epoch=channel.epoch,loaded=channel.loaded,load_ms=loaded_ms,drain_ms=drain_ms,
                                 end=final,accepted_delta_at_least=delta,detected=failure,
                                 duration_ms=(time.monotonic()-start)*1000,unresolved=len(a.unresolved()))))
            previous = channel


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data',type=Path,default=server.DEFAULT)
    parser.add_argument('--timeout',type=int,default=600)
    opts = parser.parse_args()
    settings = vast_compute.Settings(opts.data)
    errors = []
    catalog = opts.data/'vast-compute'/'textile-session-runtime'
    candidates = discover(settings,catalog,errors)
    require(candidates,'No suitable existing primary. '+str(errors))
    view,model = enrolled(opts.data)
    with stage() as (root,files,source), tempfile.TemporaryDirectory() as tmp, \
            ExecutionAuthority(Path(tmp)/'control.db') as a:
        origin = physical_seed(view,source,Path(tmp))
        a.seed(origin,clock=host.unpack(origin)['state']['clock'])
        d = Director(a,source,model=model,settings=settings,files=files,root=root)
        from execution_cuda import prepare
        prepare(settings,root,catalog,candidates[0])
        qualify(d,candidates[0],opts.timeout,catalog=catalog)


if __name__=='__main__':
    main()
