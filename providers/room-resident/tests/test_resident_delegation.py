"""Exact native goal/Android entry-point tests using isolated neutral World data."""
import json
from types import SimpleNamespace
import unittest
import resident_nova as nova
import resident_delegation as handoff
import resident_interface
import sensenova_android as android
import test_resident_nova_feedback as fixture

class ObjectiveHandoff(unittest.TestCase):
    setUp=fixture.Delegation.setUp
    pair=fixture.Delegation.pair
    view=fixture.Delegation.view

    def edit(self,**fields):
        with self.w.lock,self.w.db:
            result=nova.apply(self.w,fields,{"novaGoal":self.view()},"neutral-local-thought",self.now)
            self.w.persist()
            return result

    def select(self,prefix):
        def predict(body):
            self.calls.append(body)
            answers={}
            for k,q in body["questions"].items():
                match=[i for i,label in q["criteria"].items() if label.startswith(prefix)]
                self.assertEqual(len(match),1,(prefix,q["criteria"]))
                answers[k]={"choice":match[0],"confidence":.75}
            return {"answers":answers,"transportMetrics":{"requestId":"neutral-request","decisionTraceId":"neutral-trace","wallSeconds":.2}}
        return nova.step(self.s,SimpleNamespace(predict=predict))

    def test_meaningful_objective_bound_open_actual_receipt_and_next_revision(self):
        target="org.example.clock"
        self.ui["apps"].append(target)
        self.pair(self.ui)
        note=self.w.db.execute("INSERT INTO vault_notes(title,kind,body,stamp) VALUES('Private notes','skill','PRIVATE NOTE BODY MUST STAY LOCAL',1)").lastrowid
        self.edit(goal="Set up a useful study timer",objective="Open the installed clock application",
                  targetPackage=target,proceduralGuidance="Opening the installed app does not require seeing its icon.",
                  knowledgeRefs=[note,note+1000])
        before=self.view();self.assertEqual(before["knowledgeRefs"],[note])
        self.assertEqual(before["unresolvedKnowledgeRefs"],[note+1000])
        self.assertEqual(self.select("Open installed app "+target),"started")
        self.assertEqual(len(self.calls),1)
        body=self.calls[-1];episode=body["state"]["goalEpisode"]
        self.assertEqual(episode["objective"],"Open the installed clock application")
        self.assertEqual(episode["proceduralGuidance"],"Opening the installed app does not require seeing its icon.")
        self.assertNotIn("PRIVATE NOTE BODY",json.dumps(body));self.assertNotIn("knowledgeRefs",json.dumps(body))
        self.assertTrue(body["state"]["android"]["inventory"]["desiredPackage"]["listedInstalled"])
        self.assertFalse(body["state"]["android"]["inventory"]["desiredPackage"]["foreground"])
        cmd=self.pair(self.ui);self.assertEqual((cmd["target"],cmd["input"]),("open",{"package":target}))
        self.now+=1;self.w.ack({"id":cmd["id"],"ok":True},self.now)
        successor=dict(self.ui,package=target,view="b"*64,afterReceipt=cmd["id"],
                       nodes=[dict(label="Timer",clickable=True,x=500,y=320,bounds=[400,200,600,400])])
        self.assertIsNone(self.pair(successor))
        self.assertEqual(self.select("Current intermediate objective visibly achieved"),"yielded")
        after=self.view();last=after["review"]["results"][-1]
        self.assertEqual(last["status"],"objective-reported-complete")
        self.assertEqual(last["objectiveOutcome"],"model-reported; unverified")
        self.assertEqual(last["goalOutcome"],"unverified")
        self.assertFalse(last["executed"])
        self.assertEqual(before["id"],after["id"])
        self.assertEqual(self.select("Android Home"),"idle")
        self.edit(objective="Display the timer controls",state="active")
        next_goal=self.view()
        self.assertEqual(next_goal["id"],before["id"])
        self.assertEqual(next_goal["revision"],before["revision"]+1)
        self.assertEqual(next_goal["goal"],before["goal"])
        self.assertEqual(next_goal["state"],"active")
        self.assertEqual(self.select("tap #"),"started")
        cmd2=self.pair(successor);self.assertEqual(cmd2["target"],"tap")
        records=[json.loads(row[0]) for row in self.w.db.execute("SELECT body FROM resident_experience_events") if "neutral-request" in row[0]]
        self.assertTrue(any(r.get("modelReceipts",[{}])[0].get("decisions") for r in records))
        self.assertTrue(any(r.get("objective")=="Open the installed clock application" for r in records))

    def test_unlisted_hint_never_fabricates_direct_app_choice(self):
        self.edit(goal="Organize a collection",objective="Reach the launcher",
                  targetPackage="not.installed.hint",proceduralGuidance="Home shows the launcher.")
        self.assertEqual(self.select("Android Home"),"started")
        body=self.calls[-1]
        self.assertFalse(body["state"]["android"]["inventory"]["desiredPackage"]["listedInstalled"])
        self.assertFalse(any("Open installed app not.installed.hint" in s for q in body["questions"].values() for s in q["criteria"].values()))
        cmd=self.pair(self.ui);self.assertEqual(cmd["target"],"home")
        # No fixed route; these are native affordances, not scripted actions.
        self.assertEqual(self.view()["goal"],"Organize a collection")

    def test_no_objective_preserves_old_yield_and_manual_menu(self):
        self.edit(goal="Find an article")
        self.assertEqual(self.select("Visible evidence"),"yielded")
        self.assertEqual(self.view()["review"]["results"][-1]["status"],"goal-reported-complete")
        self.assertTrue(any(r["description"]=="open installed app" for r in android.options(self.w.device.ui)))
        self.assertFalse(any(r["operation"].get("input",{}).get("package") for r in android.options(self.w.device.ui)))
        self.assertIn("objective",nova.schema()["properties"])
        self.assertEqual(handoff.skill_query("observe",{"state":"active","objective":"set timer","goal":"study"}),"observe set timer study")

    def test_stale_objective_edit_does_not_redirect_newer_work_and_guidance_is_advice(self):
        self.edit(goal="Find a reference",objective="Show the library")
        first=self.view()
        self.edit(proceduralGuidance="Look for the app's search controls.")
        second=self.view()
        self.assertEqual(first["revision"],second["revision"])
        self.assertIn("superseded",nova.apply(self.w,{"objective":"Go back"},{"novaGoal":first},"stale",self.now))
        self.edit(objective="Find the exact publication")
        third=self.view()
        self.assertEqual(third["id"],second["id"])
        self.assertEqual(third["revision"],second["revision"]+1)
        self.assertEqual(third["priorWork"]["objective"],"Show the library")
        self.assertEqual(third["state"],"active")
