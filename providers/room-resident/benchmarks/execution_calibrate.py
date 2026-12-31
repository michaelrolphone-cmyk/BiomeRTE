"""Publish a private placement record only after paired enrolled trials and recovery.

Run against the enrolled origin before the first cutover. This command never
creates a primary, changes the live World, or promotes a benchmark snapshot.
"""
import argparse
import dataclasses
import json
import os
from pathlib import Path
import tempfile

from benchmarks.execution_handoff import qualify, require
from benchmarks.execution_replay import enrolled, physical_seed, replay, scenarios, stage
from benchmarks.execution_trial import stats
from execution_authority import ExecutionAuthority
from execution_director import Director
from execution_service import discover
import execution_host as host
import execution_placement as placement
import rental_cpu
import server
import vast_compute


def measured(rows, source, origin, workload, candidate=None, migration_ms=0):
    """Use accepted time, changed views and validated primary answers only."""
    require(rows,'Empty calibration')
    for r in rows:
        require(r.get('ready') and r.get('handoff') and not r.get('error') and
                r.get('source_sha256')==source and r.get('scene_sha256')==origin,
                'Incomplete replay or different enrolled origin')
        require(r.get('command')=='admitted' and r.get('effect_ok') is True and
                r.get('action_outcomes')==1,'Missing successful physical interaction')
        receipt = r.get('primary_validation') or {}
        require(receipt.get('ok') is True and receipt.get('validated_answers')==1 and receipt.get('body_aligned') and
                receipt.get('tactile_aligned') and r.get('primary_samples')==1,
                'Missing aligned tactile, body, eye or primary receipt')
        require(all(stats([r.get(k)])['maximum'] and r[k]>0 for k in
                    ('accepted_sim_s','wall_s','first_frame_ms','input_ms','primary_p95_ms','sensory_ms'))
                and type(r.get('distinct_frames')) is int and r['distinct_frames']>0,
                'No measured sustained progress or fresh view')
        if candidate:
            solver = r.get('solver') or {}
            proof = r.get('hardware') or {}
            require(solver.get('deviceIntervals',0)>0 and solver.get('cpuFallbacks')==0
                    and placement.hardware_verified(r['renderer'],proof,candidate.device)
                    and proof.get('source_sha256')==source,'Unverified CUDA or renderer')
    return placement.Trial(source,workload,candidate.key if candidate else 'local',
            sum(r['wall_s'] for r in rows),sum(r['accepted_sim_s'] for r in rows),
            sum(r['distinct_frames'] for r in rows),max(r['first_frame_ms'] for r in rows),
            max(r['input_ms'] for r in rows),max(r['sensory_ms'] for r in rows),migration_ms,
            stats(r['primary_p95_ms'] for r in rows)['p95'],True,
            rows[-1]['renderer'],rows[-1].get('hardware') or {})


def migration_cost(legs):
    require([r['leg'] for r in legs]==['origin','outbound','return','loss','recovery'],
            'Missing handoff leg')
    for i,row in enumerate(legs):
        require(row['accepted_delta_at_least']>0 and row['unresolved']==0 and
                row['end']['sequence']>row['loaded']['sequence'] and
                row['end']['clock']>=row['loaded']['clock'],'Uncommitted migration')
        if i:
            prev=legs[i-1]
            require(all(row['loaded'][k]==prev['end'][k] for k in ('sequence','clock','sha256'))
                    and row['epoch']>prev['epoch'],'Discontinuous restore')
    require(legs[3]['detected'],'Missing loss detection')
    return sum(legs[i]['drain_ms']+legs[i+1]['load_ms'] for i in (0,1))


def publish(path, record):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent,mode='w',delete=False) as f:
        try:
            json.dump(record,f,allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name,path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=server.DEFAULT)
    parser.add_argument('--seconds',type=float,required=True,help='Sustained wall seconds per interaction')
    parser.add_argument('--horizon',type=float,required=True,help='Expected usable wall seconds')
    parser.add_argument('--timeout',type=float,default=600)
    opts=parser.parse_args()
    settings=vast_compute.Settings(opts.data)
    catalog=opts.data/'vast-compute'/'textile-session-runtime'
    errors=[]
    candidates=discover(settings,catalog,errors)
    require(candidates,'No suitable running primary. '+str(errors))
    candidate=candidates[0]
    from execution_cuda import prepare
    from resident_nova import ready_provider
    require(ready_provider(opts.data),'No serving primary')
    view,model=enrolled(opts.data)
    with stage() as (root,files,source), tempfile.TemporaryDirectory() as tmp, \
            ExecutionAuthority(Path(tmp)/'qualification.db') as a:
        prepare(settings,root,catalog,candidate)
        origin=physical_seed(view,source,Path(tmp))
        digest=host.digest(origin)
        actions={k:scenarios(view)[k] for k in ('quilt','garment')}
        require(all(actions.values()),'Both enrolled interactions required')
        workload=rental_cpu.identity([digest,actions,opts.seconds])
        paired=[[],[]]
        for name,decision in actions.items():
            for i,target in enumerate((None,candidate)):
                arm='remote' if target else 'local'
                row=replay(view,model,settings,source,files,root,origin,decision,arm,
                           opts.seconds,candidate=target,physical_catalog=catalog,
                           drain_timeout=opts.timeout,verify_primary=True)
                print(json.dumps(dict(arm=arm,workload=name,**{k:row.get(k) for k in (
                    'accepted_updates_per_second','distinct_frames','wire_bytes','checkpoint_bytes',
                    'sensory_ms','primary_p95_ms','effect_ok','input_ms','error')})),flush=True)
                measured([row],source,digest,workload,target)
                paired[i].append(row)
        a.seed(origin,clock=host.unpack(origin)['state']['clock'])
        d=Director(a,source,model=model,settings=settings,files=files,root=root)
        legs=[]
        qualify(d,candidate,opts.timeout,lambda s:legs.append(json.loads(s)),catalog=catalog)
        local=measured(paired[0],source,digest,workload)
        remote=measured(paired[1],source,digest,workload,candidate,migration_cost(legs))
        require(placement.choose(local,[(candidate,remote)],horizon_s=opts.horizon),
                'No end-to-end win after handoff and primary costs')
        publish(opts.data/'execution'/'trials.json',dict(horizon_s=opts.horizon,
                local=dataclasses.asdict(local),remote={candidate.key:dataclasses.asdict(remote)},
                legs=legs,portrait=view['portraitDigest'],outfit=view['outfit'],
                bundle=json.loads((catalog/'release.json').read_bytes())['bundle']))
        print('Paired placement record saved')


if __name__=='__main__':
    main()
