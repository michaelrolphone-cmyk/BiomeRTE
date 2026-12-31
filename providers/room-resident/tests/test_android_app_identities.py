"""Actual bridge observation → Quinn and native Nova metadata grounding (no inference)."""
from copy import deepcopy
import io,json,unittest
from types import SimpleNamespace
from PIL import Image
import brain
import phone_control as pc
import resident_context_data as ctx
import resident_grounding as grounding
import resident_wire_compact as wire
import sensenova_android as nova
import test_sensenova_android as fixtures

SRC="android-package-manager"
TARGET="org.example.opaque"
FOREGROUND="org.example.reader"
LABEL="Météo & cartes"
def row(package,label):return {"package":package,"label":label,"source":SRC}
def packet(ui):
    return dict(ui,apps=[FOREGROUND,TARGET],appIdentities=[row(FOREGROUND,"Reader"),row(TARGET,LABEL)],
                appIdentitiesObservedAt=10.5,nodes=[dict(label=LABEL+" advertisement",x=100,y=200,clickable=True)])

class AppIdentities(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.AndroidManual();self.f.setUp();self.addCleanup(self.f.doCleanups)
    def test_bridge_validation_no_label_from_screen_or_uninstalled_package(self):
        p=packet(self.f.ui)
        p['appIdentities'].extend([row("org.example.fake","Fake"),dict(row(TARGET,"Injected"),source="screen-text")])
        p['foregroundAppIdentity']=row(TARGET,LABEL) # mismatching data cannot override measured foreground
        ui=pc.observation(p)
        self.assertEqual(ui["appIdentities"],[row(FOREGROUND,"Reader"),row(TARGET,LABEL)])
        self.assertEqual(ui["appIdentitiesObservedAt"],10.5)
        self.assertEqual(ui["foregroundAppIdentity"],row(FOREGROUND,"Reader"))
        self.assertEqual(pc.app_identity(ui,TARGET),row(TARGET,LABEL))
        p['appIdentities'].append(row(TARGET,"Conflicting label"))
        q=pc.observation(p)
        self.assertIsNone(pc.app_identity(q,TARGET))
        self.assertEqual(q['foregroundAppIdentity']['label'],"Reader")
    def test_current_window_and_stale_are_not_installation_or_screen_content(self):
        p=packet(self.f.ui)
        p.update(package="com.example.systemdialog",focusWindow=dict(kind="accessibility-window",package="com.example.systemdialog",resumedPackage=FOREGROUND,windowId=12,windowType=3,protection=""),
                 foregroundAppIdentity=row("com.example.systemdialog","System dialogue"))
        ui=pc.observation(p)
        self.assertEqual(ui["foregroundAppIdentity"]["label"],"System dialogue")
        self.assertEqual(ui["resumedAppIdentity"],row(FOREGROUND,"Reader"))
        summary=grounding.summary({"android":ui})["android"]
        self.assertEqual(summary["foregroundAppIdentity"]["package"],"com.example.systemdialog")
        protected=pc.observation(dict(p,sensitive=True,blocked="authentication"))
        self.assertNotIn("foregroundAppIdentity",protected)
        self.assertNotIn("resumedAppIdentity",protected)
        self.assertNotIn("foregroundAppIdentity",grounding.summary({"android":dict(ui,stale=True)})["android"])
        self.assertNotIn("foregroundAppIdentity",grounding.project({"android":dict(ui,stale=True)})["android"])
    def test_actual_quinn_wire_preserves_label_and_distinguishes_current_app(self):
        p=packet(self.f.ui);self.f.pair(p,11)
        o=self.f.world.observe(11);o.update(thinkingDepth="critical",sensorimotorRouting={"mode":"sensenova"})
        b,guide,context,parts=brain.resident_payload({},o,None,None,None,"local",self.f.svc)
        raw,_=brain.resident_wire(b,guide,context,parts)
        view=wire.expand(json.loads(ctx.observation_content(raw["messages"])))
        self.assertEqual(view["android"]["appIdentities"],p["appIdentities"])
        self.assertEqual(view["decisionEvidence"]["android"]["foregroundAppIdentity"],row(FOREGROUND,"Reader"))
        self.assertEqual(view["android"]["package"],FOREGROUND)
        self.assertIn("PackageManager",view["decisionEvidence"]["android"]["basis"])
    def test_nova_payload_and_direct_open_binding_use_label_not_ad_text(self):
        p=packet(self.f.ui);self.f.pair(p,11)
        snap=nova.capture(self.f.svc,11)
        snap["residentGoal"]=True
        goal="Open "+LABEL
        snap["inventory"]=nova.inventory(snap["ui"],goal)
        self.assertIn(TARGET,snap["inventory"]["launcherMatches"])
        self.assertEqual(snap["inventory"]["labelMatches"],[row(TARGET,LABEL)])
        payload=nova.payload(snap,goal,"choice")
        self.assertEqual(payload["state"]["android"]["foregroundAppIdentity"],row(FOREGROUND,"Reader"))
        self.assertEqual(payload["state"]["android"]["inventory"]["installedAppIdentities"],p["appIdentities"])
        options=nova.options(snap["ui"],resident=True)
        c=[x for x in options if x["operation"].get("input",{}).get("package")==TARGET]
        self.assertEqual(len(c),1)
        self.assertIn(LABEL,c[0]["description"])
        self.assertEqual(c[0]["operation"]["verb"],"open")
        # Execute real typed selection only with a neutral fixed provider;
        # no Android input, paid model call, nor task change.
        requests=[]
        def predict(body):
            requests.append(body)
            answers={k:{"choice":next(i for i,d in q["criteria"].items() if "Open installed app" in d and LABEL in d),"confidence":.98} for k,q in body["questions"].items()}
            return {"model":"SenseNova-Decision","answers":answers}
        selected,_=nova.select(SimpleNamespace(predict=predict),snap,goal)
        self.assertEqual(selected["target"],"open")
        self.assertEqual(selected["input"],{"package":TARGET})
        self.assertIsNone(self.f.world.s.get("residentPendingAndroid"))
        self.assertEqual(len(requests),1)
