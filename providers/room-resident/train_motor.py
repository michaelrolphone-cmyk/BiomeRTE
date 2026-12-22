"""Train initial dance policies privately on the enrolled (executable) Room rig.

Usage: python3 train_motor.py /path/to/data/models/portrait.gz /path/to/data/motor-seed.json
Stop if the output exists. No live state, messages, practice credit or camera access.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import appearance
import performance
from world import World


def perform(w, proc, label):
    t = w.s['time']+1
    w.style(dict(action='dance',target=label),t)
    m = w.s['activity']['motor']
    t += m['offset']+.01
    predictions = observations = 0
    while t<w.s['activity']['start']+m['offset']+m['seconds']:
        w.tick(t)
        pose = appearance.geometry(w,t)
        predictions += int(pose['motor']['inferred'])
        proc.stdin.write(json.dumps(pose,allow_nan=False)+'\n')
        proc.stdin.flush()
        if not appearance.receive(w,json.loads(proc.stdout.readline()),t):
            raise RuntimeError('Unconfirmed rig measurement')
        observations += 1
        t += .18
    w.tick(t+10)
    result = w.s['lastPractice']
    print(label,result['status'],predictions,observations,result['score'],flush=True)
    return predictions,observations,result


def train(pack,output):
    digest = hashlib.sha256(pack.read_bytes()).hexdigest()
    w = World(':memory:',now=0,silk=True)
    seed = {}
    cmd = ['node',str(Path(__file__).with_name('appearance_rig.mjs')),str(pack.resolve()),digest]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as proc:
        if not json.loads(proc.stdout.readline())['ready']:
            raise RuntimeError('Rig unavailable')
        for label in performance.DANCES:
            _,_,first = perform(w,proc,label)
            if not first['version']:
                continue
            count,total,test = perform(w,proc,label)
            if count!=total or test['score']>first['score']*1.15+.03:
                continue
            # Publish only weights that have themselves driven the whole test.
            skill = w.s['motorSkills'][first['name']]
            seed[first['name']] = dict(net=skill['anchor']['body'],cost=test['score'])
    w.db.close()
    if not seed:
        raise RuntimeError('No policies qualified')
    with output.open('x') as f:
        json.dump(dict(rig=digest,skills=seed),f,allow_nan=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pack',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    train(args.pack,args.output)
