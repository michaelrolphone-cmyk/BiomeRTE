import base64,hashlib,io,math,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import grasp,world
import sensenova_manual as manual
import sensenova_spatial as spatial


class RegisteredPlacement(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.world=world.World(Path(tmp.name)/"neutral.db",now=time.time(),portrait=True,silk=True)
        self.addCleanup(self.world.db.close)
        self.world.pause(True,time.time())
        b=io.BytesIO();Image.new("RGB",(360,640),"gray").save(b,format="JPEG")
        self.eye=b.getvalue()
        self.svc=SimpleNamespace(world=self.world,eye=self.eye,eye_revision=self.world.s["roomRevision"],eye_at=time.time(),epoch=0)
    def receipt(self,key,command,prior=None):
        with self.world.lock,self.world.db:
            manual.write(self.world,dict(id=key,command=command,status="queued",executed=False,arguments={},continueFrom=prior))
    def snapshot(self):
        return manual.capture(self.svc)
    def box(self,meta,x,z):
        p=meta["plane"];l,t,r,b=meta["plotPixels"];w,h=meta["imagePixels"]
        u=(l+(x-p["x_min"])/(p["x_max"]-p["x_min"])*(r-l))/w
        v=(t+(z-p["z_min"])/(p["z_max"]-p["z_min"])*(b-t))/h
        # Deliberately nonzero bounding box, with continuous non-grid center.
        du,dv=.001137,.000729
        return {"left":u-du,"top":v-dv,"right":u+du,"bottom":v+dv}
    def provider(self,target,support,point,*,yaw=None,mutate=None,prior=None):
        calls=[]
        def predict(payload):
            state=payload["state"];questions=payload["questions"];calls.append(payload)
            self.assertNotIn("android",state);self.assertNotIn("conversation",state)
            self.assertEqual(state["eyeObservation"]["camera"],"resident first-person eyes")
            if prior:
                self.assertEqual(state["previousManualEffect"]["outcome"]["id"],prior)
            if "result" in questions:
                meta=state["placementRegistration"]
                self.assertEqual(meta["eyeSha256"],hashlib.sha256(self.eye).hexdigest())
                self.assertEqual(meta["roomRevision"],self.svc.eye_revision)
                self.assertEqual(len(payload["assets"]),1)
                self.assertEqual(questions["result"]["type"],"box")
                data=base64.b64decode(next(iter(payload["assets"].values()))["data_base64"])
                self.assertEqual(hashlib.sha256(data).hexdigest(),meta["sha256"])
                self.assertEqual(list(Image.open(io.BytesIO(data)).size),meta["imagePixels"])
                if meta["kind"]=="native yaw direction projection":
                    w,h=meta["imagePixels"];cx,cy=meta["centerPixels"]
                    length=meta["dialRadiusPixels"]*.731
                    u=(cx+math.sin(yaw)*length)/w;v=(cy+math.cos(yaw)*length)/h
                    box={"left":u-.001,"right":u+.001,"top":v-.001,"bottom":v+.001}
                else:
                    self.assertEqual(meta["plane"]["support"],support)
                    box=self.box(meta,*point)
                    if mutate:mutate()
                return {"answers":{"result":{"box":box,"confidence":.91}},"providerMetrics":{"fixture":True}}
            answers={}
            for k,q in questions.items():
                options=q["criteria"];ins=q["instructions"]
                if "select the native physical action" in ins:prefix="move_object:"
                elif "select exact native target" in ins:prefix=target+":"
                else:prefix="Exact placement on "+support+(": choose center and a new" if yaw is not None else ": choose any center")
                # In case the real protocol splits a large option list, use
                # the desired candidate in its own group, then shortlist it.
                choices=[i for i,d in options.items() if d.startswith(prefix)]
                chosen=choices[0] if choices else next(iter(options))
                answers[k]={"choice":chosen}
            return {"answers":answers}
        return SimpleNamespace(predict=predict),calls
    def finish(self,key):
        a=self.world.s["activity"]
        self.world.tick(a["start"]+a["duration"]+1)
        row=manual.status(self.world,key)
        self.assertEqual(row["status"],"operation-complete",row.get("meaning"))
        self.assertTrue(row["outcome"]["ok"])
        self.assertTrue(self.world.s["paused"])
        self.assertFalse(manual.readiness(self.svc)["eyeMatchesRoom"])
        self.svc.eye_revision=self.world.s["roomRevision"];self.svc.eye_at=time.time()
        return row
    def assertPos(self,a,b,places=6):
        self.assertEqual(len(a),4)
        for x,y in zip(a,b):self.assertAlmostEqual(x,y,places=places)

    def test_real_floor_then_raised_surface_reposition_with_model_yaw(self):
        w=self.world
        with patch.object(w.device,"current",side_effect=AssertionError("Android read")),patch.object(w.device,"public",side_effect=AssertionError("Android snapshot")),patch.object(w.device,"connected",side_effect=AssertionError("Android dependency")),patch.object(w.device,"live_observation",side_effect=AssertionError("Android feed")):
            k="1"*32;self.receipt(k,"Move the fixture brush to the requested position.")
            provider,calls=self.provider("brush","floor",(.817,1.113),yaw=.32)
            row=manual.run(self.svc,k,provider)
            self.assertEqual(row["status"],"running",row.get("meaning"))
            p1=[.817,.1,1.113,.32];self.assertPos(row["selected"]["destination"],p1)
            self.assertEqual(sum("result" in x["questions"] for x in calls),2)
            done=self.finish(k)
            self.assertPos(done["changes"]["objects"]["brush"]["after"]["position"],p1,places=4)
            a="2"*32;self.receipt(a,"Place the brush back on the raised work surface at the requested position.",k)
            provider,calls=self.provider("brush","vanity",(.0148,-2.0447),yaw=-.51,prior=done["outcome"]["id"])
            row=manual.run(self.svc,a,provider)
            self.assertEqual(row["status"],"running",row.get("meaning"))
            p2=[.0148,.88,-2.0447,-.51];self.assertPos(row["selected"]["destination"],p2)
            done=self.finish(a);self.assertPos(done["changes"]["objects"]["brush"]["before"]["position"],p1,places=4)
            self.assertPos(done["changes"]["objects"]["brush"]["after"]["position"],p2,places=4)
            self.assertEqual(done["changes"]["objects"]["brush"]["after"]["support"],"vanity")
            self.assertPos(grasp.pose(w.s,"brush"),p2,places=4)

    def test_collision_and_outside_map_not_snapped_feedback_preserved(self):
        key="3"*32;self.receipt(key,"Place brush at requested position")
        # Occupied by the lipstick on the work surface: native collision.
        provider,_=self.provider("brush","vanity",(.32,-1.97))
        row=manual.run(self.svc,key,provider)
        self.assertEqual(row["status"],"not-started",row.get("meaning"))
        self.assertIsNone(self.world.s["activity"])
        self.assertFalse(row["executed"])
        self.assertIn("collide",row["meaning"])
        self.assertPos(row["placementFeedback"]["proposedDestination"],[.32,.88,-1.97,0.])
        self.assertIn("registration",row["decisions"][-1])
        self.assertEqual(row["decisions"][-1]["placementFeedback"]["status"],"not-started")
        self.assertPos(grasp.pose(self.world.s,"brush"),[.225,.88,-1.962,0.])
        key="4"*32;self.receipt(key,"Place the brush on floor",prior="3"*32)
        provider,_=self.provider("brush","floor",(4.8,0.35))
        row=manual.run(self.svc,key,provider)
        self.assertEqual(row["status"],"not-started",row.get("meaning"))
        self.assertFalse(row["executed"])
        self.assertIn("outside the registered support plan",row["meaning"])
        self.assertIsNone(self.world.s["activity"])

    def test_scene_change_in_grounding_prevents_dispatch(self):
        k="5"*32;self.receipt(k,"Place brush")
        def moved():
            self.world.s["yaw"]+=.25
        provider,_=self.provider("brush","floor",(.817,1.113),mutate=moved)
        row=manual.run(self.svc,k,provider)
        self.assertEqual(row["status"],"not-started",row.get("meaning"))
        self.assertIn("scene changed",row["meaning"])
        self.assertFalse(row["executed"])
        self.assertIsNone(self.world.s["activity"])

    def test_arbitrary_coordinates_no_grid_on_independently_moved_rotated_plane(self):
        snap=self.snapshot();state=snap["geometryState"]
        # The mapping follows live support position, rotation and native top,
        # rather than a predefined desk/grid or fixed authored location.
        state["objects"]["vanity"]=[.321,.390,-2.075,.276]
        planes={p.support:p for p in spatial.support_planes(state,"brush",snap["facts"]["objects"])}
        p=planes["vanity"];q=grasp.pose(state,"vanity");w,_,d=grasp._size("vanity",q[3])
        self.assertAlmostEqual(p.x_min,q[0]-w/2)
        self.assertAlmostEqual(p.x_max,q[0]+w/2)
        self.assertEqual(p.height,grasp._top("vanity",q))
        _,reg,meta=spatial.make_plan(state,"brush",p,self.eye,.319,snap["facts"]["objects"])
        x,z=p.x_min+.39187*(p.x_max-p.x_min),p.z_min+.42759*(p.z_max-p.z_min)
        box=self.box(meta,x,z)
        normal={"x1":box["left"],"x2":box["right"],"y1":box["top"],"y2":box["bottom"]}
        actual=reg.point(normal)
        self.assertAlmostEqual(actual[0],x,places=12);self.assertAlmostEqual(actual[1],z,places=12)
        self.assertGreater(len(planes),1)
        self.assertIn("floor",planes)
        self.assertNotIn("brush",planes)

    def test_owner_supplied_full_native_array_shape(self):
        snap=self.snapshot()
        v,defs=manual._variant(snap["available"],snap["nativeObservation"],{"action":"move_object","target":"brush"})
        for val in ([.817,.1,1.113,.32],"vanity"):
            manual._validate({"action":"move_object","target":"brush","destination":val},v,defs)
        for bad in ([.8,.1],[".8",.1,1.1,0],{},float("nan")):
            with self.assertRaises(ValueError):manual._validate({"action":"move_object","target":"brush","destination":bad},v,defs)
