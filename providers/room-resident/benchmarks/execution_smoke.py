"""Three separate renderers, a graceful handoff and an ungraceful loss.

No live service, model pack, supervisor, rental or resident data is needed.
The default launches a sandboxed browser. To test a disposable Linux container
pass --isolated-software and set CHROME to its test Chromium executable.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from benchmarks.execution_replay import physical_seed, stage
from benchmarks.execution_trial import record
from execution_authority import ExecutionAuthority, Fenced
from execution_director import Director
from execution_observations import read_eye, ObservationUnavailable


def check(value, message):
    if not value:
        raise RuntimeError(message)


def observe(channel):
    grant = channel.observation_grant()
    end = time.monotonic()+30
    while time.monotonic()<end:
        meta = channel.call('measurements')['sensors'].get('eye')
        if not meta or meta['pending']:
            time.sleep(.1)
            continue
        req = dict(epoch=channel.epoch,minSequence=meta['sequence'],notBefore=meta['capturedAt'],
                   maxAge=6,**{k:meta[k] for k in ('stream','version','bodyFrame','stateHash')})
        try:
            _,jpeg,counts = read_eye(grant,{'host':'local'},req,lambda *args:True,
                                      lambda host, epoch:channel.current())
        except ObservationUnavailable:
            time.sleep(.1)
            continue
        check(counts['route']=='local' and jpeg.startswith(b'\xff\xd8'),'eye route failed')
        return dict(sequence=meta['sequence'],jpeg_bytes=len(jpeg),route=counts['route'])
    raise TimeoutError('no fresh eye')


def run(software):
    with tempfile.TemporaryDirectory() as tmp, stage() as (_,files,source), \
            ExecutionAuthority(Path(tmp)/'journal') as authority:
        authority.seed(physical_seed({},source,Path(tmp)))
        d = Director(authority,source)
        def launch(i):
            if not software:
                return d.run(timeout=50)
            if sys.platform!='linux':
                raise ValueError('Isolated software run is Linux only')
            return d.run(browser_command=[os.environ['CHROME'],'--headless','--no-sandbox',
                    '--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader',
                    '--enable-unsafe-swiftshader','--user-data-dir='+tmp+'/browser-'+str(i)],timeout=50)

        result = dict(source_sha256=source,enrolled=False,location='local',epochs=[])
        start = time.monotonic()
        with launch(1) as first:
            result['epochs'].append(first.epoch)
            result['boot_ms'] = (time.monotonic()-start)*1000
            result['eye'] = observe(first)
            record1 = record(first.url,first.config['key'],first.epoch,9,first_timeout=25)
            check(record1['ready'] and record1['first_frame_ms'] is not None,'no owner stream')
            result['stream'] = {k:record1[k] for k in ('first_frame_ms','wall_s','delivered_frames',
                'distinct_payloads','input_ms','control_ack_ms','stream_mbps','frame_encode_ms','device')}
            first.drain(40)
            first_head = authority.status()
        result['drain_sequence'] = first_head['sequence']
        try:
            with launch(2) as second:
                result['epochs'].append(second.epoch)
                check(not first.current(),'old channel still current')
                check(second.call('status')['sequence']>=first_head['sequence'],'lost drain')
                second.submit('message',dict(kind='message',text='test'),'smoke',1)
                deadline = time.monotonic()+35
                while time.monotonic()<deadline and authority.command('message')['state']!='settled':
                    time.sleep(.1)
                check(authority.command('message')['state']=='settled','no durable input')
                # Lose the host without a drain request. Only the private
                # instance owned by this test can receive this command.
                second.call('stop',{})
                check(second.done.wait(15) and second.failure,'failed to detect loss')
        except (OSError,RuntimeError) as exc:
            if second.failure is not exc:
                raise
            result['loss_detected'] = type(exc).__name__
        lost = authority.status()
        check(lost['sequence']>first_head['sequence'],'no newer recovery point')
        result['recovered_from_sequence'] = lost['sequence']
        with launch(3) as third:
            result['epochs'].append(third.epoch)
            check(not authority.admit('local',second.epoch,'eye',99999,99999),'stale eye admitted')
            try:
                second.submit('late',dict(kind='message',text='stale'),'smoke',2)
            except Fenced:
                result['stale_rejected'] = True
            else:
                raise RuntimeError('retired channel accepted an input')
            check(authority.command('message')['state']=='settled','outcome lost')
            third.drain(40)
            check(not any(e.get('id')=='message' for e in third.events),'duplicate command')
        final = authority.status()
        check(final['sequence']>lost['sequence'] and final['clock']>=lost['clock'],'no continuation')
        result['final_sequence'] = final['sequence']
        return result


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--isolated-software',action='store_true')
    print(json.dumps(run(parser.parse_args().isolated_software),indent=2))
