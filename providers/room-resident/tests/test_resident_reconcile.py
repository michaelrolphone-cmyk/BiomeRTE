"""Offline lane admission and changed-receipt tests. No calls to a live model."""
from copy import deepcopy
import json
import time
import unittest
from unittest.mock import patch

import brain
import model_log
import quinn_config
import resident_context_data
import resident_nova
import resident_progress
import resident_reconcile
import test_resident_nova as room
import thought_budget


class Reconsideration(unittest.TestCase):
    def setUp(self):
        self.fixture = f = room.GoalLoop()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.incoming = f.w.inbox("Find the atlas", "neutral-owner-turn", time.time())
        observed = f.w.observe(time.time())
        f.edit(goal="Find the atlas")
        reply = f.w.resident_correspondence(
            dict(action="text", text="I’ll look.", replyToMessageIds=[self.incoming]),
            observed, time.time(), operation="room-1", thought="thinking")
        self.announcement = reply["messageId"]
        self.mind = mind = f.w.s["residentMind"]
        mind["decisions"] = [dict(id="thinking", action="text", result="delivered",
                                  feedback=reply, physicalGoalUpdate="Physical goal active")]
        f.s.thought_budget = thought_budget.SharedContext(lambda _: None, f.s.stop)
        self.draft = dict(operation=dict(action="room_message", text="I saw the index.",
                                         replyToMessageIds=[self.announcement]))
        self.dispatched = []

    def refresh(self):
        f = self.fixture
        o = f.w.observe(time.time())
        o.update(thinkingDepth="reflect", thoughtLane=2, requestedReasoningTokens=256,
                 thoughtId="next", resourceBudget=f.s.thought_budget.snapshot(),
                 sensorimotorRouting=dict(mode="sensenova"))
        brain.resident_learning_context(f.w, o, "", "reflect")
        return dict(observation=deepcopy(o), eyes=None, screen=None, device=None)

    def run_lane(self, infer, enabled=True):
        f = self.fixture
        config = dict(model="fixture", slot=False, reconcile_delegation=enabled)
        with patch.object(thought_budget, "measure", return_value=(32768, 5100)), \
             patch.object(brain, "complete_deliberation", side_effect=infer):
            return brain.resident_choose(config, {}, service=f.s, refresh=self.refresh,
                                         on_dispatch=self.dispatched.append)

    def test_announcement_link_and_yield_rebuild_once_without_anchoring(self):
        f = self.fixture
        f.provider = room.Provider(None)
        sent = []
        def infer(body, headers, kind):
            metrics = model_log.accounting.get()
            self.assertEqual(metrics["thoughtId"], "next")
            self.assertEqual(metrics["allocated"], 256)
            self.assertEqual(f.s.thought_budget.snapshot()["active"]["2"]["prompt"], 5100)
            context = json.loads(resident_context_data.observation_content(body["messages"]))
            sent.append(context)
            if len(sent) == 1:
                self.assertNotIn("freshEvidence", context)
                self.assertEqual(f.step(), "yielded")
                return self.draft
            self.assertEqual(len(sent), 2)
            self.assertEqual(metrics["reconsideration"]["relation"], "delegation announcement")
            self.assertEqual(context["freshEvidence"]["previousOutcomes"], 0)
            self.assertIn("Find the atlas", json.dumps(body["messages"]))
            self.assertNotIn("I saw the index.", json.dumps(body["messages"]))
            self.assertIn("no-action-selected", json.dumps(context))
            # A further receipt during reconsideration cannot create a loop.
            resident_nova._record(self.mind["novaGoal"], dict(status="not-started", executed=False))
            return dict(operation=dict(action="think"))
        decision = self.run_lane(infer)
        self.assertEqual(decision["action"], "think")
        self.assertEqual([b["observation"]["novaGoal"]["outcomes"] for b in self.dispatched], [0, 1])
        self.assertEqual(self.mind["novaGoal"]["reportedThrough"], 0)
        self.assertEqual(f.w.db.execute("SELECT COUNT(*) FROM messages WHERE sender='resident'").fetchone()[0], 1)
        self.assertEqual(f.s.thought_budget.snapshot()["reserved"], 0)

    def test_completed_operation_releases_stale_edit_for_fresh_choice(self):
        f = self.fixture
        self.assertEqual(f.step(), "started")
        op = f.view()["inFlight"]
        def infer(body, headers, kind):
            context = json.loads(resident_context_data.observation_content(body["messages"]))
            if len(self.dispatched) == 1:
                self.assertEqual(context["novaGoal"]["inFlight"], op)
                self.assertEqual(f.finish(), op)
                return dict(operation=dict(action="think"), novaGoal=dict(guidance="Old advice"))
            self.assertEqual(context["novaGoal"]["latest"]["operation"], op)
            self.assertNotIn("Old advice", json.dumps(body))
            return dict(operation=dict(action="think"), novaGoal=dict(state="ended"))
        decision = self.run_lane(infer)
        self.assertEqual(len(self.dispatched), 2)
        self.assertEqual(f.view()["state"], "active")
        self.assertEqual(resident_nova.apply(f.w, decision["novaGoal"], self.dispatched[-1]["observation"],
                                             "next", time.time()), "Physical goal ended")
        self.assertEqual(f.view()["outcomes"], 1)
        self.assertNotIn("guidance", f.view())

    def test_exact_late_receipt_and_independent_actions(self):
        f = self.fixture
        g = self.mind["novaGoal"]
        g.update(intentionId="inv", sourceMessageIds=[self.incoming])
        resident_nova._record(g, dict(action="phone", operation="op", confidence="input accepted"))
        o = self.refresh()["observation"]
        def changed(proposal):
            return resident_reconcile.changed(o, proposal, f.w)
        self.assertIsNone(changed(self.draft))
        g["inFlight"] = "other"
        resident_progress.observe_device(self.mind, dict(operation="other"))
        self.assertIsNone(changed(self.draft))
        resident_progress.observe_device(self.mind, dict(operation="op", confidence="observed change"))
        self.assertEqual(changed(dict(operation=dict(action="room_message", replyToMessageIds=[self.incoming])))["relation"],
                         "delegation source")
        self.assertEqual(changed(dict(operation=dict(action="room_message"), intention=dict(id="inv")))["relation"],
                         "same intention")
        self.assertEqual(changed(dict(operation=dict(action="think"), novaGoal=dict(guidance="A new route")))["relation"],
                         "delegation edit")
        for other in (dict(action="think"), dict(action="review_experience"), dict(action="walk"),
                      dict(action="room_message", text="I saw the index.", replyToMessageIds=[998]),
                      dict(action="room_message", text="I saw the index.")):
            self.assertIsNone(changed(dict(operation=other)))
        for edit in (dict(change="replace", goal="New topic"), dict(goal="New topic"),
                     dict(state="paused"), dict(state="ended")):
            self.assertIsNone(changed(dict(self.draft, novaGoal=edit)))
        f.edit(goal="Other work", change="replace")
        self.assertIsNone(changed(self.draft))

    def test_explicit_opt_out_preserves_first_response(self):
        f = self.fixture
        f.provider = room.Provider(None)
        def infer(*args):
            self.assertEqual(f.step(), "yielded")
            return self.draft
        self.assertEqual(self.run_lane(infer, enabled=False)["text"], "I saw the index.")
        self.assertEqual(len(self.dispatched), 1)

    def test_matched_thread_uses_first_party_receipt_even_without_intention(self):
        f = self.fixture
        o = self.refresh()["observation"]
        f.provider = room.Provider(None)
        self.assertEqual(f.step(), "yielded")
        proposal = dict(operation=dict(action="room_message", replyToMessageIds=[self.incoming]))
        change = resident_reconcile.changed(o, proposal, f.w)
        self.assertEqual(change["relation"], "same Room thread")
        f.edit(change="replace", goal="Study a new subject")
        fresh = self.refresh()["observation"]
        resident_reconcile.annotate(fresh, change)
        self.assertNotIn("freshEvidence", fresh)

    def test_interruption_during_second_admission_cannot_publish_stale_draft(self):
        f = self.fixture
        f.provider = room.Provider(None)
        def infer(*args):
            self.assertEqual(f.step(), "yielded")
            return self.draft
        old = self.refresh
        def interrupt():
            if self.dispatched:
                self.assertEqual(f.s.thought_budget.snapshot()["reserved"], 0)
                raise ValueError("Resident thought interrupted before inference")
            return old()
        self.refresh = interrupt
        with self.assertRaisesRegex(ValueError, "interrupted"):
            self.run_lane(infer)
        self.assertEqual(len(self.dispatched), 1)
        self.assertEqual(f.s.thought_budget.snapshot()["reserved"], 0)

    def test_config_links_and_intention_survive_lane_save_and_world_restart(self):
        f = self.fixture
        f.w.s["paused"] = False
        cfg = dict(model="fixture", slot=False, vision=False, reconcile_delegation=True)
        path = f.root / "resident.json"
        path.write_text(json.dumps(cfg))
        owner = f.w.inbox("Look at the shelves", "shelves-owner-turn", time.time())
        lanes = quinn_config.default()
        lanes["lanes"] = [lanes["lanes"][1]]
        quinn_config.Store(f.root).submit(lanes, 0)

        def one_turn(infer):
            native = dict(slots=1, contextPerSlot=32768, known={}, source="fixture")
            with patch.object(f.s.stop, "wait", side_effect=[False, True]), \
                 patch("quinn_local.configured_native", return_value=native), \
                 patch("mflux_jobs.local_image_work_pending", return_value=False), \
                 patch("resident_nova.ready_provider", return_value=object()), \
                 patch("resident_nova.ensure_worker"), patch.object(brain, "SHARE", f.root), \
                 patch.object(thought_budget, "measure", return_value=(32768, 4000)), \
                 patch.object(brain, "_complete", side_effect=infer) as model:
                brain.loop(f.s)
                return model.call_count

        def initial(*args, **kwargs):
            return dict(operation=dict(action="room_message", text="I can look.", replyToMessageIds=[owner]),
                        novaGoal=dict(goal="Look at the shelves", change="replace"),
                        intention=dict(new=True, description="Explore bookshelves", sourceMessageIds=[owner]))
        self.assertEqual(one_turn(initial), 1)
        ident = f.view()["intentionId"]
        f.w.db.close()
        f.open_room()
        f.s.thought_budget = thought_budget.SharedContext(lambda _: None, f.s.stop)
        self.assertEqual(json.loads(path.read_text()), cfg)
        snapshot = self.refresh()["observation"]
        self.assertEqual(snapshot["novaGoal"]["sourceMessageIds"], [owner])
        self.assertEqual(snapshot["novaGoal"]["intentionId"], ident)
        receipt = snapshot["residentMind"]["decisions"][-1]["feedback"]
        self.assertEqual(receipt["replyToMessageIds"], [owner])
        linked = dict(operation=dict(action="room_message", replyToMessageIds=[receipt["messageId"]]))

        seen = []
        def after_restart(*args, **kwargs):
            seen.append(model_log.accounting.get())
            if len(seen) == 1:
                f.provider = room.Provider(None)
                f.step()
                return dict(operation=dict(action="room_message", text="I saw books."), intention=dict(id=ident))
            return dict(operation=dict(action="think"))
        self.assertEqual(one_turn(after_restart), 2)
        self.assertEqual(seen[0]["thoughtId"], seen[1]["thoughtId"])
        self.assertEqual(seen[1]["reconsideration"]["relation"], "same intention")
        self.assertEqual(resident_reconcile.changed(snapshot, linked, f.w)["relation"], "delegation announcement")
        self.assertEqual(f.w.s["residentMind"]["decisions"][-1]["action"], "think")
        self.assertFalse(f.w.db.execute("SELECT 1 FROM messages WHERE body='I saw books.'").fetchone())


    def test_explicit_delegate_conflict_reconsiders_current_goal_once(self):
        f=self.fixture
        old=f.view();seen=[]
        proposal=dict(operation=dict(action='delegate',delegation=dict(goal='Find the reference shelves',targetPackage='org.example.archive')))
        def infer(body,headers,kind):
            context=json.loads(resident_context_data.observation_content(body['messages']))
            seen.append(context)
            if len(seen)==1:
                self.assertEqual(context['novaGoal']['id'],old['id'])
                f.edit(goal='Check the index',change='replace')
                f.provider=room.Provider(None);self.assertEqual(f.step(),'yielded')
                return proposal
            self.assertEqual(len(seen),2)
            self.assertEqual(context['novaGoal']['goal'],'Check the index')
            self.assertEqual(context['novaGoal']['state'],'yielded')
            alt=context['freshEvidence']
            self.assertEqual(alt['conflict'],'goal changed')
            self.assertEqual(alt['observedGoal']['id'],old['id'])
            self.assertEqual(alt['unappliedProposal']['goal'],'Find the reference shelves')
            self.assertIn('not applied',alt['meaning'])
            return dict(operation=dict(action='delegate',delegation=dict(goal='Reach the reference shelves')))
        result=self.run_lane(infer)
        self.assertEqual(len(seen),2)
        self.assertEqual(f.view()['goal'],'Check the index')
        self.assertIn('superseded',resident_nova.apply(f.w,proposal['operation']['delegation'],
            self.dispatched[0]['observation'],'old',time.time()))
        self.assertEqual(resident_nova.apply(f.w,result['novaGoal'],self.dispatched[-1]['observation'],'fresh',time.time()),'Physical goal active')
        self.assertEqual(f.view()['goal'],'Reach the reference shelves')
        self.assertEqual(f.s.thought_budget.snapshot()['reserved'],0)

    def loop_one(self,infer,prepare=None):
        f=self.fixture
        f.w.s['paused']=False
        path=f.root/'resident.json'
        path.write_text(json.dumps(dict(model='fixture',slot=False,vision=False,reconcile_delegation=True)))
        lanes=quinn_config.default();lanes['lanes']=[lanes['lanes'][1]]
        quinn_config.Store(f.root).submit(lanes,0)
        native=dict(slots=1,contextPerSlot=32768,known={},source='fixture')
        from contextlib import ExitStack
        import resident_prompt
        with ExitStack() as stack:
            for item in (patch.object(f.s.stop,'wait',side_effect=[False,True]),
                         patch('quinn_local.configured_native',return_value=native),
                         patch('mflux_jobs.local_image_work_pending',return_value=False),
                         patch('resident_nova.ready_provider',return_value=object()),
                         patch('resident_nova.ensure_worker'),patch.object(brain,'SHARE',f.root),
                         patch.object(thought_budget,'measure',return_value=(32768,4000))):
                stack.enter_context(item)
            model=stack.enter_context(patch.object(brain,'_complete',side_effect=infer))
            if prepare:stack.enter_context(patch.object(resident_prompt,'prepare',side_effect=prepare))
            brain.loop(f.s)
            return model.call_count

    def test_actual_pre_dispatch_refresh_not_native_call_when_goal_replaced(self):
        f=self.fixture
        import resident_prompt
        orig=resident_prompt.prepare;built=[];sent=[]
        def prepare(bundle,*args,**kw):
            result=orig(bundle,*args,**kw);built.append(bundle['observation']['novaGoal']['id'])
            if len(built)==2:
                f.edit(goal='Inspect the new shelf',change='replace')
            return result
        def infer(body,*args,**kw):
            ctx=json.loads(resident_context_data.observation_content(body['messages']));sent.append(ctx)
            self.assertEqual(ctx['novaGoal']['goal'],'Inspect the new shelf')
            return dict(operation=dict(action='think'))
        self.assertEqual(self.loop_one(infer,prepare),1)
        self.assertGreaterEqual(len(built),3)
        self.assertNotEqual(built[0],built[-1]);self.assertEqual(len(sent),1)
        self.assertEqual(f.view()['goal'],'Inspect the new shelf')
        # A motor receipt alone does not reject the currently prepared identity.
        before=self.refresh()['observation']
        resident_nova._record(self.mind['novaGoal'],dict(status='no-action-selected',executed=False))
        self.assertTrue(resident_reconcile.dispatch_current(before,f.w))

    def test_two_conflicts_leave_actual_unapplied_option_not_an_auto_dispatch(self):
        f=self.fixture;seen=[]
        options=['Inspect upper shelves','Examine the atlas index']
        def infer(body,*args,**kw):
            ctx=json.loads(resident_context_data.observation_content(body['messages']));seen.append(ctx)
            f.edit(goal='Current choice '+str(len(seen)),change='replace')
            f.provider=room.Provider(None);f.step()
            return dict(operation=dict(action='delegate',delegation=dict(goal=options[len(seen)-1])))
        self.assertEqual(self.loop_one(infer),2)
        self.assertEqual(f.view()['goal'],'Current choice 2')
        last=f.w.s['residentMind']['decisions'][-1]
        self.assertEqual(last['result'],'not executed')
        alt=last['feedback']['unappliedDelegation']
        self.assertFalse(alt['executed']);self.assertEqual(alt['proposal']['goal'],options[-1])
        self.assertEqual(alt['currentGoal']['id'],f.view()['id'])
        self.assertEqual(alt['thoughtId'],last['id'])
        # It is the existing exact receipt, persisted and projected once.
        from resident_grounding import active_projection
        wire=active_projection(brain.resident_context(self.refresh()['observation']))
        self.assertEqual(wire['decisionEvidence']['unappliedDelegation'],alt)
        self.assertNotIn('unappliedDelegation',wire['recentDecisions'])
        self.assertIn('unappliedDelegationReference',wire['recentDecisions'])
        self.assertEqual(f.w.s['residentMind']['novaGoal']['state'],'yielded')
        f.edit(goal='Another objective',change='replace')
        wire=active_projection(brain.resident_context(self.refresh()['observation']))
        self.assertNotIn('unappliedDelegation',wire['decisionEvidence'])


    def test_explicit_stop_and_replace_follow_existing_cas_not_extra_reconsideration(self):
        f=self.fixture
        old=self.refresh()['observation']
        resident_nova._record(self.mind['novaGoal'],dict(status='no-action-selected',executed=False))
        def proposed(**edit):
            return dict(operation=dict(action='delegate',delegation=edit))
        self.assertIsNone(resident_reconcile.changed(old,proposed(state='paused'),f.w))
        self.assertIsNone(resident_reconcile.changed(old,proposed(state='ended'),f.w))
        self.assertIsNone(resident_reconcile.changed(old,proposed(goal='Another reference',change='replace'),f.w))
        # A same-authority prospective strategy can survive routine progress.
        self.assertIsNone(resident_reconcile.changed(old,proposed(goal='A different approach'),f.w))
        self.assertIsNone(resident_reconcile.changed(old,dict(action='delegate',novaGoal={'goal':'Another approach'}),f.w))
        no_cursor=deepcopy(old);no_cursor.pop("roomTurns")
        self.assertEqual(resident_reconcile.changed(no_cursor,proposed(goal='A different approach'),f.w)['conflict'],'progress changed')
        f.w.inbox("New owner input", "newer-source-cursor", time.time())
        self.assertEqual(resident_reconcile.changed(old,proposed(goal='A different approach'),f.w)['conflict'],'progress changed')
        self.assertIsNone(resident_reconcile.changed(old,dict(operation=dict(action='delegate',delegation={'goal':'A'}),novaGoal={'goal':'B'}),f.w))

        f.edit(goal='A genuinely different undertaking',change='replace')
        self.assertEqual(resident_reconcile.changed(old,proposed(state='ended'),f.w)['conflict'],'goal changed')
