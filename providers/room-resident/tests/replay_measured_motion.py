"""Offline analysis of one operation. Opens the private database read-only.

Use an offline SQLite backup including WAL contents. No live World, actions,
local model prompts, renderer service, or write to a resident database.
"""
import argparse
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import zlib

HERE=Path(__file__).resolve().parent


def read(db,operation):
    def unpack(blob):return json.loads(zlib.decompress(blob))
    with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True) as d:
        d.execute('pragma query_only=ON')
        samples=[unpack(row[0]) for row in d.execute(
            'SELECT body FROM native_motion_samples WHERE operation=? ORDER BY clock,progress',(operation,))]
        receipt=d.execute('SELECT body FROM native_motion_outcomes WHERE operation=?',(operation,)).fetchone()
        if not samples or not receipt:raise ValueError('No retained completed native trajectory')
        before={}
        if d.execute("SELECT 1 FROM sqlite_master WHERE name='native_motion_boundaries'").fetchone():
            row=d.execute("SELECT body FROM native_motion_boundaries WHERE operation=? AND stage='before'",(operation,)).fetchone()
            if row:before=unpack(row[0])
    return samples,unpack(receipt[0]),before


def summary(rows,outcome):
    def xyz(k):return [r['positions'][k] for r in rows]
    def span(a,b):
        m=[math.dist(p,q) for p,q in zip(xyz(a),xyz(b))]
        return [min(m),max(m)]
    samples=[]
    for row in rows:
        h=row.get('tactile',{}).get('hands',{}).get('right',{})
        pads={p['region'].split('.')[0]:p for p in h.get('probes',[]) if p.get('tip') and p.get('region')}
        item=dict(progress=row['progress'],clock=row['clock'],
                  **{k:row['positions'][k] for k in ['Pelvis','HandR','HandL','FootR','FootL']})
        if {'Thumb','Finger0'}<=pads.keys():
            a,b=pads['Thumb'],pads['Finger0']
            item.update(rightGapM=math.dist(a['probeCenter'],b['probeCenter']),
                        rightRadiiM=[a['radiusM'],b['radiusM']])
        samples.append(item)
    return dict(status=outcome['status'],error=outcome.get('error'),trajectory=samples,
                jointLengthRangeM={a+s:span(a+s,b+s) for s in 'LR' for a,b in
                [('UpperArm','Forearm'),('Forearm','Hand'),('Thigh','Shin'),('Shin','Foot')]},
                maxGapSeconds=max((b['clock']-a['clock'] for a,b in zip(rows,rows[1:])),default=None))


def run(rows,source,mode,surface=None):
    frame=[{k:r[k] for k in ('clock','positions','objects','tactile') if k in r} for r in rows]
    raw=json.dumps(dict(mode=mode,samples=frame,quiltSurface=surface),allow_nan=False)
    p=subprocess.run([os.getenv('NODE','node'),str(HERE/'replay_measured_sweep.mjs'),str(source)],
                     input=raw,text=True,stdout=subprocess.PIPE,check=True)
    return json.loads(p.stdout)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database',type=Path)
    parser.add_argument('operation')
    parser.add_argument('--source',type=Path,default=HERE.parent)
    parser.add_argument('--mode',choices=('retain','rewind','rebase'))
    args=parser.parse_args()
    rows,outcome,before=read(args.database,args.operation)
    result=summary(rows,outcome)
    surface=before.get('state',{}).get('quiltSurface')
    result.update(command=before.get('command'),initialMesh='measured' if surface else 'authored reference only')
    if args.mode:
        result['scope']='Controlled no-grip collision replay. Missing frames, return pose and garment geometry are not observations.'
        result['solver']=run(rows,args.source,args.mode,surface)
    print(json.dumps(result,indent=2))
