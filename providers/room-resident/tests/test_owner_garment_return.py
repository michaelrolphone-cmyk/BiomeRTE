import copy,math,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
import appearance,grasp,motor,room_paths,resident_nova,resident_sensorimotor
from world import World,sample
class OwnerGarmentReturn(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.w=World(Path(tmp.name)/"room.sqlite",100.,portrait=True,silk=True)
        self.addCleanup(self.w.db.close);self.w.autonomous_resident=True
        self.w.s.update(x=.21650635094610968,z=.635,yaw=-.5,phoneHeld=True)
        self.w.s["objects"]["phone"]=[.55,2.024,-2.35932,0.]
        mind=self.w.s.setdefault("residentMind",{})
        resident_nova.apply(self.w,{"goal":"Resume chosen activity"},{"novaGoal":resident_nova.view(mind,100.)},"fixture",100.)
        self.goal=copy.deepcopy(mind["novaGoal"])
        self.initial=(self.w.s["x"],self.w.s["z"],self.w.s["yaw"]);self.now=101.
    def start(self):
        self.uid=self.w.style({"action":"change","target":"Berry"},self.now)["actionId"]
        self.a=self.w.s["activity"];self.assertEqual(self.a["ownerGarment"]["origin"]["x"],self.initial[0])
        self.assertIn("motor",self.a);self.assertEqual(self.a["id"],self.uid);return self.a
    def dress(self):
        a=self.a;m=a["motor"];t=a["start"]+m["offset"]+.001
        for _ in range(len(m["routes"])*motor.STEPS*3):
            self.w.tick(t);pose=appearance.geometry(self.w,t);cmd=pose["motor"]
            packet=dict(actionId=pose["actionId"],revision=pose["roomRevision"],clock=pose["clock"],outfit=pose["outfit"],
               motorReport=dict(serial=cmd["serial"],gap=.01,residual=.003,error=[0.]*6))
            self.assertTrue(appearance.receive(self.w,packet,t));t+=.1
            if m.get("done"):break
        self.assertTrue(m["done"]);return t
    def main_complete(self):
        a=self.a;t=a["start"]+a["duration"]+.001;self.w.tick(t)
        self.assertEqual(self.w.s["activity"]["id"],self.uid)
        self.assertEqual(a["ownerGarment"]["stage"],"returning");return t
    def return_complete(self,t):
        a=self.a;self.assertTrue(a["phases"])
        if a["duration"]>.5:
            mid=sample(self.w.s,t+a["duration"]*.5)
            self.assertEqual(mid["actionId"],self.uid)
            self.assertNotEqual((mid["x"],mid["z"]),self.initial[:2])
        self.w.tick(a["start"]+a["duration"]+.01);self.assertIsNone(self.w.s["activity"])
        self.assertEqual(self.w.s["lastOutcome"]["id"],self.uid)
        self.assertEqual(self.w.s["residentMind"]["novaGoal"],self.goal);return self.w.s["lastOutcome"]
    def test_real_high_phone_geometry_floor_rest_and_return(self):
        s=self.w.s;self.assertFalse(room_paths.floor_clear(s,.55,-1.92282))
        with self.assertRaises(ValueError):room_paths.approach(s,"phone",floor_only=True)
        a=self.start()
        for phase in a["phases"]:
            if phase["motion"]["action"] in ("pick_up","put_down"):
                b=phase["before"];self.assertTrue(room_paths.floor_clear(b,b["x"],b["z"]))
        self.dress();t=self.main_complete()
        self.assertEqual(s["outfit"],"Berry");self.assertTrue(s["phoneHeld"])
        r=self.return_complete(t);self.assertTrue(r["ok"])
        self.assertEqual((s["x"],s["z"],s["yaw"]),self.initial)
        self.assertTrue(room_paths.floor_clear(s,s["x"],s["z"]))
        self.assertTrue(r["ownerGarmentReturn"]["garmentChanged"])
        self.assertEqual(r["ownerGarmentReturn"]["returnStatus"],"original location")
        self.assertEqual(len([x for x in self.w.db.execute("select note from journal") if x[0]=="change Berry"]),1)
    def test_moved_furniture_blocks_origin_choose_safe_nearest_floor(self):
        a=self.start();self.dress()
        x,z,_=self.initial;c=grasp.OBJECTS["vanity"]["center"]
        self.w.s["objects"]["vanity"]=[x,c[1],z,0.];moved=copy.deepcopy(self.w.s["objects"]["vanity"])
        self.assertFalse(room_paths.floor_clear(self.w.s,x,z))
        t=self.main_complete();r=self.return_complete(t)
        self.assertEqual(self.w.s["objects"]["vanity"],moved)
        self.assertTrue(room_paths.floor_clear(self.w.s,self.w.s["x"],self.w.s["z"]))
        self.assertNotEqual((self.w.s["x"],self.w.s["z"]),self.initial[:2])
        self.assertEqual(r["ownerGarmentReturn"]["returnStatus"],"nearest reachable clear floor")
    def test_layout_change_during_return_replans_same_operation(self):
        a=self.start();self.dress();t=self.main_complete()
        old=a["ownerGarment"]["returnTarget"]
        self.w.tick(t+.1)
        # A new obstacle blocks the not-yet-reached destination.
        x,z,_=self.initial;c=grasp.OBJECTS["vanity"]["center"]
        self.w.s["objects"]["vanity"]=[x,c[1],z,0.]
        self.w.tick(t+.2)
        self.assertEqual(self.w.s["activity"]["id"],self.uid)
        self.assertNotEqual(a["ownerGarment"]["returnTarget"],old)
        self.assertTrue(room_paths.floor_clear(self.w.s,*a["ownerGarment"]["returnTarget"][:2]))
        self.return_complete(t+.2)
        self.assertTrue(room_paths.floor_clear(self.w.s,self.w.s["x"],self.w.s["z"]))
    def test_standalone_phone_release_uses_supported_floor_reach(self):
        uid=self.w.begin({"action":"put_down"},self.now,resident=True)
        a=self.w.s["activity"];self.assertEqual(a["id"],uid)
        for phase in a["phases"]:
            if phase["motion"]["action"]=="put_down":
                b=phase["before"];self.assertTrue(room_paths.floor_clear(b,b["x"],b["z"]))
        self.w.tick(a["start"]+a["duration"]+.01)
        self.assertFalse(self.w.s["phoneHeld"])
        self.assertTrue(room_paths.floor_clear(self.w.s,self.w.s["x"],self.w.s["z"]))
    def test_failed_dressing_returns_without_claiming_new_outfit(self):
        a=self.start();m=a["motor"];t=a["start"]+m["offset"]+.01
        m["failed"]="Measured contact failure";self.w.tick(t)
        self.assertEqual(a["ownerGarment"]["stage"],"returning")
        r=self.return_complete(t)
        self.assertFalse(r["ok"]);self.assertFalse(r["ownerGarmentReturn"]["garmentChanged"])
        self.assertEqual((self.w.s["x"],self.w.s["z"],self.w.s["yaw"]),self.initial)
        self.assertTrue(room_paths.floor_clear(self.w.s,*self.initial[:2]))
    def test_owner_change_preserves_unrelated_thinking_and_native_goal(self):
        service=SimpleNamespace(world=self.w,epoch=42);before=resident_sensorimotor.appearance_revision(service)
        self.start();resident_sensorimotor.style_changed(service,{"action":"change"})
        self.assertEqual(service.epoch,42);self.assertNotEqual(before,resident_sensorimotor.appearance_revision(service))
        self.assertEqual(self.w.s["residentMind"]["novaGoal"],self.goal)
        resident_sensorimotor.validate("text",{"mode":"direct"},{"mode":"sensenova"},appearance_changed=True)
    def test_resident_clothing_choice_is_not_owner_return(self):
        uid=self.w.begin({"action":"change","target":"Berry"},self.now,resident=True)
        self.assertEqual(self.w.s["activity"]["id"],uid);self.assertNotIn("ownerGarment",self.w.s["activity"])
    def test_geometry_center_fresh_spawn_and_exact_owner_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            w=World(Path(folder)/"room.sqlite",0.,portrait=True,silk=True)
            try:self.assertEqual((w.s["x"],w.s["z"]),room_paths.center_goal()[:2])
            finally:w.db.close()
        self.w.s.update(x=.55,z=-1.92282);point=list(self.initial)
        self.w.style({"action":"reset_character_location","position":point},self.now)
        self.assertEqual((self.w.s["x"],self.w.s["z"],self.w.s["yaw"]),self.initial)
        self.w.style({"action":"reset_character_location"},self.now)
        self.assertEqual((self.w.s["x"],self.w.s["z"]),room_paths.center_goal()[:2])
if __name__=="__main__":unittest.main()
