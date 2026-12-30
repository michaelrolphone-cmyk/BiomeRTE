"""Isolated cold then warm owner shutters. Run with --panel or a saved --source and --models."""
import argparse
import contextlib
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
import camera_roll as roll
import capture_proof
import capture_refinement as scenes
import owner_capture_warm as warm
import studio
import view_capture as views


def run(args,data):
    db=sqlite3.connect(data/'benchmark.db')
    db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)')
    roll.init(db)
    views.init(db)
    scenes.init(db)
    if args.panel:
        raw=subprocess.check_output(['node',str(HERE/'capture-panel.mjs')])
    else:
        raw=args.source.read_bytes()
        if raw.startswith(b'\x1f\x8b'):raw=gzip.decompress(raw)
    doc=json.loads(raw)
    if doc['state'].get('portraitDigest'):
        models=studio.capture_models(args.models,doc['state']['portraitDigest'])
        (data/'models').mkdir()
        shutil.copyfile(models/'portrait.gz',data/'models'/'portrait.gz')
    world=SimpleNamespace(db=db,lock=threading.RLock(),s={'roomRevision':doc['state']['roomRevision'],
                         'physicalEpoch':doc['state'].get('physicalEpoch')})
    source=scenes.save_retained(world,data,gzip.compress(raw))
    stop=threading.Event()
    with warm.WarmOwnerRenderer(data,stop) as renderer:
        for i in range(args.shots):
            changed=args.panel and i==2
            if changed:
                # Deliberately change pose while retaining identical time to
                # distinguish the enrollment cache from the solved exposure.
                doc['requestId']='e'*32
                doc['physical']['payload']['body']['pose'][0]=.019
                source=scenes.save_retained(world,data,gzip.compress(json.dumps(doc).encode()))
            key=f'{i+1:032x}'
            camera=doc['camera']
            view={**camera,'aspect':args.width/args.height,'matrix':camera['matrix'].copy()}
            view['matrix'][12]+=i*.012
            shot=dict(id=key,sourceId=source['id'],sourceClock=source['clock'],lens=camera['lens'],
                      width=args.width,height=args.height,view=view)
            start=time.perf_counter()
            with db:views.request(db,shot,retained_required=True)
            if not views.prepare_source(world,data,key,stop,warm=renderer):
                raise AssertionError(views.status(db,key))
            prepared=time.perf_counter()
            with db:
                row=studio.claim(world)
                plan=json.loads(row['recipe'])
                plan['samples']=args.samples
                db.execute('UPDATE renders SET recipe=? WHERE id=?',(json.dumps(plan),key))
                row=db.execute('SELECT * FROM renders WHERE id=?',(key,)).fetchone()
            studio.develop(world,data,row,stop)
            elapsed=time.perf_counter()-start
            final=db.execute('SELECT * FROM renders WHERE id=?',(key,)).fetchone()
            if final['status']!='ready':
                log=roll.gallery(data)/'.frames'/key/'render.log'
                if args.panel and log.exists():print(log.read_text(errors='replace')[-1600:],file=sys.stderr)
                raise AssertionError(final['error'])
            result=json.loads(final['recipe'])
            receipt=capture_proof.validate_result(result,allow_retained_still=True)
            frame=receipt['frames'][0]
            ref=result['capturePhysical']['frames'][0]
            bound=json.loads(scenes.read_snapshot(data,ref['digest']))
            master=roll.path(data,roll.describe(final)).read_bytes()
            assert receipt['requestId']==key==bound['requestId']
            assert source['clock']==frame['clock'] and source['capturedAt']==frame['capturedAt']
            assert bound['physical']==doc['physical'] and bound['camera']['matrix']==view['matrix']
            assert hashlib.sha256(master).hexdigest()==frame['sha256']
            assert hashlib.sha256(scenes.read_snapshot(data,source['digest'])).hexdigest()==source['digest']
            print(json.dumps(dict(panel=args.panel,shot=i,resolution=[args.width,args.height],samples=args.samples,
                 ms=round(elapsed*1000,2),preparationMs=round(1000*(prepared-start),2),setup=result['retainedPreparation'],
                 clock=frame['clock'],status=receipt['status'],refinementMs=frame['refinementMs'],reused=frame['reused'],
                 geometrySha256=frame['geometrySha256'],sha256=frame['sha256'],rayMs=frame['renderMs'],
                 stages=frame.get('rayStages'),faces=frame['material'].get('authoredFaces'),
                 acceptedFaces=frame['material'].get('acceptedFaces'),verified=True)),flush=True)
            if args.panel:
                assert frame['status']=='resolved' and frame['reused']==(i>0 and not changed)
                if changed:assert result['retainedPreparation']['mount']=='rig'
    db.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    choice=parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--source',type=Path,help='Canonical retained exposure JSON or JSON.gz')
    choice.add_argument('--panel',action='store_true',help='Neutral test rig only')
    parser.add_argument('--models',type=Path)
    parser.add_argument('--width',type=int,default=624)
    parser.add_argument('--height',type=int,default=1024)
    parser.add_argument('--samples',type=int,default=8)
    parser.add_argument('--shots',type=int,default=2)
    args=parser.parse_args()
    if not args.panel and not args.models:parser.error('Specify --models with --source')
    if min(args.width,args.height,args.samples,args.shots)<1:parser.error('Use positive dimensions, samples and shots')
    with contextlib.ExitStack() as stack:
        if args.panel:
            original=warm.WarmFeed.static
            code=(HERE/'capture-panel.mjs').read_bytes().replace(b"../web/",b"/")
            def panel(self,root,name):
                if name in ('body.js','bedroom.js'):return self.reply(200,code,'text/javascript')
                return original(self,root,name)
            stack.enter_context(patch.object(warm.WarmFeed,'static',panel))
        folder=stack.enter_context(tempfile.TemporaryDirectory(prefix='owner-replay-'))
        run(args,Path(folder))
