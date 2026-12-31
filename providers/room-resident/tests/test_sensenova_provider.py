import base64,io,sqlite3,threading,unittest
from unittest.mock import patch
from types import SimpleNamespace
from PIL import Image
import sensenova_provider as model

def image_bytes():
 b=io.BytesIO();Image.new("RGB",(3,3),"blue").save(b,format="PNG");return b.getvalue()

def observation():
 return dict(available={"walk":["desk","window"],"room_message":["Room chat"],"phone":["tap","back","type"]},
             android=dict(package="org.example.fixture",nodes=[dict(x=320,y=450,label="Neutral control",clickable=True)]),
             roomTurns=dict(latestOwnerMessageId=6),conversation=[{"text":"not part of the shadow payload"}])

class Provider(unittest.TestCase):
 def test_dynamic_action_choice_exact_id(self):
  obs=observation();payload,candidates=model.build_request(obs,"Choose next action")
  selected=next(k for k,v in candidates.items() if v["operation"].get("input")=={"x":320,"y":450})
  self.assertIn(selected,payload["questions"]["choice_0"]["criteria"])
  self.assertNotIn("conversation",payload["state"])
  mock=SimpleNamespace(predict=lambda req:{"model":model.MODEL,"answers":{"choice_0":{"choice":selected,"probabilities":{selected:.8},"confidence":.5}}})
  reply=model.assess(mock,obs,"Choose next action")
  self.assertEqual(reply["selected"]["operation"],candidates[selected]["operation"])
  self.assertTrue(reply["advisory"])
 def test_never_accept_unknown_or_other_group_id(self):
  _,candidates=model.build_request(observation(),"Choose")
  with self.assertRaises(ValueError):model.interpret_response({"answers":{"choice_0":{"choice":"fake"}}},"choice",candidates)
 def test_provider_option_limit_never_discards_candidates(self):
  obs={"available":{"walk":[str(i) for i in range(300)]}}
  payload,candidates=model.build_request(obs,"Choose")
  self.assertEqual(len(candidates),300)
  self.assertEqual([len(q["criteria"]) for q in payload["questions"].values()],[255,45])
  answers={k:{"choice":next(iter(q["criteria"]))} for k,q in payload["questions"].items()}
  reply=model.interpret_response({"answers":answers},"choice",candidates)
  self.assertEqual(len(reply["finalists"]),2)
  self.assertNotIn("selected",reply)
 def test_two_observed_views_and_protected_surface(self):
  obs=observation();img=image_bytes()
  payload,_=model.build_request(obs,"Which action fits?",images={"room":img,"android":img})
  self.assertEqual(set(payload["state"]["observedViews"]),{"room","android"})
  self.assertEqual(len(payload["assets"]),2)
  obs["android"]["sensitive"]=True
  payload,candidates=model.build_request(obs,"Which action fits?",images={"room":img,"android":img})
  self.assertNotIn("android",payload["state"]["observedViews"])
  self.assertFalse(any(c["operation"].get("input") for c in candidates.values()))
 def test_bbox_and_verify_are_advisory(self):
  payload,c=model.build_request(observation(),"Locate blue square","bbox",images={"room":image_bytes()})
  self.assertEqual(payload["questions"]["result"]["type"],"box")
  result=model.interpret_response({"answers":{"result":{"box":{"left":.1,"top":.2,"right":.5,"bottom":.6},"confidence":.9}}},"bbox",c)
  self.assertEqual(result["center1000"],{"x":300,"y":400})
  payload,c=model.build_request(observation(),"Is the page open?","verify")
  self.assertEqual(payload["questions"]["result"]["type"],"noul")
  self.assertEqual(model.interpret_response({"answers":{"result":{"noul":.7}}},"verify",c)["probabilityTrue"],.7)
  with self.assertRaises(ValueError):model.interpret_response({"answers":{"result":{"noul":2}}},"verify",c)
 def test_disabled_provider_never_starts_or_connects(self):
  with patch("sensenova_provider.subprocess.run") as proc,patch("sensenova_provider.build_opener") as net:
   for mode in ("cli","http"):
    with self.assertRaisesRegex(RuntimeError,"disabled"):model.LocalDecisionProvider(mode=mode).predict({})
   proc.assert_not_called();net.assert_not_called()
  with self.assertRaises(ValueError):model.LocalDecisionProvider(endpoint="http://external.invalid:18777")
 def test_reuse_existing_observed_room_and_android_views(self):
  now=100;img=image_bytes();obs=observation()
  db=sqlite3.connect(":memory:")
  self.addCleanup(db.close)
  world=SimpleNamespace(lock=threading.RLock(),db=db,s={"roomRevision":"r"},
      observe=lambda t:obs,device=SimpleNamespace(current=lambda t:obs["android"],live_observation=lambda:True))
  obs["android"]["view"]="v"
  service=SimpleNamespace(world=world,screen=img,screen_view="v",screen_at=20,eye=img,eye_revision="r",eye_at=10)
  observed,images=model.capture_shadow_snapshot(service,now)
  self.assertEqual(images,{"room":img,"android":img})
  self.assertEqual(observed["shadowViews"]["room"]["ageSeconds"],90)
  self.assertEqual(observed["shadowViews"]["android"]["ageSeconds"],80)
  payload,_=model.build_request(observed,"Choose",images=images)
  self.assertEqual(payload["state"]["shadowViews"]["room"]["observedAt"],10)
  service.screen_view="outdated"
  self.assertEqual(model.capture_shadow_snapshot(service,now)[1],{"room":img})
  service.screen_view="v";service.eye_revision="outdated"
  self.assertEqual(model.capture_shadow_snapshot(service,now)[1],{"android":img})
  service.eye_revision="r";obs["android"]["sensitive"]=True
  self.assertEqual(model.capture_shadow_snapshot(service,now)[1],{"room":img})
if __name__=="__main__":unittest.main()
