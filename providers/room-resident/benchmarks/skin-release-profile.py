"""Compare identical moving-surface impacts under strict endpoint acceptance.

Use --baseline-source for the unmodified provider checkout for the control.
The JS driver, strict audit, time step and inputs are shared between runs.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests'))
from test_native_spatial_retry import measure


def build(folder,exe):
    source=folder/'native/textile_gpu'
    subprocess.run(['c++','-O3','-std=c++17','-pthread','-ffp-contract=off',source/'solver.cpp','-o',exe],check=True)
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(source.iterdir()) if p.suffix in ('.cpp','.hpp')}


def summary(report):
    # Each fresh chart has one initial impact, then release. Include all
    # rejected warm wall time. The two sides can have different horizons.
    cold=[s['frames'][0] for s in report['sequences']]
    warm=[r for s in report['sequences'] for r in s['frames'][1:]]
    wall=sum(r['elapsedMs'] for r in warm)
    count=sum(r['accepted'] for r in warm)
    return dict(impactMs=[r['elapsedMs'] for r in cold],warmWallMs=wall,warmAttempts=len(warm),
                warmAccepted=count,msPerAccepted=wall/count if count else None,
                acceptedPerS=count*1000/wall,simulatedSPerS=count*report['dt']*1000/wall)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-source',type=Path,required=True)
    args=parser.parse_args()
    os.environ.update(TEXTILE_NATIVE_HOST_PROFILE='1',ROOM_SKIN_THREADS='1')
    results=dict(scope='Portable CPU, 32 sewn faces. Impact is cold. A rejected release stops that sequence.',
                 platform=platform.platform(),node=subprocess.check_output(['node','-v'],text=True).strip())
    with tempfile.TemporaryDirectory() as tmp:
        for label,path in [('baseline',args.baseline_source),('candidate',ROOT)]:
            exe=Path(tmp)/label
            inventory=build(path,exe)
            report,_=measure(exe,label=='candidate',False)
            for s in report['sequences']:
                for row in s['frames']:
                    assert row['host']['stages']['solve']['calls']>0
                    if row['accepted']:
                        assert row['raw']==0 and row['unresolvedJ']==0
            results[label]=dict(inventory=inventory,summary=summary(report),**report)
    for a,b in zip(results['baseline']['sequences'],results['candidate']['sequences']):
        assert a['frames'][0]['state']==b['frames'][0]['state']
    print(json.dumps(results,indent=2))
