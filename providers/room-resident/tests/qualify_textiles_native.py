"""Drive a separate native World with the enrolled contact rig and no autonomous brain."""
import json, os, statistics, subprocess, tempfile, time, uuid
from pathlib import Path
import world, textiles, resident_interface, sensenova_manual

def qualify():
    if not os.getenv('PORTRAIT_PACK'):raise RuntimeError('Set PORTRAIT_PACK to the enrolled local portrait.gz')
    root=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        w=world.World(str(Path(tmp)/'room.db'),now=100,silk=True)
        s=w.s
        s.update(x=1.235,z=1.00,yaw=0.,outfit='Ivory',paused=True,pauseTime=100)
        textiles.supply(s,dict(kind='kit'))
        driver=subprocess.Popen(['node','tests/room-fabric-driver.mjs'],cwd=root,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        now=100.;costs=[];readings=[]
        def step():
            nonlocal now
            now+=.072
            w.tick(now)
            state=w.snapshot(now,room_only=True)
            driver.stdin.write(json.dumps(dict(wall=now,state=state))+'\n');driver.stdin.flush()
            row=json.loads(driver.stdout.readline())
            costs.append(row['textileMs'])
            if row['q']:import room_fabric;room_fabric.receive(w,row['q'])
            if row['tx']:
                assert textiles.receive(w,row['tx'])
                readings.append(row['tx']['state'].get('observation'))
        def issue(action,target,**params):
            selected=dict(action=action,target=target,**params)
            key=uuid.uuid4().hex
            sensenova_manual.write(w,dict(id=key,selected=selected,command=action,status='dispatching',before=sensenova_manual.facts(w,now)))
            w.begin(resident_interface.decode({'operation':selected}),now,manual_room_command=key)
            activity=s['activity']
            deadline=now+activity['duration']+1.5
            while s['activity'] and now<deadline:step()
            assert not s['activity'],'No physical receipt'
            receipt=activity.get('fabricReceipt',{})
            print(action,target,receipt,flush=True)
            return receipt.get('ok',False)
        try:
            for _ in range(10):step()
            p=s['textiles']['pieces'][0]
            taken=issue('take_textile',p['id'],point=[.06,.04],hand='right')
            if taken:
                x,y,z=s['textiles']['holds']['right']['at']
                issue('move_textile',p['id'],destination=[x,y+.045,z-.02])
                issue('release_textile',p['id'])
            if not s['textiles']['holds']:
                if issue('take_textile','scissors-3',hand='right'):
                    issue('operate_tool','scissors-3',pressure=1.)
                    issue('release_textile','scissors-3')
            print('Measured frames',len(costs),'textile wall ms median/p95',round(statistics.median(costs),2),round(sorted(costs)[int(.95*len(costs))],2),flush=True)
            assert taken,'No enrolled material grip, inspect the measured gaps above'
        finally:
            driver.stdin.close();driver.wait(timeout=20);w.db.close()
if __name__=='__main__':qualify()
