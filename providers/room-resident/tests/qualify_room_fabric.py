"""Run explicitly on an isolated World and real enrolled rig, no operational action or network."""
import json,os,subprocess,tempfile,math,sys,uuid
import sensenova_manual as nova, resident_interface as interface
from pathlib import Path
import world,room_fabric as cloth
root=Path(__file__).resolve().parents[1]
def run():
 with tempfile.TemporaryDirectory() as tmp:
  w=world.World(str(Path(tmp)/'room.db'),now=100,silk=True);s=w.s
  s.update(x=-.72,z=-.95,yaw=-math.pi/2,outfit='Ivory',paused=True,pauseTime=100)
  p=subprocess.Popen([os.environ.get('NODE','node'),str(root/'tests/room-fabric-driver.mjs')],cwd=root,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,bufsize=1)
  now=100.
  def step(dt=.09):
    nonlocal now
    now+=dt;w.tick(now);state=w.snapshot(now,room_only=True)
    p.stdin.write(json.dumps(dict(state=state,wall=now))+'\n');p.stdin.flush()
    line=p.stdout.readline()
    if not line:raise RuntimeError('renderer exited '+str(p.poll()))
    data=json.loads(line);q=data['q']
    if q:cloth.receive(w,q)
    return state,data
  try:
    for i in range(12):state,seen=step()
    assert s.get('quiltSurface');edge=[.922,.439]
    def issue(action,**params):
      selected=dict(action=action,target='quilt',**params);key=uuid.uuid4().hex
      nova.write(w,dict(id=key,selected=selected,command=action,status='dispatching',before=nova.facts(w,now)))
      uid=w.begin(interface.decode({'operation':selected}),now,manual_room_command=key)
      a=s['activity'];d=a['duration'];facts=[]
      while s['activity'] and now<a['start']+d+1.25:
        frame,obs=step()
        if (obs['q'] or {}).get('outcome'):facts.append(obs['q']['outcome'])
      obs=cloth.observe(s)
      assert nova.read(w,key)['status']=='operation-complete' and s['paused'],(nova.read(w,key)['status'],s['lastOutcome'])
      print(json.dumps(dict(action=action,native=uid,frames=round(d/.09),held=obs['held'],contacts=obs['contactNodes'],receipt=s.get('lastOutcome'),feedback=facts[-3:])),flush=True)
      if not(s['activity'] is None and s['lastOutcome']['ok']):
        data=seen if not obs else locals().get('frame',{})
        raise AssertionError(str((action,params,s.get('last'),a.get('fabricReceipt'),a.get('fabricOperation'),data.get('grip'),s.get('fabricHold'))))
    issue('grasp_fabric',point=edge,hand='right')
    start=cloth.surface_point(s,edge);goal=[start[0]+.025,start[1]+.18,start[2]-.06]
    issue('move_fabric',destination=goal);final=cloth.surface_point(s,edge)
    assert math.dist(start,final)>.10 and math.dist(final,goal)<.09,(start,goal,final)
    issue('release_fabric');before=cloth.surface_point(s,edge)
    for i in range(22):step()
    released=cloth.surface_point(s,edge)
    print(json.dumps(dict(displaced_m=math.dist(start,final),released_drop_m=final[1]-released[1],enrolled=bool(os.getenv('PORTRAIT_PACK')))),flush=True)
    assert not s.get('fabricHold')
  finally:p.stdin.close();p.wait(timeout=15);w.db.close()
if __name__=='__main__':run()
