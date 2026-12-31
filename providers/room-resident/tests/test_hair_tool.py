"""Neutral native/manual tool qualification, including the installed rig."""
import io,json,math,os,shutil,subprocess,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import appearance,grasp,sensenova_manual as manual,world


class ToolContact(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.start=100.;self.w=world.World(Path(tmp.name)/"room.db",now=self.start,portrait=True,silk=True)
        self.addCleanup(self.w.db.close)
        self.w.s["hair"]="HairLoose";self.w.pause(True,self.start)
        b=io.BytesIO();Image.new("RGB",(32,32),"gray").save(b,format="JPEG")
        self.svc=SimpleNamespace(world=self.w,eye=b.getvalue(),eye_revision=self.w.s["roomRevision"],eye_at=self.start,epoch=0)
    def report(self,report,t):
        s=self.w.snapshot(t,room_only=True)
        data=dict(report,revision=s["roomRevision"],actionId=s.get("actionId",""),
                  clock=s["clock"],outfit=s["outfit"],fitMotionId=s.get("fitMotion",{}).get("id",""))
        return appearance.receive(self.w,data,t)
    def receipt(self,key,command):
        with self.w.lock,self.w.db:manual.write(self.w,dict(id=key,command=command,status="queued",executed=False,arguments={}))
    def start_tool(self,key,surface="hair:right_side",direction="along"):
        self.receipt(key,"Select one observed neutral tool stroke")
        def predict(payload):
            answers={}
            for k,q in payload["questions"].items():
                options=q["criteria"];question=q["instructions"]
                prefix="tool_contact:" if "select the native physical action" in question else "hairbrush:" if "select exact native target" in question else repr(surface) if "select surface" in question else repr(direction)
                chosen=next(i for i,val in options.items() if val.startswith(prefix));answers[k]={"choice":chosen}
            return {"answers":answers}
        with patch("sensenova_manual.time.time",return_value=self.start):
            rec=manual.run(self.svc,key,SimpleNamespace(predict=predict))
        self.assertEqual(rec["status"],"running",rec.get("meaning"))
        self.assertEqual(rec["selected"],{"action":"tool_contact","target":"hairbrush","surface":surface,"direction":direction})
        self.assertFalse(self.w.s["activity"].get("failure"),self.w.s["activity"].get("failure"))
        return self.w.s["activity"]
    def fixture_observation(self):
        return {"hair":{"style":"HairLoose","leftFront":25,"rightFront":25,"leftBack":25,"rightBack":25},
                "tool":{"sites":[{"id":"hair:right_side","kind":"hair","points":[[-.105,1.25,.04,-1.,0,0],[-.12,1.15,.04,-1.,0,0],[-.15,1.05,.055,-1.,0,0]]}],"contact":None}}

    def test_distinct_tool_native_carry_and_storage(self):
        w=self.w;s=w.s
        self.assertIn("hairbrush",w.choices(self.start,room_only=True)["move_object"])
        self.assertNotEqual(grasp.OBJECTS["hairbrush"]["name"],grasp.OBJECTS["brush"]["name"])
        self.assertTrue(grasp._supports(s,"vanity","hairbrush"))
        initial=grasp.pose(s,"hairbrush")
        self.assertEqual(grasp.destination(s,"hairbrush",initial),initial)
        dest=[.817,.023,1.113,.32]
        key="8"*32;self.receipt(key,"Store this item")
        operation={"action":"move_object","target":"hairbrush","destination":dest}
        with w.lock,w.db:manual.update(w,key,status="dispatching",selected=operation)
        act=w.begin(manual.interface.decode({"operation":operation}),self.start,manual_room_command=key)
        a=w.s["activity"];self.assertFalse(a.get("failure"),a.get("failure"))
        w.tick(self.start+a["duration"]+.01)
        self.assertTrue(w.s["lastOutcome"]["ok"])
        self.assertTrue(w.s["paused"])
        for measured,expected in zip(grasp.pose(s,"hairbrush"),dest):
            self.assertAlmostEqual(measured,expected,places=3)

    def test_paused_actual_surface_admission_no_invented_result_without_renderer(self):
        before=grasp.pose(self.w.s,"hairbrush")
        self.assertTrue(self.report(self.fixture_observation(),self.start))
        self.assertEqual(self.w.appearance(self.start)["hairFit"]["status"],"measured")
        self.assertIn("hairbrush",self.w.choices(self.start,room_only=True)["tool_contact"])
        key="9"*32;active=self.start_tool(key)
        self.w.tick(self.start+active["duration"]+.01);row=manual.status(self.w,key)
        self.assertEqual(row["status"],"operation-failed")
        self.assertEqual(row["outcome"]["toolContact"]["verification"],"contact-unverified")
        self.assertEqual(row["before"]["body"]["hairSet"],row["after"]["body"]["hairSet"])
        for a,b in zip(before,grasp.pose(self.w.s,"hairbrush")):self.assertAlmostEqual(a,b,places=3)
        self.assertTrue(self.w.s["paused"])
        # A new revision requires genuinely matching geometry, not an old guide.
        self.assertNotIn("tool_contact",self.w.choices(self.start+active["duration"],room_only=True))

    @unittest.skipUnless(os.environ.get("PORTRAIT_PACK"),"requires the enrolled rig")
    def test_actual_enrolled_rig_reports_brush_contact_through_paused_manual_operation(self):
        root=Path(__file__).resolve().parents[1]
        child=subprocess.Popen([shutil.which("node") or "/opt/homebrew/bin/node",str(Path(__file__).with_name("hair_tool_driver.mjs"))],
                               cwd=root,env=os.environ.copy(),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
        def close():
            if child.stdin:child.stdin.close()
            try:child.wait(timeout=20)
            except subprocess.TimeoutExpired:child.terminate();child.wait()
            child.stdout.close();child.stderr.close()
        self.addCleanup(close)
        def sense(t):
            state=self.w.snapshot(t,room_only=True)
            child.stdin.write(json.dumps(state)+'\n');child.stdin.flush()
            line=child.stdout.readline()
            if not line:self.fail(child.stderr.read()[-4000:])
            report=json.loads(line)
            self.report(report,t)
            return report
        initial=sense(self.start)
        self.assertGreater(len(initial["tool"]["sites"]),0)
        key="a"*32;active=self.start_tool(key)
        duration=active["duration"]
        for j in range(1,int(duration/.067)+1):
            t=self.start+j*.067
            if t>=self.start+duration:break
            self.w.tick(t);sense(t)
        evidence=getattr(self.w,"observed_tool_contact",{})
        print("Actual private rig tool contact evidence:",evidence,flush=True)
        self.assertGreater(evidence.get("gripFrames",0),0)
        self.assertGreater(evidence.get("contacts",0),0)
        self.assertGreater(evidence.get("engagedGuides",0),0)
        self.assertGreater(evidence.get("travelMm",0),0)
        self.assertGreater(evidence.get("displacementMm",0),0)
        self.w.tick(self.start+duration+.01);row=manual.status(self.w,key)
        self.assertEqual(row["status"],"operation-complete",row.get("actualResult"))
        self.assertEqual(row["outcome"]["toolContact"]["verification"],"observed-contact")
        self.assertTrue(self.w.s["paused"])
        self.assertEqual(row["before"]["body"]["hairSet"],row["after"]["body"]["hairSet"])

class ToolContactRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_lan import ProxyTests
        cls.call=ProxyTests.call;cls.local_request=ProxyTests.local_request
        ProxyTests.setUpClass.__func__(cls)

    def test_real_browser_asset_and_authenticated_passive_renderer_route(self):
        from pathlib import Path
        import time,json
        expected=(Path(__file__).resolve().parents[1]/"web/tool_contact.js").read_bytes()
        self.assertEqual(self.call("/tool_contact.js",role=None),(200,expected))
        self.assertEqual(self.local_request("GET","/tool_contact.js","owner"),(200,expected))
        now=time.time()
        w=world.World(self.data/"neutral-tool.db",now=now,portrait=True,silk=True)
        self.addCleanup(w.db.close)
        old=self.resident.world;self.resident.world=w
        self.addCleanup(setattr,self.resident,"world",old)
        w.s["hair"]="HairLoose";w.pause(True,now)
        sample={"revision":w.s["roomRevision"],"actionId":"","clock":w.s["clock"],"outfit":w.s["outfit"],
                "fitMotionId":"","hair":{"style":"HairLoose","leftFront":25,"rightFront":25,"leftBack":25,"rightBack":25},
                "tool":{"sites":[{"id":"hair:right_side","kind":"hair","points":[[-.105,1.25,.04,-1,0,0],[-.12,1.15,.04,-1,0,0]]}],"contact":None}}
        body=json.dumps(sample)
        self.assertEqual(self.local_request("PUT","/api/appearance","owner",body)[0],403)
        status,result=self.local_request("PUT","/api/appearance","renderer",body)
        self.assertEqual(status,200);self.assertTrue(json.loads(result)["accepted"])
        self.assertEqual(w.tool_surfaces(),{"hairbrush":["hair:right_side"]})
        self.assertTrue(w.s["paused"]);self.assertIsNone(w.s["activity"])
