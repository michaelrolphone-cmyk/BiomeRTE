"""Run the real enrolled rig through a neutral missed grip; no operational state."""
import json,os,subprocess,tempfile,math,uuid
from pathlib import Path
import resident_interface as interface
import world,room_fabric as cloth,sensenova_manual as nova,sensenova_episode as episode
root=Path(__file__).resolve().parents[1]
def run():
 with tempfile.TemporaryDirectory() as tmp:
  w=world.World(Path(tmp)/"room.db",100,portrait=True,silk=True);s=w.s
  x,z,yaw=world.places(s)["bed"];s.update(x=x,z=z,yaw=yaw,posture="lying",paused=True,pauseTime=100.)
  p=subprocess.Popen([os.getenv("NODE","node"),str(root/"tests/room-fabric-driver.mjs")],cwd=root,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,bufsize=1)
  now=100.
  def frame():
   nonlocal now
   now+=.08;w.tick(now);state=w.snapshot(now,room_only=True)
   p.stdin.write(json.dumps(dict(state=state,wall=now))+"\n");p.stdin.flush()
   data=json.loads(p.stdout.readline());q=data["q"]
   if q:assert cloth.receive(w,q)
   return data
  try:
   for _ in range(30):frame()
   g=cloth.observe(s)["armGeometry"];assert g["current"] and len(g["arms"])==2
   # Choose a point at the greatest measured shoulder distance solely to
   # test the physical miss path; this is never used by production selection.
   q=s["quiltSurface"];a=g["arms"]["right"]["shoulder"];xyz=q["positions"]
   node=max(range(cloth.COLS*cloth.ROWS),key=lambda i:math.dist(a,[v/1000 for v in xyz[3*i:3*i+3]]))
   uv=[node%cloth.COLS/(cloth.COLS-1),node//cloth.COLS/(cloth.ROWS-1)]
   key=uuid.uuid4().hex;selected=dict(action="grasp_fabric",target="quilt",point=uv,hand="right")
   nova.write(w,dict(id=key,selected=selected,command="Neutral physical contact measurement",status="dispatching",before=nova.facts(w,now)))
   uid=w.begin(interface.decode({'operation':selected}),now,manual_room_command=key)
   while s["activity"]:frame()
   receipt=nova.read(w,key);d=receipt["outcome"]["fabricContact"]
   assert receipt["status"]=="operation-failed" and receipt["operationId"]==uid and not s.get("fabricHold")
   assert d["closest"]["padToClothMm"]>22 and d["closest"]["padMeasurement"]
   assert d["last"]["contactTest"]=="cloth-outside-opposing-pads" and d["last"]["shoulderToClothMm"]>d["last"]["measuredArmPathMm"]
   print(json.dumps(dict(enrolled=bool(os.getenv("PORTRAIT_PACK")),point=uv,native=uid,outcome=receipt["status"],diagnostic=d)),flush=True)
  finally:p.stdin.close();p.wait(timeout=20);w.db.close()
if __name__=="__main__":run()
