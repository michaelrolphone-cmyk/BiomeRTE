import copy,io,json,time,unittest
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import sensenova_episode as episode
import sensenova_android as android

def point(view,frame,package="org.neutral.app",**fields):
    return dict(device="play",package=package,view=view*64,screenSHA256=frame*64,matched=True,screenSize=[720,1280],**fields)

def receipt(key,prior,before,admitted,after,**kw):
    out=dict(id=key,continueFrom=prior,command="Find the green tile",status="operation-complete",
             executed=True,selected={"target":"tap","input":{"x":300,"y":600},"visual":True},
             before=before,admitted=admitted,after=after,
             outcome={"ok":True,"uncertain":False,"notExecuted":False},
             actualResult="Android bridge accepted tap",decisions=[dict(kind="choice",advice=dict(
                 selected={"id":"x"},finalists=[dict(candidate={"id":"x","description":"tap visual coordinates"},probabilities={"x":.3},confidence=.4)])),
                 dict(kind="bbox",boxes=[{"box":{"x1":.1,"x2":.5,"y1":.4,"y2":.8},"confidence":.1}])])
    out.update(kw);return out

class GoalEpisode(unittest.TestCase):
    def test_repeated_two_screen_trajectory_with_actual_effects(self):
        a,b=point("a","1"),point("b","2")
        r=[receipt("r1",None,a,a,b),receipt("r2","r1",b,b,a),
           receipt("r3","r2",a,a,b),receipt("r4","r3",b,b,a)]
        r[1]["selected"]={"target":"back"};r[3]["selected"]={"target":"back"}
        chain,integrity=episode.ancestry({x["id"]:x for x in r}.get,"r4")
        self.assertEqual(chain,r);self.assertEqual(integrity,"complete")
        projection=episode.project(chain,a,"Find the green tile",integrity)
        self.assertEqual(projection["summary"]["priorSteps"],4)
        self.assertEqual(projection["summary"]["executedInputs"],4)
        self.assertEqual(projection["summary"]["currentViewVisits"],3)
        self.assertEqual({(e["from"],e["to"],e["executedCount"]) for e in projection["observedTransitions"]},{("v1","v2",2),("v2","v1",2)})
        self.assertEqual([x["step"] for x in projection["steps"]],[1,2,3,4])
        self.assertEqual(projection["steps"][0]["decisionEvidence"][1]["confidence"],.1)
        self.assertEqual(projection["steps"][0]["decisionEvidence"][0]["selectedProbability"],.3)
        self.assertIn("Unverified",projection["summary"]["goalOutcome"])
    def test_animation_before_input_and_later_view_not_credited(self):
        before,admitted,after,latest=point("a","1"),point("a","2"),point("a","2"),point("b","3")
        r=receipt("r1",None,before,admitted,after)
        p=episode.project([r],latest,r["command"])
        s=p["steps"][0]
        self.assertEqual(s["beforeInputChange"],{"interactionChanged":False,"pixelsChanged":True})
        self.assertEqual(s["observedEffect"],{"interactionChanged":False,"pixelsChanged":False})
        self.assertEqual(s["betweenReceiptAndNextObservation"],{"interactionChanged":True,"pixelsChanged":True})
        self.assertEqual(s["after"]["view"],"v1");self.assertEqual(p["latest"]["view"],"v2")
        self.assertIn("unattributed",s["nextObservationAttribution"]);self.assertEqual(p["summary"]["unattributedLaterChanges"],1)
        self.assertEqual(p["summary"]["knownOwnerInterventions"],0)
    def test_uncertain_protected_and_owner_intervention_not_attributed(self):
        a=point("a","1")
        r=receipt("r1",None,a,a,{"protected":True,"matched":False,"blocked":"authentication"},status="protected-observation",
                  outcome={"ok":True,"uncertain":False,"manualIntervened":True})
        q=receipt("r2","r1",a,None,None,status="not-started",executed=False,outcome=None,actualResult=None)
        p=episode.project([r,q],a,r["command"])
        self.assertEqual(p["summary"]["knownOwnerInterventions"],1)
        self.assertTrue(p["steps"][0]["ownerInterventionRecorded"])
        self.assertIsNone(p["steps"][0]["after"]["view"]);self.assertTrue(p["steps"][0]["after"]["protected"])
        self.assertFalse(p["steps"][1]["executed"]);self.assertIsNone(p["steps"][1]["observedEffect"]["interactionChanged"])
    def test_long_history_compacted_but_full_counts_and_current_relevance(self):
        rows=[];a,b,c=point("a","1"),point("b","2"),point("c","3")
        for i in range(240):
            old=rows[-1]["id"] if rows else None
            x,y=(a,b) if i%2==0 else (b,a)
            rows.append(receipt(str(i),old,x,x,y))
        rows[-1]["selected"]={"target":"back"};original=copy.deepcopy(rows)
        p=episode.project(rows,a,"Find the green tile",target_bytes=3800)
        self.assertEqual(rows,original);self.assertEqual(p["summary"]["priorSteps"],240)
        self.assertEqual(p["summary"]["currentViewVisits"],121)
        self.assertGreater(p["omittedSteps"],0);self.assertEqual(p["steps"][-1]["step"],240)
        self.assertTrue(any(x["step"]<240 for x in p["steps"]))
        self.assertTrue(any(e["executedCount"]>100 for e in p["observedTransitions"]))
        self.assertLess(len(episode.encoded(p).encode()),4700)
    def test_exact_ancestry_not_matching_unrelated_text_or_missing_records(self):
        a=point("a","1");r=receipt("first",None,a,a,a);other=receipt("other",None,a,a,a)
        db={"first":r,"other":other,"last":receipt("last","first",a,a,a)}
        chain,integrity=episode.ancestry(db.get,"last");self.assertEqual([x["id"] for x in chain],["first","last"])
        db["first"]["continueFrom"]="absent";chain,integrity=episode.ancestry(db.get,"last")
        self.assertEqual(integrity,"missing-receipt");self.assertEqual(len(chain),2)

