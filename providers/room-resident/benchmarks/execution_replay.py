"""Isolated Room qualification. Read a single renderer state on the Mac.

An archive, model pack or physical fixture is never written into the report.
Use a disposable runtime for every architecture and every action.
"""
import argparse
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import execution_director as director
import execution_host as host
import execution_placement as placement
import performance
import server
import vast_compute
from benchmarks.execution_trial import record
from execution_authority import ExecutionAuthority
from world import World

ROOT = Path(__file__).resolve().parents[1]
PHYSICAL = set('''x z yaw distance posture phoneHeld closetOpen outfit makeup lamp energy room
roomRevision clock portrait silk lipRig hair objects ringLight hairSet faceChannels expression
expressionStrength makeupStrokes makeupLayers outfitPatternVersion wardrobeFitScales quiltSurface
textiles physicalEpoch physicalStop nativeBodyPose nativeBodyPosture jointAngles jointOffsets joints
pose releasedObjects fabricHold platform heldObject heldObjects objectHolds grip directArticulation
directExpression toolContact fabricOperation textileOperation'''.split())


def enrolled(data):
    client = http.client.HTTPConnection('127.0.0.1',18765,timeout=20)
    try:
        key = (data/'renderer.token').read_text().strip()
        client.request('GET','/api/state',headers={'Authorization':'Bearer '+key})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError('No live renderer state: '+str(response.status))
        view = json.loads(response.read())
    finally:
        client.close()
    if not (view.get('silk') and view.get('portraitDigest') and
            (view.get('quiltSurface') or {}).get('dynamics',{}).get('format')=='f64le-v1'):
        raise RuntimeError('No enrolled Float64 quilt. A new fixture is not equivalent.')
    if view.get('actionId') and view.get('action') not in ('wait','sleep'):
        raise RuntimeError('Active operation requires native drain. Cannot seed from mid-action pose.')
    for p in (data/'models').rglob('portrait.gz'):
        if host.digest(p.read_bytes())==view['portraitDigest']:
            return view,p
    raise RuntimeError('Enrolled pack differs')


def physical_seed(view,source,tmp):
    # A static comparison origin, never a replacement for a live handoff.
    # Do not send model logs, credentials, conversation, media or app state.
    w = World(tmp/'origin.sqlite',portrait=bool(view),silk=bool(view),
              lip_rig=bool(view.get('lipRig')),native_contact=True)
    try:
        s = dict(w.s)
        s.update({k:view[k] for k in PHYSICAL if k in view})
        if view:
            s['motionRig'] = view['portraitDigest']
        return host.seed(s,view.get('portraitDigest'),source)
    finally:
        w.db.close()


@contextlib.contextmanager
def stage():
    # Package only shipped sources and the exact prebuilt page. No node
    # downloader or host-specific esbuild executable on the destination.
    with tempfile.TemporaryDirectory(prefix='room-sources-') as tmp:
        root = Path(tmp)
        for path in [*ROOT.glob('*.py'),*ROOT.glob('*.cc'),ROOT/'movement.json',
                     ROOT/'quinn-default.json',ROOT/'android/text_input.py',ROOT/'android/interaction_proof.py',*ROOT.glob('web/*.json'),ROOT/'web/host_view.html']:
            dest = root/path.relative_to(ROOT)
            dest.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(path,dest)
        (root/'host_bundle.html').write_bytes(server.owner_page())
        files = sorted(str(p.relative_to(root)) for p in root.rglob('*') if p.is_file())
        yield root,files,placement.source_digest(root,files)


def scenarios(view):
    targets = performance.adjustments(view.get('outfit','rose'))
    return dict(idle=None,movement=dict(action='walk',target='vanity'),
                quilt=dict(action='grasp_fabric',target='quilt',point=[.5,.5],hand='right'),
                garment=dict(action='adjust',target=targets[0]) if targets else None)


