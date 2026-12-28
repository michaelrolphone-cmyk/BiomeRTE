import io,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
import world as native
import sensenova_android as nova
import resident_phone
import room_fabric
from test_room_fabric import packet

class EmbodiedMixed(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.w=native.World(Path(self.tmp.name)/"room.sqlite",now=time.time(),portrait=True,silk=True)
        self.addCleanup(self.w.db.close);self.w.pause(True,time.time())
        self.w.device.attach("neutral-fixture")
        self.ui=dict(package="org.example.reader",device="play",physical=False,sensitive=False,blocked="",view="a"*64,surface="b"*64,
                     bridgeInstance="test",lastOperation=None,activeOperation=None,apps=["org.example.reader"],catalog=[],internet=True,
                     nodes=[dict(label="Search",clickable=True,x=200,y=300,bounds=[100,200,300,400])])
        b=io.BytesIO();Image.new("RGB",(32,32),"gray").save(b,format="JPEG");eye=b.getvalue()
        b=io.BytesIO();Image.new("RGB",(720,1280),"gray").save(b,format="JPEG")
        self.svc=SimpleNamespace(world=self.w,eye=eye,eye_revision=self.w.s["roomRevision"],eye_at=time.time(),
            epoch=0,screen=b.getvalue(),screen_view=self.ui["view"],screen_at=time.time(),
            sensenova_android_threads=set(),data=Path(self.tmp.name))
        stamp=time.time();self.w.handset(self.ui,stamp);self.svc.screen_at=stamp;nova.observe(self.svc,stamp,self.ui)
        self.index=0;self.previous=None
    def command(self,action,domain="room"):
        self.index+=1;key="%032x"%self.index
        self.svc.eye_revision=self.w.s["roomRevision"];self.svc.eye_at=time.time()
        stamp=time.time();self.w.handset(self.ui,stamp);self.svc.screen_view=self.ui['view'];self.svc.screen_at=stamp;nova.observe(self.svc,stamp,self.ui)
        row=dict(id=key,sessionId="f"*32,command="Rest comfortably and inspect a catalog",status="queued",executed=False,createdAt=time.time())
        if self.previous:row["continueFrom"]=self.previous
        with self.w.lock,self.w.db:nova.write(self.w,row)
        self.svc.sensenova_android_threads.add(key)
        def predict(payload):
            answers={}
            for k,q in payload["questions"].items():
                criteria=q.get("criteria",{})
                if q["type"]=="box":answers[k]={"box":{"left":.2,"top":.3,"right":.4,"bottom":.5}};continue
                if "Which real capability" in q["instructions"]:
                    self.assertEqual(set(payload["state"]["observedViews"]),{"room","android"})
                    prefix="Choose a native" if domain=="room" else "Choose an actual Android"
                elif domain=="android":
                    prefix="tap #"
                else:
                    self.assertEqual(set(payload["state"]["observedViews"]),{"room"})
                    prefix=action+":"
                answers[k]={"choice":next(i for i,v in criteria.items() if v.startswith(prefix))}
            return {"answers":answers}
        r=nova.run(self.svc,key,SimpleNamespace(predict=predict))
        self.previous=key
        self.assertIn(r["status"],("running","pending-input"),r)
        if domain=="room":
            a=self.w.s["activity"];self.w.tick(a["start"]+a["duration"]+.01)
            r=nova.status(self.svc,key);self.assertEqual(r["status"],"operation-complete",r)
            self.assertTrue(r["outcome"]["ok"],r)
            self.assertEqual(r["domain"],"room");self.assertEqual(r["after"]["phoneAccess"]["held"],self.w.s["phoneHeld"])
        return r
    def test_native_mixed_goal_can_choose_both_resources_while_held(self):
        self.assertFalse(resident_phone.held(self.w.s))
        snap=nova.capture(self.svc)
        self.assertIsNone(snap.get("ui"))
        self.assertIn("pick_up",snap["room"]["available"])
        self.command("pick_up")
        self.assertTrue(resident_phone.held(self.w.s))
        self.command("sit")
        self.assertEqual(self.w.s["posture"],"sitting")
        self.assertTrue(resident_phone.held(self.w.s))
        self.command("lie")
        self.assertEqual(self.w.s["posture"],"lying")
        self.assertTrue(resident_phone.held(self.w.s))
        self.assertTrue(room_fabric.receive(self.w,packet(self.w)))
        s=self.w.s
        self.assertIn("grasp_fabric",self.w.choices(time.time(),room_only=True))
        d=dict(action="grasp_fabric",target="quilt",point=[.88,.42],hand="right")
        _,cmd=room_fabric.plan(s,d)
        self.assertFalse(room_fabric.approach(s,cmd))
        row=self.command("tap",domain="android")
        cmd=self.w.handset(self.ui,time.time())["command"]
        self.assertEqual(cmd["id"],row["operationId"]);self.assertEqual(cmd["target"],"tap")
        self.w.ack(dict(id=cmd["id"],ok=True),time.time())
        observed=dict(self.ui,lastOperation=cmd["id"],afterReceipt=cmd["id"],view="c"*64)
        stamp=time.time();self.w.handset(observed,stamp);self.svc.screen_view=observed["view"];self.ui=observed;self.svc.screen_at=stamp
        nova.observe(self.svc,stamp,observed)
        done=nova.status(self.svc,self.previous)
        self.assertEqual(done["status"],"operation-complete",done)
        self.assertEqual(self.w.s["posture"],"lying");self.assertTrue(resident_phone.held(self.w.s))
        self.command("put_down")
        self.assertFalse(resident_phone.held(self.w.s))
        self.svc.eye_revision=self.w.s["roomRevision"]
        self.assertIsNone(nova.capture(self.svc).get("ui"))
