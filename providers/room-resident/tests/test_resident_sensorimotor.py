import copy, io, json, tempfile, time, unittest, uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import brain, resident_interface, resident_nova, resident_sensorimotor as routing
import remote_sensenova, resident_sleep, sensenova_manual
from world import World

class Routing(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name)
        self.now=time.time()
        self.w=World(self.data/"room.sqlite",self.now,portrait=True,silk=True)
        self.addCleanup(self.w.db.close)
        self.w.autonomous_resident=True
        self.s=SimpleNamespace(data=self.data,world=self.w,brain={},epoch=4)
        self.sid=uuid.uuid4().hex
        self.folder=remote_sensenova.sessions(self.data)/self.sid
        self.folder.mkdir(parents=True)
        self.state=dict(id=self.sid,status="ready",connection={"host":"fixture"},currentAttempt="test")
        self.lease=dict(state="active",computeState="running",deadline=self.now+1000)
        self.save()
        self.w.s["phoneHeld"]=True
        self.ui=dict(device="play",package="org.example.reader",apps=["org.example.reader"],catalog=["org.example.puzzle"],
                     internet=True,view="a"*64,nodes=[dict(label="Browse",clickable=True,x=500,y=500,bounds=[300,300,700,700])])
        self.w.handset(self.ui,self.now)
        frame=io.BytesIO();Image.new("RGB",(32,32),"gray").save(frame,"JPEG");self.frame=frame.getvalue()

    def save(self):
        (self.folder/"session.json").write_text(json.dumps(self.state))
        (self.folder/"vast-lease.json").write_text(json.dumps(self.lease))

    def payload(self,mode,depth="reflect"):
        obs=self.w.observe(self.now)
        # This is actual native capability discovery, not a canned online menu.
        obs["sensorimotorRouting"]=mode
        obs.update(thinkingDepth=depth,thoughtLane=1,resourceBudget={"capacity":32768})
        return brain.resident_payload(dict(model="local",vision=True,personality=""),obs,None,None,self.frame,"local",self.s)

    def test_real_receipt_not_goal_or_body(self):
        for state in ("active","yielded","paused","ended"):
            self.s.brain["physicalWorker"]=state
            self.w.s.setdefault("residentMind",{})["novaGoal"]={"state":state}
            self.assertEqual(routing.route(self.s,self.now)["mode"],"sensenova")
        self.s.brain["physicalWorker"]="awaiting matching eye"
        self.assertEqual(routing.route(self.s,self.now)["mode"],"sensenova")
        self.s.brain["physicalWorker"]="selection unavailable (ValueError)"
        self.assertEqual(routing.route(self.s,self.now)["mode"],"sensenova")
        for field,value in (("status","paused"),("connection",None),("released",True)):
            old=dict(self.state);self.state[field]=value;self.save()
            self.assertEqual(routing.route(self.s,self.now)["mode"],"direct",field)
            self.state=old;self.save()
        for field,value in (("state","released"),("computeState","stopped"),("deadline",self.now-1)):
            old=dict(self.lease);self.lease[field]=value;self.save()
            self.assertEqual(routing.route(self.s,self.now)["mode"],"direct",field)
            self.lease=old;self.save()
        (self.folder/"stop").touch()
        self.assertEqual(routing.route(self.s,self.now)["mode"],"direct")
        (self.folder/"stop").unlink()
        (self.data/"vast-compute").mkdir(exist_ok=True)
        (self.data/"vast-compute"/"budget-stop.json").write_text("{}")
        self.assertEqual(routing.route(self.s,self.now)["mode"],"direct")

    def test_actual_payload_online_offline_all_lanes(self):
        # A current goal may be absent or yielded; capability ownership is
        # independent of whether there is any physical goal.
        online=routing.route(self.s,self.now)
        offline={"mode":"direct","providerAvailable":False}
        self.w.s.setdefault("residentMind",{}).pop("novaGoal",None)
        for depth in ("quick","reflect","critical","deep"):
            with self.subTest(depth=depth):
                on,guide,ctx,frames=self.payload(online,depth)
                off,_,fallback,_=self.payload(offline,depth)
                self.assertEqual(ctx["available"],routing.offered(fallback["available"],online))
                self.assertIn("phone",fallback["available"])
                self.assertIn("walk",fallback["available"])
                self.assertNotIn("phone",ctx["available"])
                self.assertNotIn("walk",ctx["available"])
                self.assertIn("room_message",ctx["available"])
                self.assertIn("memory",ctx["available"])
                self.assertIn("video",ctx["available"])
                self.assertIn("context_lookup",ctx["available"])
                self.assertIn("think",ctx["available"])
                self.assertEqual(ctx["android"],fallback["android"])
                self.assertEqual(ctx["android"]["apps"],["org.example.reader"])
                self.assertEqual(ctx["android"]["nodes"][0]["label"],"Browse")
                self.assertTrue(any(x.get("text")=="Android screen" for x in frames))
                self.assertEqual(ctx["bodySense"],fallback["bodySense"])
                self.assertEqual(set(ctx["capabilityEffects"]),set(resident_interface.capability_effects(ctx["available"])))
                spec=on["response_format"]["json_schema"]["schema"]
                variants=resident_interface.operation_variants(spec)
                actions={v for item in variants for v in item["properties"]["action"]["enum"]}
                self.assertEqual(actions,set(ctx["available"]))
                self.assertFalse(any(routing.sensorimotor(k) for k in actions))
                self.assertTrue(any("novaGoal" in branch["properties"] for branch in resident_interface.decision_branches(spec)))
                self.assertIn("SenseNova is the sole",guide)
                self.assertLess(len(json.dumps(on["response_format"])),len(json.dumps(off["response_format"])))
                self.assertLess(len(json.dumps(ctx["available"])),len(json.dumps(fallback["available"])))
        self.assertIn("walk",self.w.choices(self.now,room_only=True))
        self.assertIn("phone",self.w.choices(self.now)) # Owner/native paths not altered.

    def test_transition_validation_preserves_independent_decisions(self):
        direct={"mode":"direct"};online={"mode":"sensenova"};sleep={"mode":"sleep"}
        for old,new in ((direct,online),(online,direct),(online,online),(direct,sleep)):
            for act in ("phone","walk","pose","groom","change","move_object"):
                with self.subTest(old=old,new=new,act=act), self.assertRaises(ValueError):routing.validate(act,old,new)
            for act in ("text","room_message","memory","think","context_lookup","media_status","video"):
                routing.validate(act,old,new,appearance_changed=True)
        routing.validate("phone",direct,direct,appearance_changed=True)
        with self.assertRaises(ValueError):routing.validate("adjust",direct,direct,appearance_changed=True)
        routing.validate("walk",direct,direct)
        with patch.object(resident_sleep,"asleep",return_value=True):
            self.assertEqual(routing.route(self.s,self.now)["mode"],"sleep")

    def test_qwen_raw_coordinates_never_rebind_to_changed_controls(self):
        import phone_control
        before=self.w.device.current(self.now)
        after=dict(before,view="b"*64)
        for verb in ("tap","hold","swipe"):
            decision=dict(action="phone",target=verb,input={"x":500,"y":500})
            routing.validate_android_observation(before,after,decision)
            different=dict(after,nodes=[dict(label="Another control",clickable=True,x=500,y=500,bounds=[300,300,700,700])])
            with self.assertRaises(ValueError):routing.validate_android_observation(before,different,decision)
        # Lower-level resident fallback also cannot blindly accept stale raw coordinates.
        raw=dict(action="phone",target="tap",input={"x":500,"y":500})
        with self.assertRaises(ValueError):phone_control.decision_view(before,different,raw,resident=True)

    def test_owner_instant_style_does_not_cancel_thought_or_goal(self):
        mind=self.w.s.setdefault("residentMind",{})
        resident_nova.apply(self.w,{"goal":"Arrange desk writing supplies"},{"novaGoal":resident_nova.view(mind,self.now)},"fixture",self.now)
        goal=copy.deepcopy(mind["novaGoal"]);epoch=self.s.epoch;previous=self.w.s["roomRevision"]
        d=dict(action="assist_outfit",target="Berry")
        self.w.style(d,self.now);routing.style_changed(self.s,d)
        self.assertEqual(self.s.epoch,epoch)
        self.assertNotEqual(self.w.s["roomRevision"],previous)
        self.assertEqual(self.w.s["outfit"],"Berry")
        self.assertEqual(mind["novaGoal"],goal)
        self.assertEqual(self.s.owner_appearance_revision,1)
        previous=self.w.s["roomRevision"]
        scale=dict(action="fit_scale",scope="outfit",scale=1.2)
        self.w.style(scale,self.now);routing.style_changed(self.s,scale)
        self.assertEqual(self.s.epoch,epoch)
        self.assertNotEqual(self.w.s["roomRevision"],previous)
        self.assertEqual(self.s.owner_appearance_revision,2)
        self.assertEqual(mind["novaGoal"],goal)
        self.assertEqual(self.w.snapshot(self.now)["wardrobeFit"]["whole"],1.2)
        self.assertIsNone(self.w.frame_seen)
        self.assertIsNone(self.w.frame_action)
        routing.validate("text",{"mode":"direct"},{"mode":"sensenova"},appearance_changed=True)
        obs=self.w.observe(self.now)
        result=self.w.resident_correspondence(dict(action="text",text="A neutral reply"),obs,self.now,operation="reply")
        self.assertTrue(result["ok"])
        # Native physical change is still a real action with a receipt, and
        # does not rewrite the outstanding delegating goal.
        self.w.s["phoneHeld"]=False
        op=self.w.begin(dict(action="change",target="Pink"),self.now,resident=True)
        active=self.w.s["activity"]
        self.assertEqual(active["id"],op)
        import appearance, motor
        measured=active["motor"]
        t=active["start"]+measured["offset"]+.001
        for _ in range(len(measured["routes"])*motor.STEPS*3):
            self.w.tick(t)
            pose=appearance.geometry(self.w,t);cmd=pose["motor"]
            packet=dict(actionId=pose["actionId"],revision=pose["roomRevision"],clock=pose["clock"],outfit=pose["outfit"],
                        motorReport=dict(serial=cmd["serial"],gap=.01,residual=.003,error=[0.]*6))
            self.assertTrue(appearance.receive(self.w,packet,t))
            t+=.1
            if measured.get("done"):break
        self.assertTrue(measured["done"])
        self.w.tick(t+6)
        self.assertEqual(self.w.s["outfit"],"Pink")
        self.assertEqual(self.w.s["lastOutcome"]["action"],"change")
        self.assertEqual(self.w.s["lastOutcome"]["ok"],True)
        self.assertEqual(mind["novaGoal"],goal)
        self.assertEqual(self.s.epoch,epoch)

if __name__=="__main__":unittest.main()