def replay(view,model,settings,source,files,root,origin,decision,arm,seconds,
           *,candidate=None,browser=None,primary=None,present=None,drain_timeout=90,progress=None):
    start = time.perf_counter()
    result = dict(architecture=arm,scene_sha256=host.digest(origin),source_sha256=source)
    with tempfile.TemporaryDirectory() as tmp, ExecutionAuthority(Path(tmp)/'mac.db') as a:
        a.seed(origin,clock=host.unpack(origin)['state']['clock'])
        move = director.Director(a,source,model=model,settings=settings,files=files,root=root)
        with move.run(candidate,batch=arm=='batch',browser_command=browser) as channel:
            result['startup_ms'] = host.elapsed_ms(start)
            def submit():
                channel.submit('qualification',dict(decision=decision,actor='resident'),'qualification',1)
            result.update(record(channel.url,channel.config['key'],channel.epoch,seconds,
                          flow=submit if decision else None,endpoint=channel.endpoint,primary=primary,
                          present=present,first_timeout=max(45,seconds)))
            status = channel.call('status')
            result.update(batch=status['batch'],transfers=channel.transfers,renderer=status['device'],
                          last_metrics=status['metrics'],last_sequence=status['sequence'],
                          handoff=False,material_clock=status['materialClock'],busy=status['busy'])
            result['time_to_first_ms'] = (result['startup_ms']+result['first_frame_ms']
                                          if result.get('first_frame_ms') is not None else None)
            if progress:
                progress(dict(result))
            try:
                status = channel.drain(drain_timeout)
            except TimeoutError as error:
                # The trial journal is disposable. Never qualify a failed
                # drain, or lose already observed measurements to a timeout.
                channel.done.set()
                result.update(ready=False,limitation=str(error))
                return result
            result.update(handoff=True,handoff_clock=status['clock'],batch=status['batch'])
            snap = host.unpack(a.restore(channel.host_id,channel.epoch)['snapshot'])
            s = snap['state']
            result['position_digest'] = host.digest(host.pack([s[k] for k in ('x','z','yaw','distance')]))
            q = s.get('quiltSurface') or {}
            result['material_digest'] = host.digest(host.pack(q.get('dynamics')))
            result['material_accepted'] = q.get('mechanics',{}).get('accepted')
            result['last_metrics'] = status['metrics']
            if decision:
                command = a.command('qualification')
                result['command'] = (command.get('receipt') or {}).get('status') if command else None
                result['action_outcomes'] = sum(e['kind']=='outcome' for e in channel.events)
            if arm=='batch' and not status['batch'].get('remote'):
                result.update(ready=False,limitation='No verified remote batch. Local fallback excluded.')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data',type=Path,default=server.DEFAULT)
    parser.add_argument('--arms',nargs='+',choices=['local','batch','remote'],default=['local'])
    parser.add_argument('--workloads',nargs='+',choices=['idle','movement','quilt','garment'],default=['idle'])
    parser.add_argument('--seconds',type=float,default=20)
    parser.add_argument('--drain-timeout',type=float,default=90)
    parser.add_argument('--progress',action='store_true')
    parser.add_argument('--preview',action='store_true',help='Unenrolled local verification only')
    parser.add_argument('--compact',action='store_true')
    opts = parser.parse_args()
    if opts.preview and (opts.arms!=['local'] or opts.workloads!=['idle']):
        parser.error('Preview only supports the local smoke test')
    settings = vast_compute.Settings(opts.data) if not opts.preview else None
    view,model = enrolled(opts.data) if not opts.preview else ({},None)
    with stage() as (root,files,source), tempfile.TemporaryDirectory() as tmp:
        origin = physical_seed(view,source,Path(tmp))
        errors = []
        candidates = placement.available(settings,memory_bytes=4<<30,cpu=2,
                        primary_reserve_gpu_bytes=2<<30,gpu_bytes=2<<30,errors=errors) if 'remote' in opts.arms else []
        print(json.dumps(dict(source=source,origin=host.digest(origin),quilt=(view.get('quiltSurface') or {}).get('seq'),
                         preview=opts.preview,outfit=view.get('outfit'),eligible=len(candidates),errors=errors)),flush=True)
        for name in opts.workloads:
            for arm in opts.arms:
                if arm=='remote' and not candidates:
                    continue
                def report(sample):
                    keep = ('startup_ms','time_to_first_ms','renderer','last_metrics','accepted_steps',
                            'attempted_steps','distinct_payloads','wall_s','input_ms','stream_mbps',
                            'frame_encode_ms','sensory_ms','status_rtt_ms','batch','error','busy','last_sequence',
                            'first_presentation_process','presentation_process_frames','pose_age_ms',
                            'first_draw_ms','first_encode_ms','first_jpeg_bytes','first_pose_age_ms',
                            'control_ack_ms','frame_draw_ms','contact','client_cpu_s','client_peak_rss_bytes',
                            'source_resources','clock_delta_s','accepted_sim_s_per_wall_min','accepted_fps')
                    print(json.dumps(dict(arm=arm,workload=name,phase='before drain',
                              observations={k:sample.get(k) for k in keep}),allow_nan=False),flush=True)
                try:
                    row = replay(view,model,settings,source,files,root,origin,scenarios(view)[name],
                                 arm,opts.seconds,candidate=candidates[0] if arm=='remote' else None,
                                 drain_timeout=opts.drain_timeout,progress=report if opts.progress else None)
                except Exception as exc:
                    row = dict(error=type(exc).__name__,reason=str(exc)[:220],ready=False)
                if opts.compact:
                    row = {k:v for k,v in row.items() if k in ('error','reason','ready','renderer','time_to_first_ms',
                           'wall_s','handoff','startup_ms','accepted_steps','attempted_steps','accepted_fps','accepted_sim_s_per_wall_min',
                           'input_ms','command','action_outcomes','material_accepted','stream_mbps','distinct_payloads',
                           'sensory_ms','last_metrics','limitation','frame_encode_ms','status_rtt_ms')}
                print(json.dumps(dict(arm=arm,workload=name,result=row),allow_nan=False),flush=True)


if __name__=='__main__':
    main()
