import copy,math,tempfile,unittest
from pathlib import Path
import resident_interface as interface
import resident_experience as experience
import room_fabric as cloth,world,sensenova_episode as episode,sensenova_manual as motor,sensenova_android as mixed
from test_room_fabric import packet

class MeasuredContactFeedback(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.w=world.World(Path(self.tmp.name)/"room.db",100,silk=True)
        self.addCleanup(self.w.db.close)
        self.w.s.update(x=-.7,z=-1.15,yaw=math.pi/2,posture="lying",paused=True,pauseTime=100.)
        q=packet(self.w)
        q["armGeometry"]={"right":{"shoulder":[-2,.72,-1.75],"elbow":[-1.95,.72,-1.55],"wrist":[-1.85,.71,-1.4]},
                          "left":{"shoulder":[-1.8,.72,-1.75],"elbow":[-1.8,.72,-1.55],"wrist":[-1.8,.71,-1.4]}}
        self.assertTrue(cloth.receive(self.w,q))
    def diagnostic(self,uv):
        row=dict(uv=uv,hand="right",progress=.99,target=[-1.43,.569,-.47],plannedTarget=[-1.43,.569,-.47],
                 targetDriftMm=0,padMeasurement=True,actualHand=[-1.85,.716,-1.44],thumb=[-1.84,.716,-1.44],index=[-1.86,.716,-1.44],
                 shoulder=[-1.97,.72,-1.75],elbow=[-1.92,.72,-1.55],wrist=[-1.85,.71,-1.44],
                 shoulderToClothMm=1395.6,measuredArmPathMm=397.3,padSeparationMm=20,padToClothMm=1059.9,
                 handToClothMm=1065.2,contactTest="cloth-outside-opposing-pads")
        return dict(attempts=5,last=row,closest=copy.deepcopy(row))
    def test_current_arm_geometry_observed_not_an_admission_limit(self):
        o=cloth.observe(self.w.s);g=o["armGeometry"]
        self.assertTrue(g["current"]);self.assertIn("right",g["arms"])
        self.assertGreater(g["arms"]["right"]["upperArmMm"],200)
        self.assertIn("nearestMaterialToShoulder",g["arms"]["right"])
        self.assertIn("shoulderDistancesMm",o["landmarks"][0])
        self.w.s["roomRevision"]="later"
        self.assertFalse(cloth.observe(self.w.s)["armGeometry"]["current"])
        # Unreachable geometry is feedback, NOT a native action gate.
        d=cloth.plan(self.w.s,dict(action="grasp_fabric",target="quilt",point=[.74,.55]))
        self.assertEqual(d[1]["uv"],[.74,.55])
    def test_missed_contact_provenance_keeps_native_and_model_receipt(self):
        w=self.w;s=w.s;key="1"*32;uv=[.74,.55]
        selected=dict(action="grasp_fabric",target="quilt",point=uv,hand="right")
        motor.write(w,dict(id=key,selected=selected,command="Lift fabric",status="dispatching",before=motor.facts(w,100),parentAndroidCommand=key))
        mixed.write(w,dict(id=key,sessionId="2"*32,command="Lift fabric",domain="room",status="running",selected=dict(domain="room",operation=selected),executed=True))
        uid=w.begin(interface.decode({'operation':selected}),100,manual_room_command=key)
        q=packet(w,uid,2);q.update(outcome="missed",contactDiagnostic=self.diagnostic(uv))
        self.assertTrue(cloth.receive(w,q));w.tick(100+s["activity"]["duration"]+.1)
        self.assertFalse(s["lastOutcome"]["ok"]);self.assertNotIn("fabricHold",s)
        result=mixed.read(w,key);self.assertEqual(result["status"],"operation-failed")
        d=result["outcome"]["fabricContact"]
        self.assertEqual(d["last"]["padToClothMm"],1059.9)
        self.assertEqual(d["last"]["shoulderToClothMm"],1395.6)
        self.assertEqual(d["last"]["contactTest"],"cloth-outside-opposing-pads")
        projection=episode.project([result],{},result["command"])
        self.assertEqual(projection["steps"][0]["nativeOutcome"]["fabricContact"],d)
        self.assertEqual(result["operationId"],uid)
    def test_invalid_optional_diagnostic_does_not_block_native_receipt(self):
        w=self.w;s=w.s;w.pause(False,100)
        uv=[.8,.4];uid=w.begin(dict(action="grasp_fabric",target="quilt",point=uv),100,resident=True)
        q=packet(w,uid,2);bad=self.diagnostic(uv);bad["last"]["padToClothMm"]=-1
        q.update(outcome="missed",contactDiagnostic=bad)
        self.assertTrue(cloth.receive(w,q));w.tick(100+s["activity"]["duration"]+.1)
        self.assertFalse(s["lastOutcome"]["ok"]);self.assertNotIn("fabricContact",s["lastOutcome"])
    def test_autonomous_causal_history_keeps_contact_evidence_after_next_action(self):
        w=self.w;s=w.s;w.pause(False,100);w.autonomous_resident=True
        uv=[.74,.55];uid=w.begin(dict(action='grasp_fabric',target='quilt',point=uv),100,resident=True)
        q=packet(w,uid,2);q.update(outcome='missed',contactDiagnostic=self.diagnostic(uv))
        self.assertTrue(cloth.receive(w,q));when=100+s['activity']['duration']+.1;w.tick(when)
        expected=s['lastOutcome']['fabricContact']
        nextid=w.begin(dict(action='sit'),when,resident=True);w.tick(when+s['activity']['duration']+.1)
        self.assertNotEqual(s['lastOutcome']['id'],uid)
        history=experience.review(w.db,0,200000)['events']
        event=next(r for r in history if r.get('operation')==uid and r.get('kind')=='action result')
        self.assertEqual(event['fabricContact'],expected)
        context=experience.activity_continuity(w.db,None,'quilt','grasp_fabric',200000)
        self.assertIn('1059.9',str(context))
