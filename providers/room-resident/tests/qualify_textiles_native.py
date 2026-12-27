"""Drive a separate native World with the enrolled contact rig and no autonomous brain."""
import time, json, math, os, statistics, subprocess, sys, tempfile, uuid
from pathlib import Path
import world, textiles, resident_interface, sensenova_manual

def qualify(fabricate=False,learn=False,needle_only=False,single=False,wear=False):
    if wear:
        if single or learn or needle_only:raise ValueError('Run the cut-to-wear fixture separately')
        fabricate=True
    if single:
        if learn or needle_only:raise ValueError("A single layer cannot qualify a stitch")
        fabricate=True
    if needle_only: fabricate=learn=True
    if not os.getenv('PORTRAIT_PACK'):raise RuntimeError('Set PORTRAIT_PACK to the enrolled local portrait.gz')
    root=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        w=world.World(str(Path(tmp)/'room.db'),now=100,silk=True)
        s=w.s
        s.update(x=1.235,z=.92,yaw=0.,outfit='Ivory',paused=True,pauseTime=100)
        if fabricate:
            s.update(x=1.715,z=2.04,yaw=math.pi)
            textiles.supply(s,dict(kind='table'))
            textiles.supply(s,dict(kind='scissors'))
            textiles.supply(s,dict(kind='needle',center=[1.71,.82,1.744]))
            textiles.supply(s,dict(kind='panel',width=.075,length=.145,center=[1.64,.855,1.54],quantity=1 if single else 2))
        else:textiles.supply(s,dict(kind='kit'))
        driver=subprocess.Popen(['node','tests/room-fabric-driver.mjs'],cwd=root,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        started=time.monotonic();now=100.;costs=[];profiles=[];timings=[];observed=set();references=[]
        joints={}
        def step(interval=.072):
            nonlocal now
            now+=interval
            w.tick(now)
            state=w.snapshot(now,room_only=True)
            sense=learn and state['actionId'] and state.get('target')=='needle-3'
            driver.stdin.write(json.dumps(dict(wall=now,state=state,sense=bool(sense)))+'\n');driver.stdin.flush()
            row=json.loads(driver.stdout.readline())
            joints.update(row['joints'])
            costs.append(row['textileMs'])
            if row['profile']:profiles.append(row['profile'])
            if row['q']:import room_fabric;room_fabric.receive(w,row['q'])
            if row['tx']:
                assert textiles.receive(w,row['tx'])
            if sense:
                timings.append(row['timing'])
                import articulation
                assert articulation.receive(w,row['motion'],now,state['clock'])
                measured=w.articulation_observation
                assert 'textileContact' in measured
                for hit in measured['tactile'].get('contacts',[]):
                    if hit['kind'] in ('textile','sewing-tool'):
                        observed.add((hit['kind'],hit['status'],hit['surface']))
        def issue(action,target,**params):
            selected=dict(action=action,target=target,**params)
            key=uuid.uuid4().hex
            sensenova_manual.write(w,dict(id=key,selected=selected,command=action,status='dispatching',before=sensenova_manual.facts(w,now)))
            w.begin(resident_interface.decode({'operation':selected}),now,manual_room_command=key)
            activity=s['activity']
            deadline=now+activity['duration']+1.5
            # A training pair uses the next frame's phase. Sample the
            # onset twice to observe the first 10% of even a short squeeze.
            if learn:
                step(.036)
                step(.036)
            while s['activity'] and now<deadline:step()
            assert not s['activity'],'No physical receipt'
            receipt=activity.get('fabricReceipt',{})
            if learn and action=='operate_tool' and target=='needle-3' and receipt.get('ok'):
                references.append(activity['id'])
            print(action,target,receipt,flush=True)
            return receipt.get('ok',False)
        try:
            for _ in range(10):step()
            if fabricate:
                # Qualification fixture only. Every manipulation passes through
                # command validation, native IK, the solver and effect receipts.
                y=s['textiles']['tools'][0]['p'][1]
                if not single:
                    assert issue('take_textile','needle-3',hand='right')
                    assert issue('move_textile','needle-3',destination=[1.60,y+.013,1.568])
                    assert issue('operate_tool','needle-3',pressure=1.)
                    if wear:
                        # Clear the puncture before trying to lift a sewn
                        # article. Leaving the shaft on the joined point
                        # loads the specimen against a fixed tool collider.
                        assert issue('move_textile','needle-3',destination=[1.60,y+.055,1.568])
                        assert issue('move_textile','needle-3',destination=[1.71,y+.05,1.744])
                    assert issue('release_textile','needle-3')
                if not needle_only:
                    assert issue('take_textile','scissors-2',hand='right')
                    assert issue('move_textile','scissors-2',destination=[1.53,y+.09,1.56])
                    pts=s['textiles']['pieces'][0]['p']
                    aim=[min(p[0] for p in pts)-.047,y+.011,sum(p[2] for p in pts)/len(pts)-.009]
                    assert issue('move_textile','scissors-2',destination=aim)
                    assert issue('operate_tool','scissors-2',pressure=1.)
                    if wear:
                        assert issue('move_textile','scissors-2',destination=[aim[0],y+.08,aim[2]])
                        assert issue('move_textile','scissors-2',destination=[1.48,y+.06,1.72])
                    assert issue('release_textile','scissors-2')
                stock=s['textiles']
                assert bool(stock['seams']) == (not single)
                cut=any(e['kind']=='cut' for e in stock['events'])
                assert cut == (not needle_only), 'Unexpected cutting outcome'
                if wear:
                    # A test of a two-layer clothing tag. Pick the actual top
                    # layer at the stitch and target the observed torso.
                    assert len(stock['pieces'])==4 and len(stock['seams'])==1
                    assert not any(e['kind']=='integration rejected' for e in stock['events'])
                    print('Cut inventory',len(stock['pieces']),len(stock['seams']),sum(m['mass'] for m in stock['pieces']),flush=True)
                    with w.db:w.persist()
                    restored=world.World(str(Path(tmp)/'room.db'),now=now+1,silk=True)
                    try:assert restored.s['textiles']==stock
                    finally:restored.db.close()
                    print('Cut reload verified',flush=True)
                    seam=stock['seams'][0]
                    ref=max((seam['a'],seam['b']),key=lambda b:textiles.point(textiles.lookup(stock['pieces'],b['id']),b['uv'])[1])
                    key=ref['id']
                    x,y,z=joints['Spine']
                    textiles.supply(s,dict(kind='fit',id=key,anchoring=True))
                    assert issue('take_textile',key,point=ref['uv'],hand='right')
                    # Lift the seam clear of both fresh cut edges before
                    # translating the two-layer assembly across the table.
                    px,py,pz=s['textiles']['holds']['right']['at']
                    assert issue('move_textile',key,destination=[px,py+.075,pz])
                    assert issue('move_textile',key,destination=[x+.04,y+.04,z-.14])
                    # Only this test chooses a fitting goal. Body posture can
                    # change during the move, so remeasure the *same* point
                    # relative to the moving torso before trying to attach.
                    def fit_error():
                        stock=s['textiles']
                        held=stock['holds']['right']
                        assert held['id']==key
                        at=textiles.point(textiles.lookup(stock['pieces'],key),held['uv'])
                        vector=[b-a for a,b in zip(at,joints['Spine'])]
                        print('Measured fit',math.hypot(*vector),'vector',vector,
                              'pad error',math.dist(held['at'],at),flush=True)
                        return at,vector
                    for _ in range(3):
                        at,delta=fit_error()
                        r=math.hypot(*delta)
                        if r<=.185:break
                        # Aim just above the existing 155 mm skin capsule.
                        goal=[a+d*(1-.18/r) for a,d in zip(at,delta)]
                        assert issue('move_textile',key,destination=goal)
                    assert issue('wear_textile',key,joint='Spine')
                    assert issue('release_textile',key)
                    for _ in range(10):step()
                    stock=s['textiles']
                    article=textiles.wardrobe(stock)[key]
                    print('Worn tag',key,article['worn'],article['pieces'],flush=True)
                    assert article['worn'] and len(article['pieces'])==2 and not stock['holds']
                    piece=textiles.lookup(stock['pieces'],key)
                    anchor=piece['anchor']
                    assert anchor['joint']=='Spine'
                    v=anchor['offset']
                    c,t=math.cos(s['yaw']),math.sin(s['yaw'])
                    goal=[a+b for a,b in zip(joints['Spine'],[v[0]*c+v[2]*t,v[1],v[2]*c-v[0]*t])]
                    miss=math.dist(textiles.point(piece,anchor['uv']),goal)
                    print('Post-release fastener displacement (mm)',1000*miss,flush=True)
                    assert miss<.01 and not any(e['kind']=='integration rejected' for e in stock['events'])
                    assert all(math.isfinite(x) for m in stock['pieces'] for p in m['p'] for x in p)
                if learn:
                    import native_motion_learning as learning, native_motion_evidence as evidence
                    for key in ('tactileMs','articulationMs'):
                        samples=sorted(t[key] for t in timings)
                        print(key,len(samples),'median/p95',round(statistics.median(samples),3),round(samples[int(.95*len(samples))],3),flush=True)
                    print('Measured tool and cloth probes',sorted(observed),flush=True)
                    rows=evidence.examples(w,references)[0]
                    print('Measured samples',len(rows['samples']),rows['outcome']['status'],flush=True)
                    pairs=learning._trajectory(rows)
                    print('Observed pairs',len(pairs),'phase',pairs[0]['phase'],pairs[-1]['phase'],flush=True)
                    assert rows['outcome']['status']=='verified'
                    fit=learning.train(w,'Test contact',references)
                    print('Motion fit',fit['status'],fit.get('bodyStatus'),fit.get('directStatus'),flush=True)
                    assert fit.get('name') and observed
                with w.db:w.persist()
                other=world.World(str(Path(tmp)/'room.db'),now=now+1,silk=True)
                try:
                    assert other.s['textiles']==stock
                    if learn:
                        skill=other.s['motorSkills'][fit['name']]
                        assert skill['version']==fit['version']
                        print('Restored model',fit['name'],skill['version'],list(skill['nets']),flush=True)
                finally:other.db.close()
                print('Restored',len(stock['pieces']),'pieces,',len(stock['seams']),'joins,',
                      sum(len(m['faces']) for m in stock['pieces']),'triangles')
                return
            p=s['textiles']['pieces'][0]
            taken=issue('take_textile',p['id'],point=[.06,.04],hand='right')
            if taken:
                x,y,z=s['textiles']['holds']['right']['at']
                assert issue('move_textile',p['id'],destination=[x,y+.045,z-.02])
                assert issue('release_textile',p['id'])
            if not s['textiles']['holds']:
                assert issue('take_textile','scissors-3',hand='right')
                assert not issue('operate_tool','scissors-3',pressure=1.)
                assert issue('release_textile','scissors-3')
            print('Measured frames',len(costs),'textile wall ms median/p95',round(statistics.median(costs),2),round(sorted(costs)[int(.95*len(costs))],2),flush=True)
            for metric in profiles[0]:
                series=sorted(v[metric] for v in profiles if metric in v)
                print(metric,round(statistics.median(series),3),round(series[int(.95*len(series))],3))
            assert taken,'No enrolled material grip, inspect the measured gaps above'
        finally:
            driver.stdin.close();driver.wait(timeout=20);w.db.close()
            def quantiles(values):
                samples=sorted(values)
                if not samples:return None
                return [round(samples[math.ceil(len(samples)*p)-1],8) for p in (.5,.95,.99,1)]
            info=dict(wall_s=time.monotonic()-started,frames=len(costs),updates=len(profiles),
                      simulated_s=sum(v['steps']-v.get('rejected',0) for v in profiles)/45,
                      quantiles='p50 p95 p99 max',update_ms=quantiles(costs),
                      stages={k:quantiles(row[k] for row in profiles if k in row)
                              for k in sorted(set().union(*(v.keys() for v in profiles)))},
                      totals={k:sum(v[k] for v in profiles if k in v)
                              if any(k in v for v in profiles) else None for k in
                              ('steps','rejected','substeps','retries','iterationRetries','checked','unresolvedJ')},
                      tactile_ms=quantiles(row['tactileMs'] for row in timings))
            print('TEXTILE_RESULT',json.dumps(info),flush=True)
if __name__=='__main__':
    qualify('--fabricate' in sys.argv or '--learn' in sys.argv,
            '--learn' in sys.argv,'--needle-only' in sys.argv,'--single' in sys.argv,'--wear' in sys.argv)
