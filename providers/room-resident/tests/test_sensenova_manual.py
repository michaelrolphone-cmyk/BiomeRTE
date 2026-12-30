import tempfile,time,unittest,io,json
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
import sensenova_manual as manual
import world as native

class ManualRoom(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.room=native.World(Path(tmp.name)/"room.db",now=time.time(),portrait=True,silk=True)
        self.addCleanup(self.room.db.close)
        b=io.BytesIO();Image.new("RGB",(32,32),"gray").save(b,format="JPEG")
        self.svc=SimpleNamespace(world=self.room,eye=b.getvalue(),eye_revision=self.room.s["roomRevision"],eye_at=time.time()-120,epoch=0)
    def receipt(self,key,command):
        with self.room.lock,self.room.db:
            manual.write(self.room,dict(id=key,command=command,status="queued",executed=False,arguments={}))
    def test_only_revision_and_energy_changed(self):
        key="a"*32
        before=manual.facts(self.room,time.time())
        manual.write(self.room,dict(id=key,command="Walk",status="running",before=before))
        self.room.s.update(energy=.2,roomRevision="new",last="Arrived",lastOutcome=dict(id="x",action="walk",ok=True))
        manual.record_completion(self.room,dict(id="x",manualRoomCommand=key),time.time(),None)
        row=manual.read(self.room,key)
        self.assertEqual(row["status"],"no-change-observed")
        self.assertFalse(row["changes"])
        self.assertEqual(row["goalOutcome"],"unverified")
        self.assertNotIn("Arrived",row["actualResult"])
    def test_actual_walk_command_no_qwen_android_or_unrelated_purpose(self):
        key="a"*32;self.receipt(key,"Go toward the vanity")
        before=self.room.s["x"],self.room.s["z"];purpose=self.room.s.get("purpose")
        calls=[]
        def predict(payload):
            calls.append(payload)
            self.assertEqual(set(payload["state"]["observedViews"]),{"room"})
            self.assertNotIn("android",payload["state"]);self.assertNotIn("conversation",payload["state"])
            self.assertEqual(payload["state"]["eyeObservation"]["camera"],"resident first-person eyes")
            self.assertGreater(payload["state"]["eyeObservation"]["ageSeconds"],100)
            answers={}
            for k,q in payload["questions"].items():
                criteria=q["criteria"];values=list(criteria.values())
                if "select the native physical action" in q["instructions"]:choice=next(i for i,v in criteria.items() if v.startswith("walk:"))
                else:choice=next(i for i,v in criteria.items() if v.startswith("vanity:"))
                answers[k]={"choice":choice,"probabilities":{choice:1}}
            return {"model":"SenseNova-Decision","answers":answers}
        provider=SimpleNamespace(predict=predict)
        row=manual.run(self.svc,key,provider)
        self.assertEqual(row["status"],"running",row);self.assertTrue(row["executed"])
        self.assertEqual(row["selected"],{"action":"walk","target":"vanity"})
        uid=row["operationId"];a=self.room.s["activity"]
        self.assertEqual(a["manualRoomCommand"],key);self.assertNotIn("autonomousResident",a)
        self.room.tick(a["start"]+a["duration"]+1)
        completed=manual.status(self.room,key)
        self.assertEqual(completed["status"],"operation-complete",completed)
        self.assertEqual(completed["outcome"]["id"],uid);self.assertTrue(completed["outcome"]["ok"])
        self.assertNotEqual((self.room.s["x"],self.room.s["z"]),before)
        self.assertEqual(completed["remainingGoal"],"Go toward the vanity")
        self.assertEqual(self.room.s.get("purpose"),purpose);self.assertEqual(self.svc.epoch,1)
        self.assertGreaterEqual(len(calls),2)
    def test_verified_owner_command_progresses_while_brain_paused(self):
        from unittest.mock import patch
        world=self.room;now=time.time()
        world.pause(True,now)
        from copy import deepcopy
        tasks=native.tasks
        old_clock=world.s["clock"];pending=tasks.fresh(now-999,"Neutral unrelated phone task",package="",request=0)
        world.s["phoneTask"]=deepcopy(pending)
        self.svc.eye_at=now;initial=manual.readiness(self.svc)
        self.assertTrue(initial["brainPaused"]);self.assertTrue(initial["eyeMatchesRoom"])
        with self.assertRaises(ValueError):world.begin({"action":"walk","target":"vanity"},now,resident=True)
        with self.assertRaises(ValueError):world.begin({"action":"walk","target":"vanity"},now,manual_room_command="e"*32)
        def predict(payload):
            answers={}
            for k,x in payload["questions"].items():
                self.assertEqual(set(payload["state"]["observedViews"]),{"room"})
                self.assertNotIn("phoneTask",payload["state"])
                prefix="walk:" if "select the native physical action" in x["instructions"] else "vanity:"
                answers[k]={"choice":next(i for i,v in x["criteria"].items() if v.startswith(prefix))}
            return {"answers":answers}
        key="e"*32;self.receipt(key,"Walk toward the vanity.")
        with patch.object(world.device,"current",side_effect=AssertionError("Android read")),patch.object(world.device,"public",side_effect=AssertionError("Android snapshot")),patch.object(world.device,"connected",side_effect=AssertionError("Android dependency")),patch.object(world.device,"live_observation",side_effect=AssertionError("Android feed")):
            row=manual.run(self.svc,key,SimpleNamespace(predict=predict))
            self.assertEqual(row["status"],"running",row)
            act=world.s["activity"];self.assertTrue(manual.readiness(self.svc)["bodyBusy"])
            with self.assertRaisesRegex(ValueError,"another action"):manual.capture(self.svc)
            mid=act["start"]+act["duration"]/2
            initial_xz=world.s["x"],world.s["z"]
            world.tick(mid);view=world.snapshot(mid,room_only=True)
            self.assertGreater(view["progress"],0);self.assertLess(view["progress"],1)
            world.tick(act["start"]+act["duration"]+.01)
            done=manual.status(world,key);self.assertEqual(done["status"],"operation-complete",done)
            self.assertEqual(done["outcome"]["id"],act["id"]);self.assertTrue(done["outcome"]["ok"])
            self.assertNotEqual(initial_xz,(world.s["x"],world.s["z"]));self.assertIn("body",done["changes"])
            self.assertTrue(world.s["paused"]);self.assertEqual(world.s["phoneTask"],pending)
            self.assertGreater(world.s["clock"],old_clock)
            self.assertFalse(manual.readiness(self.svc)["eyeMatchesRoom"])
            stale="f"*32;self.receipt(stale,"Continue");manual.update(world,stale,continueFrom=key)
            stopped=manual.run(self.svc,stale,SimpleNamespace(predict=lambda p:self.fail("stale eye used")))
            self.assertEqual(stopped["status"],"not-started")
            self.svc.eye_revision=world.s["roomRevision"];self.svc.eye_at=time.time()
            again="d"*32;self.receipt(again,"Continue");manual.update(world,again,continueFrom=key)
            def choose_none(payload):
                self.assertEqual(payload["state"]["previousManualEffect"]["outcome"]["id"],act["id"])
                self.assertEqual(payload["state"]["eyeObservation"]["roomRevision"],act["id"])
                return {"answers":{k:{"choice":next(i for i,v in q["criteria"].items() if v.startswith("No applicable"))} for k,q in payload["questions"].items()}}
            last=manual.run(self.svc,again,SimpleNamespace(predict=choose_none))
            self.assertEqual(last["status"],"no-action-selected",last)
        self.assertTrue(world.s["paused"])
    def test_scope_and_no_substitute_eye(self):
        key="b"*32;self.receipt(key,"Look somewhere")
        self.svc.eye_revision="mismatch"
        provider=SimpleNamespace(predict=lambda payload:self.fail("Model called without matching eye"))
        row=manual.run(self.svc,key,provider)
        self.assertFalse(row["executed"]);self.assertIn("first-person",row["meaning"])
        for action in ("phone","text","photo","video","memory","room_message","review_progress"):
            self.assertFalse(manual.is_room_action(action))
            with self.assertRaisesRegex(ValueError,"physical room"):
                self.room.begin({"action":action},time.time(),manual_room_command=key)
        self.assertTrue(manual.is_room_action("walk"))
    def test_no_action_is_advisory_not_completion(self):
        key="c"*32;self.receipt(key,"No matching change")
        def predict(payload):
            return {"answers":{k:{"choice":next(i for i,d in q["criteria"].items() if d.startswith("No applicable"))} for k,q in payload["questions"].items()}}
        row=manual.run(self.svc,key,SimpleNamespace(predict=predict))
        self.assertEqual(row["status"],"no-action-selected");self.assertFalse(row["executed"]);self.assertIsNone(self.room.s["activity"])
    def test_actual_geometry_change_prevents_stale_dispatch(self):
        key="d"*32;self.receipt(key,"Look toward the mirror")
        calls=[]
        def predict(payload):
            calls.append(payload)
            answers={}
            for k,q in payload["questions"].items():
                criteria=q["criteria"]
                if len(calls)==1:choice=next(i for i,v in criteria.items() if v.startswith("look:"))
                else:choice=next(iter(criteria))
                answers[k]={"choice":choice}
            if len(calls)==1:self.room.s["yaw"]+=.25
            return {"answers":answers}
        row=manual.run(self.svc,key,SimpleNamespace(predict=predict))
        self.assertEqual(row["status"],"not-started");self.assertFalse(row["executed"])
        self.assertIn("scene changed",row["meaning"]);self.assertIsNone(self.room.s["activity"])
    def test_dynamic_native_destination_and_typed_target(self):
        snapshot=manual.capture(self.svc);targets=snapshot["available"]["move_object"]
        target=next(k for k in targets if manual._destinations(snapshot,k))
        dest=manual._destinations(snapshot,target)[0]
        choices=[]
        def predict(payload):
            answers={}
            for k,q in payload["questions"].items():
                criteria=q["criteria"]
                if "select the native physical action" in q["instructions"]:choice=next(i for i,v in criteria.items() if v.startswith("move_object:"))
                elif "select exact native target" in q["instructions"]:choice=next(i for i,v in criteria.items() if v.startswith(target+":"))
                else:
                    # Each choice group supplies a finalist. The requested
                    # destination may be in a different group.
                    choice=next((i for i,v in criteria.items() if v.startswith(repr(dest)+" (automatic")),next(iter(criteria)))
                choices.append(criteria[choice]);answers[k]={"choice":choice}
            return {"answers":answers}
        operation,stages=manual.select(SimpleNamespace(predict=predict),snapshot,"Move the chosen fixture object")
        self.assertEqual(operation,{"action":"move_object","target":target,"destination":dest})
        self.assertGreaterEqual(len(stages),3);self.assertIsNone(self.room.s["activity"])
    def test_owner_routes(self):
        import lan
        self.assertEqual(lan.owner_route("POST","/api/sensenova/command"),"owner")
        self.assertEqual(lan.owner_route("GET","/api/sensenova/command/"+("a"*32)),"owner")
        self.assertIsNone(lan.owner_route("GET","/api/sensenova/command"))
        self.assertIsNone(lan.owner_route("POST","/api/sensenova/command/"+("a"*32)))

class ManualOwnerHTTPS(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_lan import ProxyTests
        cls.call=ProxyTests.call;cls.local_request=ProxyTests.local_request
        ProxyTests.setUpClass.__func__(cls)
    def test_manual_command_and_receipt_owner_auth(self):
        from unittest.mock import patch
        command="/api/sensenova/command";result=command+"/"+("a"*32)
        for verb,path,body in (("POST",command,"{}"),("GET",result,None)):
            for role in (None,"phone","renderer"):self.assertEqual(self.call(path,role,body,verb)[0],401)
            for role in ("phone","renderer"):self.assertEqual(self.local_request(verb,path,role,body)[0],403)
        with patch("sensenova_manual.submit",return_value={"status":"queued","executed":False}) as submit:
            self.assertEqual(self.call(command,body="{}")[0],200);submit.assert_called_once()
        with patch("sensenova_manual.status",return_value={"status":"operation-complete"}) as status:
            self.assertEqual(self.call(result)[0],200);status.assert_called_once()
        self.assertEqual(self.call(command,body="{}",Origin="https://foreign.invalid")[0],403)

if __name__=="__main__":unittest.main()
