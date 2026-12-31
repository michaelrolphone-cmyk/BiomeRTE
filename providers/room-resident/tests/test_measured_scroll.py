"""Measured native scroll container protocol, no real device or model call."""
import copy
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
from android import handset, interaction_proof, scroll_regions
import phone_control as pc
import sensenova_android as nova
from world import World

PACKAGE="org.example.reader"
COMPONENT=PACKAGE+"/.Main"

def jpeg(color="gray"):
    out=io.BytesIO()
    Image.new("RGB",(720,1280),color).save(out,format="JPEG")
    return out.getvalue()

def xml(actions="down,forward",protected="",extra=""):
    controls="".join(f'<node package="{PACKAGE}" class="android.widget.Button" text="Item {i}" clickable="true" enabled="true" visible-to-user="true" bounds="[20,{50+i*16}][180,{65+i*16}]"/>' for i in range(60))
    return (f'<hierarchy focus-kind="resumed-activity" focused-package="{PACKAGE}" '
            f'focused-window="15" window-type="1" resumed-component="{COMPONENT}" rotation="0" protected="{protected}">'
            f'<node package="{PACKAGE}" class="androidx.recyclerview.widget.RecyclerView" resource-id="{PACKAGE}:id/list" '
            f'scrollable="true" scroll-actions="{actions}" enabled="true" visible-to-user="true" bounds="[0,200][720,1200]"/>'
            +controls+extra+"</hierarchy>").encode()

def ui(actions="down,forward",protected="",extra=""):
    # Actual bridge parser and resident normalization, exact joined window.
    raw=handset.observation(Mock(side_effect=AssertionError("No native command")),COMPONENT,None,
                            capture=(COMPONENT,720,1280,xml(actions,protected,extra),jpeg()))
    raw.update(device="physical",physical=True,captureState="current",apps=[PACKAGE],catalog=[],
               internet=True,bridgeInstance="fixture")
    return pc.observation(raw)


