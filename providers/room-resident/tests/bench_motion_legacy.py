"""Audit a pre-catalog Room snapshot without initializing World on its database.

Only the numerical catalog is migrated, entirely in memory. No actions, server
or inference workers are started. Output excludes labels, captions and IDs.
"""
import argparse
from collections import Counter
from contextlib import closing
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import statistics
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import articulation
import motor_catalog as catalog
import motor_net as nn


def audit(path):
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri()+'?mode=ro',uri=True)) as source:
        source.execute('PRAGMA query_only=ON')
        state=json.loads(source.execute('SELECT data FROM state WHERE id=1').fetchone()[0])
        if state.get('_motorCatalog') or not isinstance(state.get('motorSkills'),dict):
            raise ValueError('Expected an existing pre-catalog snapshot')
        legacy=state.pop('motorSkills')
        stage=dict(silk=state.get('silk',False),lipRig=state.get('lipRig',False),
                   motorSkills=deepcopy(legacy))
        if state.get('motionRig'):stage['motionRig']=state['motionRig']
        del state
    plans=Counter()
    bodies=set()
    errors=[]
    with closing(sqlite3.connect(':memory:')) as db:
        t=time.monotonic()
        with db:
            book=catalog.attach(db,stage,defer_empty=False)
            saved=catalog.state_for_storage(db,stage)
        imported=(time.monotonic()-t)*1000
        saved=json.loads(json.dumps(saved))
        book=catalog.attach(db,saved)
        if len(legacy)!=len(book):raise ValueError('Different catalog size after reload')
        for key,prior in legacy.items():
            current=book[key]
            if catalog.canonical(prior)!=catalog.canonical(current):
                raise ValueError('Non-identical migration')
            if not prior.get('observed'):continue
            if key.startswith('dance '):
                try:
                    plan=articulation.policy_plan(saved,key[6:],visual=True)
                except ValueError:
                    plans['unavailable']+=1
                else:
                    plans['body' if plan['body'] else 'detail']+=1
            net=(prior.get('nets') or {}).get('body')
            if not net or net.get('size')!=nn.POSE:continue
            bodies.add(hashlib.sha256(net['weights'].encode()).digest())
            for i in range(21):
                pose=nn.predict(net,i/20,[0.]*nn.SENSORS)
                if pose!=nn.predict(current['nets']['body'],i/20,[0.]*nn.SENSORS):
                    raise ValueError('Decoder output changed during migration')
                errors.extend(abs(1-math.hypot(*pose[j:j+4])) for j in range(0,4*nn.BONES,4))
    observed=[v for v in legacy.values() if v.get('observed')]
    return dict(retained=len(legacy),observed=len(observed),distinctBodyWeights=len(bodies),
                zeroRunObserved=sum(v.get('runs',0)==0 for v in observed),
                availablePlans=dict(plans),importMs=imported,
                neutralNormDeviationMean=statistics.mean(errors) if errors else None,
                neutralNormDeviationMax=max(errors,default=None))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot',type=Path)
    print(json.dumps(audit(parser.parse_args().snapshot),indent=2))
