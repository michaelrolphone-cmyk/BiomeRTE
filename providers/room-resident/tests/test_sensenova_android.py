import copy,io,json,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
from unittest.mock import patch
from world import World
import sensenova_android as nova
import phone_control as pc
import phone_tasks as tasks

class AndroidManual(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.world=World(Path(self.tmp.name)/"room.sqlite",10,portrait=True);self.addCleanup(lambda:self.world.db.close())
        self.world.autonomous_resident=True;self.world.s['phoneHeld']=True;self.world.pause(True,10)
        self.historical=tasks.fresh(9,"Historical unrelated resident task",package="org.example.reader",request=0)
        self.world.s["phoneTask"]=copy.deepcopy(self.historical)
        self.world.device.attach("fixture-1")
        self.ui=dict(package="org.example.reader",device="play",physical=False,sensitive=False,blocked="",view="a"*64,surface="b"*64,
                     bridgeInstance="bridge-one",lastOperation=None,activeOperation=None,apps=["org.example.reader",pc.PLAY],
                     catalog=["org.example.game"],internet=True,
                     nodes=[dict(label="Search",clickable=True,x=200,y=300,bounds=[100,200,300,400])])
        self.svc=SimpleNamespace(world=self.world,screen=None,screen_view=None,screen_at=None,sensenova_android_threads=set(),data=Path(self.tmp.name))
        self.pair(self.ui,11)
    def pair(self,ui,now,shade="gray"):
        cmd=self.world.handset(ui,now)["command"]
        b=io.BytesIO();Image.new("RGB",(720,1280),shade).save(b,format="JPEG")
        self.svc.screen=b.getvalue() if not ui.get("sensitive") and not ui.get("blocked") else None
        self.svc.screen_view=ui["view"] if self.svc.screen else None
        self.svc.screen_at=now
        nova.observe(self.svc,now,ui)
        return cmd
    def receipt(self,key,goal="Find blue tiles in the catalog"):
        self.svc.sensenova_android_threads.add(key)
        with self.world.lock,self.world.db:nova.write(self.world,dict(id=key,sessionId="f"*32,command=goal,status="queued",executed=False,remainingGoal=goal))
    def provider(self,payload):
        self.assertEqual(set(payload["state"]["observedViews"]),{"android"})
        self.assertNotIn("phoneTask",payload["state"]);self.assertNotIn("objects",payload["state"]);self.assertNotIn("body",payload["state"])
        self.assertLess(len(json.dumps(payload["state"])),3000)
        answers={}
        for k,q in payload["questions"].items():
            if q["type"]=="box":answers[k]={"box":{"left":.2,"top":.3,"right":.4,"bottom":.5}}
            else:answers[k]={"choice":next(i for i,v in q["criteria"].items() if v.startswith("tap #") and "Search" in v)}
        return {"model":"SenseNova-Decision","answers":answers,"providerMetrics":{"wallSeconds":.1}}
    def run(self,*a,**k):return super().run(*a,**k)
    def select(self,key="a"*32):
        self.receipt(key)
        return nova.run(self.svc,key,SimpleNamespace(predict=self.provider))
    def ack(self,op,now=13,**fields):self.world.ack(dict(id=op,ok=True,**fields),now)
    def test_native_bridge_and_correlated_refresh_without_qwen_task_mutation(self):
        row=self.select();self.assertEqual(row["status"],"pending-input",row)
        self.assertFalse(row["executed"]);self.assertEqual(row["selected"]["target"],"tap")
        cmd=self.pair(self.ui,12)
        self.assertEqual(cmd["target"],"tap");self.assertEqual(cmd["input"],{"x":200,"y":300});op=cmd["id"]
        self.ack(op)
        after=nova.status(self.svc,"a"*32);self.assertEqual(after["status"],"awaiting-observation")
        changed=dict(self.ui,view="c"*64,lastOperation=op,nodes=[dict(label="Results",clickable=True,x=200,y=300,bounds=[100,200,300,400])])
        self.pair(changed,14,"blue")
        self.assertEqual(nova.status(self.svc,"a"*32)["status"],"awaiting-observation")
        self.pair(dict(changed,afterReceipt=op),15,"blue")
        done=nova.status(self.svc,"a"*32)
        self.assertEqual(done["status"],"input-accepted");self.assertEqual(done["after"]["correlatedReceipt"],op)
        self.assertEqual(done["effect"],"post-input change observed")
        self.assertEqual(done["goalOutcome"],"unverified")
        self.assertTrue(done["observedChange"]);self.assertTrue(done["outcome"]["ok"]);self.assertEqual(self.world.s["phoneTask"],self.historical)
        self.assertTrue(self.world.s["paused"]);self.assertIsNone(self.world.s.get("residentPendingAndroid"))
    def test_recovery_proven_before_input_replays_same_native_id(self):
        row=self.select();op=self.pair(self.ui,12)["id"]
        self.world.ack(dict(id=op,ok=False,inputStarted=False,retryableBeforeInput=True,transportInterrupted=True),13)
        self.assertEqual(nova.status(self.svc,"a"*32)["status"],"recovery-pending")
        self.assertEqual(self.pair(self.ui,14)["id"],op)
        self.ack(op,15)
        self.pair(dict(self.ui,lastOperation=op,afterReceipt=op),16)
        final=nova.status(self.svc,"a"*32);self.assertEqual(final["status"],"input-accepted");self.assertEqual(len(final["dispatchHistory"]),2)
        self.assertEqual(final["effect"],"no interaction change observed")
    def test_only_pixels_changed_after_accepted_input(self):
        self.select();op=self.pair(self.ui,12)["id"];self.ack(op)
        self.pair(dict(self.ui,afterReceipt=op),14,"blue")
        done=nova.status(self.svc,"a"*32)
        self.assertEqual(done["status"],"input-accepted")
        self.assertTrue(done["visualDifference"])
        self.assertFalse(done["observedChange"])
        self.assertEqual(done["effect"],"no interaction change observed")
        self.assertEqual(done["goalOutcome"],"unverified")
    def test_issued_without_receipt_does_not_establish_delivery(self):
        self.select();op=self.pair(self.ui,12)["id"]
        nova.native_receipt(self.world,dict(id=op,target="tap",issued=True,manualAndroidCommand="a"*32),13,None)
        row=nova.status(self.svc,"a"*32)
        self.assertFalse(row["executed"])
        self.assertTrue(row["outcome"]["uncertain"])
        self.assertFalse(row["outcome"]["ok"])
    def test_uncertain_issued_receipt_never_replayed(self):
        self.select();op=self.pair(self.ui,12)["id"]
        self.world.ack(dict(id=op,ok=False,inputStarted=True,uncertain=True,transportInterrupted=True),13)
        self.assertIsNone(self.pair(dict(self.ui,lastOperation=op,afterReceipt=op),14))
        row=nova.status(self.svc,"a"*32);self.assertEqual(row["status"],"outcome-unknown");self.assertFalse(row["executed"]);self.assertTrue(row["outcome"]["uncertain"])
    def test_failed_input_and_changed_screen_do_not_teach_a_transition(self):
        import sensenova_episode
        self.select()
        op=self.pair(self.ui,12)["id"]
        self.world.ack(dict(id=op,ok=False,error="Android declined"),13)
        self.pair(dict(self.ui,view="c"*64,afterReceipt=op),14,"blue")
        row=nova.status(self.svc,"a"*32)
        self.assertEqual(row["status"],"operation-failed")
        self.assertFalse(row["executed"])
        self.assertIn("view",row["unattributedChange"])
        self.assertNotIn("observedChange",row)
        for receipt in (row,dict(row,executed=True)):
            episode=sensenova_episode.project([receipt],row["after"],row["command"])
            self.assertEqual(episode["summary"]["executedInputs"],0)
            self.assertFalse(episode["observedTransitions"])
            self.assertIsNone(episode["steps"][0]["observedEffect"]["interactionChanged"])
    def test_existing_resident_pending_input_not_overwritten(self):
        self.world.s["residentPendingAndroid"]={"id":"existing","action":"phone"}
        self.receipt("b"*32)
        row=nova.run(self.svc,"b"*32,SimpleNamespace(predict=lambda _:self.fail("provider called")))
        self.assertEqual(row["status"],"not-started");self.assertEqual(self.world.s["residentPendingAndroid"]["id"],"existing")
    def test_protected_or_mismatched_view_no_payload_or_input(self):
        self.svc.screen_view="x"*64
        self.receipt("b"*32)
        row=nova.run(self.svc,"b"*32,SimpleNamespace(predict=lambda _:self.fail("provider called")))
        self.assertEqual(row["status"],"not-started")
        self.pair(dict(self.ui,sensitive=True,blocked="authentication"),12)
        self.receipt("c"*32)
        row=nova.run(self.svc,"c"*32,SimpleNamespace(predict=lambda _:self.fail("provider called")))
        self.assertEqual(row["status"],"not-started")
    def test_raw_bbox_current_pixel_coordinate_and_swipe_endpoints(self):
        self.receipt("c"*32)
        def model(payload):
            answers={}
            for k,q in payload["questions"].items():
                if q["type"]=="box":
                    answers[k]={"box":{"left":.1,"top":.2,"right":.3,"bottom":.4} if k=="start" else {"left":.7,"top":.6,"right":.9,"bottom":.8}}
                else:answers[k]={"choice":next(i for i,v in q["criteria"].items() if v=="swipe")}
            return {"answers":answers}
        row=nova.run(self.svc,"c"*32,SimpleNamespace(predict=model))
        self.assertEqual(row["status"],"pending-input",row)
        cmd=self.pair(self.ui,12)
        self.assertEqual(cmd["input"],dict(x=200,y=300,x2=800,y2=700))
    def raw(self):
        snapshot=nova.capture(self.svc,11)
        operation=dict(target="tap",input=dict(x=200,y=300),view=self.ui["view"],control=None,visual=True)
        self.receipt("d"*32);nova.update(self.world,"d"*32,status="evaluating",selected=operation)
        return snapshot,operation
    def test_dynamic_pixels_keep_stable_native_mapping(self):
        snapshot,operation=self.raw();self.pair(self.ui,12,"blue")
        op=nova.admit(self.svc,"d"*32,operation,snapshot,12)
        row=nova.read(self.world,"d"*32)
        self.assertNotEqual(row["admitted"]["screenSHA256"],snapshot["meta"]["screenSHA256"])
        self.assertEqual(row["admitted"]["screenSize"],[720,1280])
        self.assertEqual(self.pair(self.ui,13)["id"],op)
    def test_raw_changed_mapping_not_executed(self):
        snapshot,operation=self.raw()
        for changed in (dict(self.ui,view="c"*64),dict(self.ui,package="org.other.app"),dict(self.ui,surface="c"*64)):
            self.pair(changed,12)
            with self.assertRaisesRegex(ValueError,"(?:interaction view or|focused surface or) coordinate mapping changed"):
                nova.admit(self.svc,"d"*32,operation,snapshot,12)
            self.assertIsNone(self.world.s.get("residentPendingAndroid"))
        self.pair(self.ui,13)
        b=io.BytesIO();Image.new("RGB",(1280,720),"gray").save(b,format="JPEG");self.svc.screen=b.getvalue()
        with self.assertRaisesRegex(ValueError,"coordinate mapping changed"):nova.admit(self.svc,"d"*32,operation,snapshot,13)
    def test_unavailable_after_model_selection_waits_for_same_mapping(self):
        self.receipt("e"*32)
        def choose(provider,snapshot,goal):
            self.pair(dict(self.ui,blocked="unavailable",sensitive=True),12)
            return dict(target="tap",input=dict(x=200,y=300),view=self.ui["view"],control=None,visual=True),[]
        with patch.object(nova,"select",side_effect=choose),patch.object(nova.time,"sleep",side_effect=lambda _:self.pair(self.ui,13,"blue")):
            row=nova.run(self.svc,"e"*32,SimpleNamespace())
        self.assertEqual(row["status"],"pending-input")
        self.assertEqual(self.pair(self.ui,14)["id"],row["operationId"])
    def test_unavailable_after_accepted_input_retains_receipt_no_replay(self):
        self.select();op=self.pair(self.ui,12)["id"];self.ack(op)
        self.assertIsNone(self.pair(dict(self.ui,blocked="unavailable",sensitive=True,afterReceipt=op),14))
        pending=nova.status(self.svc,"a"*32);self.assertEqual(pending["status"],"awaiting-observation")
        self.assertEqual(pending["correlatedUnavailableReceipt"],op)
        self.assertIsNone(self.pair(dict(self.ui,lastOperation=op),15,"blue"))
        row=nova.status(self.svc,"a"*32);self.assertEqual(row["status"],"input-accepted");self.assertEqual(row["after"]["recoveredAfterReceipt"],op)
        self.assertEqual(row["effect"],"unknown")
        self.assertEqual(len(row["dispatchHistory"]),1)
    def test_actual_protected_after_receipt_not_forwarded(self):
        self.select();op=self.pair(self.ui,12)["id"];self.ack(op)
        self.assertIsNone(self.pair(dict(self.ui,blocked="authentication",sensitive=True,afterReceipt=op),14))
        row=nova.status(self.svc,"a"*32)
        self.assertEqual(row["status"],"protected-observation");self.assertIsNone(row["after"]["screenSHA256"]);self.assertIsNone(row["after"]["package"])
    def test_literal_text_candidates_generic_not_hardcoded(self):
        self.assertEqual(nova.text_candidates("Find blue tiles in the catalog"),[])
        goal='Find explicitly supplied “blue tiles” in the catalog'
        self.assertEqual(nova.text_candidates(goal),["blue tiles"])
        self.assertIn("blue tiles",[x["operation"]["text"] for x in nova.arguments("store",self.ui,goal) if "text" in x["operation"]])
        with self.assertRaises(ValueError):
            nova.authorize_measured_operation(dict(self.ui,nodes=[dict(label="Buy $2.99",clickable=True,x=200,y=300,bounds=[100,200,300,400])]),"tap",dict(x=200,y=300))
    def test_owner_routes(self):
        import lan
        base="/api/sensenova/android/command"
        self.assertEqual(lan.owner_route("POST",base),"owner")
        self.assertEqual(lan.owner_route("GET",base+"/"+"f"*32),"owner")
        self.assertEqual(lan.owner_route("GET","/api/sensenova/android"),"owner")
        self.assertIsNone(lan.owner_route("GET",base))


class AndroidOwnerHTTPS(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_lan import ProxyTests
        cls.call=ProxyTests.call;cls.local_request=ProxyTests.local_request
        ProxyTests.setUpClass.__func__(cls)
    def test_manual_android_owner_auth(self):
        from unittest.mock import patch
        command="/api/sensenova/android/command";result=command+"/"+("a"*32)
        for verb,path,body in (("POST",command,"{}"),("GET",result,None),("GET","/api/sensenova/android",None)):
            for role in (None,"phone","renderer"):self.assertEqual(self.call(path,role,body,verb)[0],401)
            for role in ("phone","renderer"):self.assertEqual(self.local_request(verb,path,role,body)[0],403)
        with patch("sensenova_android.submit",return_value={"status":"queued","executed":False}) as submit:
            self.assertEqual(self.call(command,body="{}")[0],200);submit.assert_called_once()
        with patch("sensenova_android.status",return_value={"status":"operation-complete"}) as status:
            self.assertEqual(self.call(result)[0],200);status.assert_called_once()
        with patch("sensenova_android.readiness",return_value={"matched":True}) as ready:
            self.assertEqual(self.call("/api/sensenova/android")[0],200);ready.assert_called_once()
        self.assertEqual(self.call(command,body="{}",Origin="https://foreign.invalid")[0],403)

if __name__=="__main__":unittest.main()