class MeasuredScroll(unittest.TestCase):
    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"),"Java capture compiler unavailable")
    def test_native_reflection_uses_actual_named_platform_action_ids(self):
        # Deliberately different numeric IDs prove the capture discovers
        # platform fields and actual action list (including partial old APIs).
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            api=root/"android/view/accessibility/AccessibilityNodeInfo.java"
            api.parent.mkdir(parents=True)
            api.write_text("""package android.view.accessibility;
public class AccessibilityNodeInfo {
  public static class AccessibilityAction {
    final int id; AccessibilityAction(int id){ this.id=id; }
    public int getId(){ return id; }
    public static final AccessibilityAction ACTION_SCROLL_DOWN=new AccessibilityAction(711);
    public static final AccessibilityAction ACTION_SCROLL_FORWARD=new AccessibilityAction(991);
    public static final AccessibilityAction OTHER=new AccessibilityAction(812);
  }
}""")
            fixture=root/"ScrollFixture.java"
            fixture.write_text("""import java.util.*;
import android.view.accessibility.AccessibilityNodeInfo.AccessibilityAction;
public class ScrollFixture {
  public static class Node {
    public List<AccessibilityAction> getActionList(){
      return Arrays.asList(AccessibilityAction.ACTION_SCROLL_DOWN,
                           AccessibilityAction.OTHER,AccessibilityAction.ACTION_SCROLL_FORWARD);
    }
  }
  public static void main(String[] args) throws Exception {
    if(!"down,forward".equals(RoomCapture.scrollActions(new Node())))throw new AssertionError("action identity");
  }
}""")
            native=Path(__file__).resolve().parents[1]/"android/RoomCapture.java"
            subprocess.run(["javac","--release","11","-d",str(root),str(api),str(native),str(fixture)],
                           check=True,capture_output=True,timeout=60)
            subprocess.run(["java","-cp",str(root),"ScrollFixture"],check=True,capture_output=True,timeout=20)

    def test_unlabelled_scroll_region_survives_native_node_budget_and_protection(self):
        current=ui()
        self.assertEqual(len(current["nodes"]),48)
        self.assertEqual(len(current["scrollRegions"]),1)
        region=current["scrollRegions"][0]
        self.assertEqual(region["nativeActions"],["down","forward"])
        self.assertEqual(region["bounds"],[0,156,1000,938])
        self.assertTrue(region["scrollable"])
        self.assertNotIn("scrollRegions",ui(protected="credential-field"))
        self.assertNotIn("scrollRegions",pc.observation(dict(current,captureState="transition")))

    def test_native_direction_optional_raw_swipe_and_unknown_axis(self):
        current=ui()
        options=nova.options(current,resident=True)
        measured=[r for r in options if r["operation"].get("scrollRegion")]
        self.assertEqual(len(measured),1)
        self.assertIn("Scroll content down (finger swipe up)",measured[0]["description"])
        self.assertTrue(any(r["operation"]==dict(verb="swipe",index=-1) for r in options))
        binding=measured[0]["operation"]["scrollRegion"]
        region,gesture=scroll_regions.resolve(current,binding)
        self.assertEqual(gesture,dict(x=500,y=742,x2=500,y2=351))
        unknown=scroll_regions.options(ui(actions="forward"))
        self.assertEqual({r[0]["fingerDirection"] for r in unknown},{"up","down","left","right"})
        self.assertTrue(all("axis not specified" in desc for _,desc in unknown))

    def test_fresh_binding_proof_rejects_region_direction_and_surface_changes(self):
        current=ui();binding=scroll_regions.options(current)[0][0]
        region,data=scroll_regions.resolve(current,binding)
        frame=jpeg()
        proof=interaction_proof.create(current,frame,"swipe",data,scroll=binding)
        self.assertEqual(proof["scrollRegion"],binding)
        self.assertEqual(interaction_proof.verify(proof,current,frame,"swipe",data)["status"],"verified")
        self.assertNotIn(region["label"],json.dumps(proof))
        changed=copy.deepcopy(current);changed["scrollRegions"][0]["bounds"][3]-=50
        for target in (ui(actions="up"),changed,dict(current,scrollRegions=[]),dict(current,surface="f"*64)):
            self.assertEqual(interaction_proof.verify(proof,target,frame,"swipe",data)["status"],"rejected")
        # Exact native region identity is authoritative for this bound
        # directional swipe, as for a measured actionable tap. Animation
        # in the corridor alone is not a different target.
        animated=jpeg("red")
        check=interaction_proof.verify(proof,current,animated,"swipe",data)
        self.assertEqual(check["status"],"verified",check)
        self.assertEqual(check["scrollRegion"],binding)
        self.assertNotEqual(check["selectedTargetSHA256"],check["currentTargetSHA256"])
        self.assertEqual(check["selectedControlsSHA256"],check["currentControlsSHA256"])
        # Unbound gestures cannot borrow the measured region's authority.
        raw=interaction_proof.create(current,frame,"swipe",data)
        self.assertEqual(interaction_proof.verify(raw,current,animated,"swipe",data)["status"],"rejected")
        # Newly competing actionable controls in the actual corridor,
        # changed direction, protected/focused surfaces and missing images
        # continue to reject, independently of animated pixels.
        overlay=dict(label="Covering action",x=500,y=500,bounds=[400,350,600,650],clickable=True)
        for target in (dict(current,nodes=current["nodes"]+[overlay]),
                       dict(current,sensitive=True),
                       dict(current,focusWindow=dict(current["focusWindow"],protection="credential-field")),
                       dict(current,focusWindow=dict(current["focusWindow"],windowId=16))):
            self.assertEqual(interaction_proof.verify(proof,target,animated,"swipe",data)["status"],"rejected")
        changed_binding=dict(proof,scrollRegion=dict(binding,fingerDirection="down"))
        self.assertEqual(interaction_proof.verify(changed_binding,current,animated,"swipe",data)["status"],"rejected")
        self.assertEqual(interaction_proof.verify(proof,current,None,"swipe",data)["status"],"rejected")

    def test_actual_native_window_recheck_of_bound_scroll(self):
        current=ui();binding=scroll_regions.options(current)[0][0]
        _,data=scroll_regions.resolve(current,binding)
        frame=jpeg()
        native_proof=interaction_proof.create(current,frame,"swipe",data,scroll=binding)
        command=dict(target="swipe",input=data,view=current["view"],interactionProof=native_proof)
        class Native:
            mode="physical";physical=True
            def __init__(self):self.capture_stream=Mock()
            def adb(self,*args,**kw):raise AssertionError("No native input requested")
        phone=Native()
        phone.capture_stream.verify_frame.return_value=(COMPONENT,720,1280,xml(),jpeg("red"))
        evidence={}
        self.assertEqual(handset.verify_window(phone.adb,current,COMPONENT,command=command,evidence=evidence),COMPONENT)
        self.assertEqual(evidence["status"],"verified")
        self.assertNotEqual(evidence["selectedTargetSHA256"],evidence["currentTargetSHA256"])
        phone.capture_stream.verify_frame.return_value=(COMPONENT,720,1280,xml(actions="up"),frame)
        with self.assertRaisesRegex(handset.Declined,"scroll region or direction changed"):
            handset.verify_window(phone.adb,current,COMPONENT,command=command,evidence=evidence)

    def test_actual_selector_and_native_admission_use_measured_region_without_box_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            world=World(Path(tmp)/"room.sqlite",10,portrait=True)
            self.addCleanup(world.db.close)
            world.autonomous_resident=True;world.s["phoneHeld"]=True;world.pause(True,10)
            world.device.attach("fixture")
            current=ui();current.update(capturedAt=11,receivedAt=11,frameSequence=1)
            screen=jpeg()
            world.handset(current,11)
            service=SimpleNamespace(world=world,screen=screen,screen_view=current["view"],screen_at=11,eye=None,data=Path(tmp))
            nova.observe(service,11,current)
            snapshot=nova.capture(service,11)
            calls=[]
            def predict(payload):
                calls.append(payload)
                self.assertIn("scrollRegions",payload["state"]["android"])
                q=payload["questions"]["choice_0"]
                self.assertEqual(q["type"],"choice")
                matches=[k for k,v in q["criteria"].items() if v.startswith("Scroll content down (finger swipe up)")]
                self.assertEqual(len(matches),1)
                return dict(answers={"choice_0":dict(choice=matches[0])})
            selected,stages=nova.select(SimpleNamespace(predict=predict),snapshot,"Inspect more of this list")
            self.assertEqual(len(calls),1) # no invented two-box endpoints
            self.assertEqual(selected["target"],"swipe")
            self.assertEqual(selected["visualMapping"]["source"],"measured-scroll-region")
            self.assertEqual(selected["input"],dict(x=500,y=742,x2=500,y2=351))
            self.assertFalse(selected["visual"])
            self.assertIsNone(selected["control"])
            _,meta=nova.validate_input(service,selected,snapshot,11)
            self.assertEqual(meta["interactionValidation"]["status"],"verified")
            self.assertEqual(meta["interactionProof"]["scrollRegion"],selected["scrollRegion"])


if __name__=="__main__":
    unittest.main()
