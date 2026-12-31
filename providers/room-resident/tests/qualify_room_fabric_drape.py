import os,sys,subprocess,json,math,tempfile
from pathlib import Path
import world,room_fabric as cloth
root=Path(__file__).resolve().parents[1]
def run():
 with tempfile.TemporaryDirectory() as tmp:
  w=world.World(str(Path(tmp)/'fixture.db'),100,silk=True)
  s=w.s;x,z,yaw=world.places(s)['bed'];s.update(x=x,z=z,yaw=yaw,posture='lying',outfit='Ivory',paused=True,pauseTime=100.)
  # Isolate gravity/contact from the separate enrolled grip trial by restoring
  # a raised material surface, like a frame frozen just before release.
  surface=[round(v+(780 if i%3==1 else 0)) for i,v in enumerate(cloth.material_coordinates(s))]
  s['quiltSurface']=dict(cols=cloth.COLS,rows=cloth.ROWS,positions=surface,previous=surface,seq=1,contacts={},grip=None,operationId='',revision=s['roomRevision'])
  p=subprocess.Popen([os.getenv('NODE','node'),str(root/'tests/room-fabric-driver.mjs')],cwd=root,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,bufsize=1)
  try:
   garment=0;body=0
   for i in range(55):
    stamp=100+i*.075;state=w.snapshot(stamp,room_only=True);p.stdin.write(json.dumps(dict(state=state,wall=stamp))+'\n');p.stdin.flush()
    obs=json.loads(p.stdout.readline());packet=obs['q']
    if packet:
     assert cloth.receive(w,packet);garment=max(garment,packet['contacts'].get('clothing',0));body=max(body,packet['contacts'].get('resident',0))
   print(json.dumps(dict(peakGarmentContacts=garment,peakBodyContacts=body,ended=cloth.observe(s)['contactNodes'],pose=obs['joints'],enrolled=bool(os.getenv('PORTRAIT_PACK')))))
   assert garment>0 and body>0,'surface must rest on the real clothed rig'
  finally:p.stdin.close();p.wait(timeout=20);w.db.close()
if __name__=='__main__':run()