class ActualOwnerEpisode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_lan import ProxyTests
        cls.call=ProxyTests.call;cls.local_request=ProxyTests.local_request
        ProxyTests.setUpClass.__func__(cls)
    def test_actual_owner_http_continuation_sends_relevant_multi_step_history(self):
        service=self.resident;w=service.world
        w.s['phoneHeld']=True;w.pause(True,time.time())
        w.device.attach("neutral-episode")
        base=dict(package="org.neutral.app",device="play",physical=False,sensitive=False,blocked="",surface="s"*64,
                  bridgeInstance="neutral-bridge",lastOperation=None,activeOperation=None,apps=["org.neutral.app"],
                  catalog=[],internet=True,nodes=[dict(label="Open tile",clickable=True,x=200,y=300,bounds=[100,200,300,400])])
        def pair(view,shade,**extra):
            now=time.time();ui=dict(base,view=view*64,**extra)
            with w.lock,w.db:
                c=w.handset(ui,now)["command"]
                out=io.BytesIO();Image.new("RGB",(720,1280),shade).save(out,format="JPEG")
                service.screen=out.getvalue();service.screen_view=ui["view"];service.screen_at=now
                android.observe(service,now,ui)
            return c
        pair("a","gray")
        payloads=[]
        class MockProvider:
            def __init__(self,data,session_id):self.id=session_id
            def state(self):return {"status":"ready"}
            def predict(self,payload):
                payloads.append(payload)
                return {"model":"SenseNova-Decision","answers":{
                    k:{"choice":next(i for i,v in q["criteria"].items() if v.startswith("tap #") and "Open tile" in v)}
                    for k,q in payload["questions"].items()}}
        ids=["1"*32,"2"*32,"3"*32]
        def wait(key,status):
            until=time.monotonic()+5
            while time.monotonic()<until:
                row=android.status(service,key)
                if row["status"]==status:return row
                if row["status"] in android.TERMINAL:self.fail(row)
                time.sleep(.01)
            self.fail("neutral native action did not reach "+status)
        with patch("sensenova_android.remote.RemoteDecisionProvider",MockProvider), patch("resident_sleep.asleep",return_value=False):
            for i,key in enumerate(ids):
                body={"sessionId":"a"*32,"commandId":key}
                if i==0:body["command"]="Find the green tile"
                else:body["continueFrom"]=ids[i-1]
                result=self.call("/api/sensenova/android/command",body=json.dumps(body),verb="POST")
                self.assertEqual(result[0],200,result)
                pending=wait(key,"pending-input")
                current="a" if i%2==0 else "b";other="b" if i%2==0 else "a"
                op=pair(current,"gray" if current=="a" else "blue")["id"]
                w.ack(dict(id=op,ok=True),time.time())
                pair(other,"gray" if other=="a" else "blue",afterReceipt=op)
                row=android.status(service,key);self.assertEqual(row["status"],"operation-complete")
            seen=payloads[-1]["state"]["goalEpisode"]
            self.assertEqual(seen["summary"]["priorSteps"],2)
            self.assertEqual(seen["summary"]["currentViewVisits"],2)
            self.assertEqual([x["receipt"] for x in seen["steps"]],ids[:2])
            self.assertEqual(android.status(service,ids[-1])["episodeContext"],seen)
            self.assertTrue(all(x["executed"] for x in seen["steps"]))
            self.assertEqual(len(payloads),3)
            self.assertTrue(w.s["paused"])
