"""General delegation as a primary action and retained Room correspondence evidence."""
from copy import deepcopy
import json,threading,time,unittest
from unittest.mock import patch
import brain
import resident_context_data as context_data
import resident_grounding as grounding
import resident_interface as interface
import resident_sensorimotor as router
import resident_nova as nova
import test_resident_nova as fixture

class DirectDelegation(unittest.TestCase):
    def test_offered_schema_and_primary_decode(self):
        a={"phone":["tap","home"],"walk":["point_1"],"room_message":[]}
        route={"mode":"sensenova"}
        offered=router.offered(a,route)
        self.assertIn("delegate",offered)
        self.assertNotIn("delegate",router.offered(a,{"mode":"direct"}))
        self.assertNotIn("phone",offered)
        self.assertEqual(router.describe_delegated(route,a)["delegatedAffordances"]["androidActions"],["tap","home"])
        self.assertIn("delegate",json.dumps(interface.schema(offered,{})))
        goal={"goal":"Find the lamp","objective":"Observe the shelf"}
        dec=interface.decode({"operation":{"action":"delegate","delegation":goal}})
        self.assertEqual(dec["novaGoal"],dict(goal,state="active"))
        self.assertNotIn("delegation",dec)
        self.assertEqual(interface.decode({"operation":{"action":"delegate","delegation":dict(goal,state="paused")}})["novaGoal"]["state"],"paused")
        with self.assertRaises(ValueError):
            interface.decode({"operation":{"action":"delegate","delegation":goal},"novaGoal":{"goal":"Different"}})
        self.assertEqual(interface.decode({"operation":{"action":"think"},"novaGoal":goal})["novaGoal"],goal)

    def test_replied_input_retained_once_in_observed_context(self):
        old=context_data.room_message({"id":1,"from":"owner","text":"Find a new watering pot.","time":1})
        reply=context_data.room_message({"id":2,"from":"resident","text":"I can look.","time":2})
        ctx={"conversation":[old,reply],"ownerInputHistory":[old],
             "roomTurns":{"replyReceipts":{"1":[2]},"threads":[{"messageId":1,"state":"replied"}]}}
        body,_=brain.resident_wire({},"Editable system",deepcopy(ctx),[])
        self.assertEqual(sum(str(m["content"]).count(old["text"]) for m in body["messages"]),1)
        observed=json.loads(context_data.observation_content(body["messages"]))
        self.assertEqual(observed["retainedRoomInput"][0]["messageId"],1)
        self.assertEqual(observed["retainedRoomInput"][0]["replyMessageIds"],[2])
        self.assertEqual(observed["retainedRoomInput"][0]["quotedInput"],old["text"])
        self.assertFalse(any(isinstance(m["content"],str) and m["content"].startswith("Room message #1") for m in body["messages"]))
        fresh=context_data.room_message({"id":3,"from":"owner","text":"How far did you get?","time":3})
        ctx["incomingMessages"]=[fresh]
        body,_=brain.resident_wire({},"Editable system",deepcopy(ctx),[])
        self.assertEqual(body["messages"][-1]["content"].split("\n",1)[1],fresh["text"])
        # Explicitly deferred conversation or new arrival retains native role.
        ctx["incomingMessages"]=[]
        ctx["roomTurns"]["threads"][0]["state"]="deferred"
        body,_=brain.resident_wire({},"Editable system",deepcopy(ctx),[])
        self.assertTrue(any(isinstance(m["content"],str) and m["content"].startswith("Room message #1") for m in body["messages"]))

    def test_real_dispatch_primary_delegate_without_speech_or_body_action(self):
        f=fixture.GoalLoop("test_uninterrupted_steps_periodic_review_and_chart_feedback");f.setUp();self.addCleanup(f.doCleanups)
        made=threading.Event();new_goal={"goal":"Observe the room objects","objective":"Inspect the shelf"}
        # No worker or operation is executed by the primary local operation.
        # Actual existing brain loop and goal application still execute.
        def choose(config,metadata,**cb):
            bundle=cb["refresh"]();cb["on_dispatch"](bundle)
            if not bundle["observation"]["novaGoal"].get("goal"):
                return interface.decode({"operation":{"action":"delegate","delegation":new_goal}})
            made.set()
            return {"action":"think"}
        with patch.object(brain,"resident_parallel_capacity",return_value=1), patch.object(brain,"choose",side_effect=choose), patch.object(nova,"ready_provider",return_value=f.provider), patch.object(nova,"ensure_worker",return_value=None):
            th=threading.Thread(target=brain.loop,args=(f.s,),daemon=True);th.start()
            try:
                self.assertTrue(made.wait(5),f.s.brain)
                mind=f.w.s["residentMind"]
                self.assertEqual(mind["novaGoal"]["goal"],new_goal["goal"])
                self.assertEqual(mind["novaGoal"]["objective"],new_goal["objective"])
                self.assertEqual(mind["novaGoal"]["state"],"active")
                row=next(x for x in mind["decisions"] if x["action"]=="delegate")
                self.assertEqual(row["result"],"delegation accepted")
                self.assertIn("No direct body",row["feedback"]["meaning"])
                self.assertIsNone(f.w.s["activity"])
                self.assertEqual(f.provider.calls,[])
            finally:
                f.s.stop.set();th.join(4)
