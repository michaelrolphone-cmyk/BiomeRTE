"""Typed model-authored plan, actual operation receipts and restart custody."""
from copy import deepcopy
import json,time,unittest
import brain
import resident_nova as nova
import resident_working_memory as wm
import resident_plan
import resident_interface
import resident_delegation
import resident_grounding
from resident_wire_compact import expand
from test_resident_nova import GoalLoop,Provider
from world import World

class Plan(unittest.TestCase):
    def setUp(self):
        self.f=GoalLoop('test_no_invention_on_yield_and_explicit_resume')
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.w=self.f.w;self.m=self.w.s.setdefault('residentMind',{})
        self.owner=self.w.inbox('Prepare a comfortable place to read.','neutral-plan-request',time.time())
        self.plan={'phase':'prepare','milestones':[
            {'id':'survey','outcome':'Inspect a comfortable reading area'},
            {'id':'arrange','outcome':'Place the reading materials in the area','prerequisites':['survey']},
            {'id':'read','outcome':'Settle in and read','prerequisites':['arrange']}],
            'selectedMilestone':'survey','assumptions':['The desk may be clear'],
            'openQuestions':['Is a light available?']}
    def _observation(self):
        o=self.w.observe(time.time());o['novaGoal']=nova.view(self.m,time.time());return deepcopy(o)
    def author(self):
        typed={'operation':{'action':'delegate','delegation':{'milestoneId':'survey'}},
            'intention':{'new':True,'description':'Prepare a comfortable place to read','sourceMessageIds':[self.owner],'plan':self.plan}}
        import sensenova_manual
        spec=resident_interface.schema({'delegate':[],'think':[]},{})
        sensenova_manual._validate(typed,spec,spec.get('$defs',{}))
        decision=resident_interface.decode(typed)
        obs=self._observation()
        with self.w.lock,self.w.db:
            ident=wm.apply(self.m,decision,obs,1,'first',time.time())
            result=nova.apply(self.w,decision['novaGoal'],obs,'first',time.time(),ident,decision.get('intent'))
            self.w.persist()
        self.assertEqual(result,'Physical goal active')
        return ident

    def test_model_owned_plan_survives_native_steps_yield_and_restart(self):
        ident=self.author();g=self.m['novaGoal']
        self.assertEqual(g['goal'],'Prepare a comfortable place to read')
        self.assertEqual(g['originalIntent'],'Prepare a comfortable place to read')
        self.assertEqual(g['objective'],'Inspect a comfortable reading area')
        self.assertEqual(g['milestoneId'],'survey');self.assertEqual(g['planVersion'],1)
        self.assertEqual(g['intentionId'],ident)
        self.assertEqual(self.m['workingMemory']['intentions'][ident]['plan']['selectedMilestone'],'survey')
        p=resident_plan.view(self.m,self.f.view())
        self.assertEqual(p['desiredOutcome'],g['goal']);self.assertEqual(p['sourceMessageIds'],[self.owner])
        self.assertEqual(p['milestones'][0]['observedEvidence']['status'],'No linked outcome receipt; progress not established.')
        self.assertEqual(self.f.step(),'started')
        op=self.f.finish()
        self.f.provider=Provider(None)
        self.assertEqual(self.f.step(),'yielded')
        # Native execution and model yield are different actual reports, both
        # attached to the original milestone; no automatic plan advance.
        p=resident_plan.view(self.m,self.f.view());r=p['milestones'][0]['observedEvidence']
        self.assertEqual(p['selectedMilestone'],'survey')
        self.assertEqual(r['distinctExecutedOperations'],1)
        self.assertEqual(r['latestReport']['status'],'no-action-selected')
        self.assertFalse(r['latestReport']['executed'])
        self.assertEqual(r['lastExecutedOperation']['operation'],op)
        self.assertTrue(r['lastExecutedOperation']['executed'])
        self.assertEqual(r['lastExecutedOperation']['goalOutcome'],'unverified')
        self.assertIn('No linked',p['milestones'][1]['observedEvidence']['status'])
        self.assertEqual(g['state'],'yielded')
        wire=json.dumps(self.f.provider.calls)
        self.assertNotIn('milestoneId',wire);self.assertNotIn(ident,wire)
        self.assertNotIn('desk may be clear',wire)
        self.assertIn('Inspect a comfortable reading area',wire)
        raw=self.w.query_context('intention:'+ident)['record']
        self.assertEqual(raw['intention']['plan']['version'],1)
        self.assertEqual(raw['intention']['plan']['assumptions'],self.plan['assumptions'])
        self.assertTrue(any(x.get('operation')==op for x in raw['intention']['outcomes']))
        # Both lanes get the same exact external state; native history remains.
        for lane in ('critical','deep'):
            snapshot=self.w.observe(time.time());snapshot.update(thinkingDepth=lane,resourceBudget={'capacity':32768})
            brain.resident_learning_context(self.w,snapshot,'',lane)
            body,guide,ctx,content=brain.resident_payload({'model':'local','vision':False},snapshot,None,None,None,'local',self.f.s)
            packet,_=brain.resident_wire(body,guide,ctx,content)
            view=expand(json.loads(next(x['content'] for x in packet['messages'] if isinstance(x['content'],str) and x['content'].startswith('{'))))
            self.assertEqual(view['workingPlan']['intentionId'],ident)
            self.assertEqual(view['workingPlan']['milestones'][0]['observedEvidence']['lastExecutedOperation']['operation'],op)
        with self.w.db:self.w.persist()
        reopened=World(self.f.path,time.time()+2,portrait=True,silk=True)
        self.addCleanup(reopened.db.close)
        q=resident_plan.view(reopened.s['residentMind'],nova.view(reopened.s['residentMind'],time.time()))
        self.assertEqual(q['version'],1)
        self.assertEqual(q['milestones'][0]['observedEvidence']['lastExecutedOperation']['operation'],op)

    def test_plan_only_revisions_never_dispatch_and_late_receipts_keep_origin(self):
        ident=self.author()
        self.assertEqual(self.f.step(),'started');op=self.f.finish()
        self.f.provider=Provider(None);self.assertEqual(self.f.step(),'yielded')
        old=self._observation();generation=self.m['novaGoal']['revision']
        with self.w.db:
            wm.apply(self.m,{'intention':{'id':ident,'plan':{'phase':'reconsider','selectedMilestone':'arrange'}}},old,2,'second',time.time())
            self.w.persist()
        self.assertEqual(self.m['novaGoal']['revision'],generation)
        self.assertEqual(self.m['novaGoal']['state'],'yielded')
        # A slow lane cannot overwrite the newer plan. Its proposal survives
        # in the existing intention history, not a behavioral constraint.
        wm.apply(self.m,{'intention':{'id':ident,'plan':{'selectedMilestone':'read'}}},old,1,'old',time.time())
        self.assertEqual(self.m['workingMemory']['intentions'][ident]['plan']['selectedMilestone'],'arrange')
        self.assertEqual(self.m['workingMemory']['intentions'][ident]['plan']['version'],2)
        snap=self._observation()
        with self.w.db:
            nova.apply(self.w,{'change':'revise','state':'active','milestoneId':'arrange'},snap,'second',time.time(),ident)
            self.w.persist()
        g=self.m['novaGoal'];self.assertEqual(g['milestoneId'],'arrange');self.assertEqual(g['planVersion'],2)
        self.assertEqual(g['objective'],'Place the reading materials in the area')
        self.assertEqual(g['state'],'active')
        wm.record_outcome(self.m,{'kind':'device observation','operation':op,'at':time.time(),
            'before':{'package':'org.example.old'},'after':{'package':'org.example.new'},'changed':['package'],'confidence':'observed'})
        p=resident_plan.view(self.m,self.f.view())
        self.assertEqual(p['milestones'][0]['observedEvidence']['latestReport']['planVersion'],1)
        self.assertEqual(p['milestones'][0]['observedEvidence']['latestReport']['operation'],op)
        self.assertIn('No linked',p['milestones'][1]['observedEvidence']['status'])
        self.assertEqual(p['lastDelegationBinding']['milestoneId'],'arrange')
        self.assertEqual(p['version'],2)
        self.assertEqual(resident_delegation.remote(g)['objective'],g['objective'])
        self.assertNotIn('milestoneId',resident_delegation.remote(g))

    def test_missing_or_ambiguous_plan_is_not_a_guard_or_a_claim(self):
        self.assertIn('No resident-authored plan',resident_plan.view(self.m,{})['status'])
        snap=self._observation()
        with self.w.db:
            ident=wm.apply(self.m,{'intention':{'description':'Observe a room','plan':{
                'milestones':[{'id':'same','outcome':'Identify a chair','prerequisites':['unknown']},
                              {'id':'same','outcome':'Identify a shelf'}],'selectedMilestone':'same'}}},snap,1,'one',time.time())
            nova.apply(self.w,{'goal':'Look around','objective':'Inspect room','milestoneId':'same'},snap,'one',time.time(),ident)
            self.w.persist()
        g=self.m['novaGoal'];self.assertEqual(g['unresolvedMilestoneId'],'same');self.assertEqual(g['objective'],'Inspect room')
        self.assertEqual(g['state'],'active');self.assertEqual(self.f.step(),'started')
        p=resident_plan.view(self.m,self.f.view())
        self.assertIn('same',p['unresolvedMilestoneReferences'])
        self.assertIn('unknown',p['unresolvedMilestoneReferences'])
        self.assertIn('Ambiguous',p['milestones'][0]['observedEvidence']['status'])

    def test_exact_source_not_literal_action_as_origin(self):
        snap=self._observation()
        with self.w.db:
            nova.apply(self.w,{'goal':'Find reading materials','sourceMessageIds':[self.owner]},snap,'one',time.time(),intent='delegate')
        self.assertEqual(self.m['novaGoal']['originalIntent'],'Prepare a comfortable place to read.')
        self.assertEqual(self.m['novaGoal']['intentSource'],'explicit source message quotation')
        snap=self._observation()
        with self.w.db:
            nova.apply(self.w,{'goal':'Look at the shelf','change':'replace','sourceMessageIds':[999999]},snap,'two',time.time(),intent='delegate')
        self.assertEqual(self.m['novaGoal']['originalIntent'],'Look at the shelf')
        self.assertEqual(self.m['novaGoal']['intentSource'],'initial delegation')
        self.assertNotIn('sourceMessageIds',self.m['novaGoal'])

    def revise(self,ident,edit,ticket):
        snapshot=self._observation()
        with self.w.db:
            wm.apply(self.m,{'intention':{'id':ident,'plan':edit}},snapshot,2,ticket,time.time())
            self.w.persist()

    def test_selected_prerequisites_retain_evidence_after_a_later_yield(self):
        ident=self.author()
        self.assertEqual(self.f.step(),'started')
        op=self.f.finish()
        self.f.provider=Provider(None)
        self.assertEqual(self.f.step(),'yielded')
        rows=deepcopy(self.plan['milestones'])
        rows[1]['assessment']='I already did this'
        self.revise(ident,dict(milestones=rows,selectedMilestone='read'),'next')
        p=resident_plan.view(self.m,self.f.view())
        review=p['prerequisiteReview']
        self.assertEqual(review['forMilestone'],'read')
        self.assertEqual(review['evidenceById']['arrange'],'no linked report')
        self.assertEqual(review['evidenceById']['survey'],'execution recorded')
        self.assertNotIn(rows[1]['assessment'],json.dumps(p))
        self.assertTrue(p['milestones'][1]['assessmentAvailable'])
        original=self.w.query_context(p['contextLookupId'])['record']['intention']
        self.assertEqual(original['plan']['milestones'][1]['assessment'],rows[1]['assessment'])
        evidence=p['milestones'][0]['observedEvidence']
        self.assertEqual(evidence['latestReport']['status'],'no-action-selected')
        self.assertEqual(evidence['lastExecutedOperation']['operation'],op)
        self.assertEqual(self.m['novaGoal']['milestoneId'],'survey')

    def test_reused_id_never_inherits_old_execution_or_a_late_receipt(self):
        ident=self.author()
        self.assertEqual(self.f.step(),'started')
        self.revise(ident,dict(milestones=self.plan['milestones'][1:]),'remove')
        self.revise(ident,dict(milestones=self.plan['milestones']),'restore')
        op=self.f.finish()
        p=resident_plan.view(self.m,self.f.view())
        self.assertTrue(p['lastDelegationBinding']['supersededMilestone'])
        self.assertNotIn(op,json.dumps(p['milestones']))
        self.assertIn(op,json.dumps(self.w.query_context('intention:'+ident)))
        # A new explicit binding to the restored name must acquire a new
        # revision even if both its id and its outcome have the same text.
        g=self.m['novaGoal']
        with self.w.db:
            nova.apply(self.w,dict(milestoneId='survey'),self._observation(),'again',time.time(),ident)
        self.assertGreater(self.m['novaGoal']['revision'],g['revision'])
        self.assertEqual(self.m['novaGoal']['planVersion'],3)

    def test_old_lane_cannot_redirect_through_a_rewritten_milestone(self):
        ident=self.author()
        old=self._observation()
        rows=deepcopy(self.plan['milestones'])
        rows[1]['outcome']='Open a different reference'
        self.revise(ident,dict(milestones=rows),'replacement')
        with self.w.db:
            change=nova.apply(self.w,dict(milestoneId='arrange'),old,'slow',time.time(),ident)
        self.assertIn('changed',change)
        self.assertEqual(self.m['novaGoal']['milestoneId'],'survey')
        # A current decision can choose the revised item directly.
        with self.w.db:
            nova.apply(self.w,dict(milestoneId='arrange'),self._observation(),'fresh',time.time(),ident)
        self.assertEqual(self.m['novaGoal']['objective'],rows[1]['outcome'])

    def test_independent_objective_and_unknown_link_cannot_borrow_the_old_one(self):
        self.author()
        with self.w.db:
            nova.apply(self.w,dict(expectedEffect='I will see an empty chair'),self._observation(),'guess',time.time())
            nova.apply(self.w,dict(objective='Find the room light'),self._observation(),'new',time.time())
        g=self.m['novaGoal']
        self.assertEqual(g['objective'],'Find the room light')
        for key in ('planVersion','milestoneId','expectedEffect'):self.assertNotIn(key,g)
        self.assertEqual(self.f.step(),'started')
        op=self.f.finish()
        self.assertNotIn(op,json.dumps(resident_plan.view(self.m,self.f.view())['milestones']))
        with self.w.db:
            nova.apply(self.w,dict(milestoneId='arrange'),self._observation(),'known',time.time())
            nova.apply(self.w,dict(milestoneId='unknown'),self._observation(),'missing',time.time())
        self.assertEqual(self.m['novaGoal']['unresolvedMilestoneId'],'unknown')
        self.assertNotIn('objective',self.m['novaGoal'])

    def test_equal_text_in_different_intentions_keeps_original_receipt_owner(self):
        first=self.author()
        self.assertEqual(self.f.step(),'started')
        before=self._observation()
        g=self.m['novaGoal']
        with self.w.db:
            other=wm.apply(self.m,{'intention':dict(new=True,description=g['goal'],
                plan={'milestones':[dict(id='survey',outcome='Inspect the new bookcase')]})},
                before,1,'other',time.time())
            nova.apply(self.w,dict(milestoneId='survey'),before,'other',time.time(),other)
        self.assertEqual(self.m['novaGoal']['intentionId'],other)
        self.assertEqual(self.m['novaGoal']['objective'],'Inspect the new bookcase')
        op=self.f.finish()
        self.assertNotIn(op,json.dumps(resident_plan.view(self.m,self.f.view())['milestones']))
        self.assertIn(op,json.dumps(self.w.query_context('intention:'+first)))


class PhonePlan(unittest.TestCase):
    def test_correlated_device_evidence_survives_sensenova_completion_report(self):
        from test_resident_nova_feedback import Delegation
        f=Delegation()
        f.setUp()
        self.addCleanup(f.doCleanups)
        record=dict(id='local',description='Select a book',outcomes=[],plan=dict(version=1,
            selectedMilestone='choose',milestones=[
                dict(id='catalog',outcome='Locate the catalogue'),
                dict(id='choose',outcome='Select a book',prerequisites=['catalog'])]))
        wm.get(f.mind)['intentions']['local']=record
        with f.w.db:
            nova.apply(f.w,dict(milestoneId='catalog'),{'novaGoal':f.view()},'issue',f.now,'local')
        self.assertEqual(f.choose('tap #'),'started')
        cmd=f.pair(f.ui)
        f.now+=1
        f.w.ack(dict(id=cmd['id'],ok=True),f.now)
        def evidence():
            return resident_plan.view(f.mind,f.view())['prerequisiteReview']['evidenceById']['catalog']
        self.assertEqual(evidence(),'execution recorded')
        successor=dict(f.ui,package='org.sample.shelf',view='b'*64)
        f.pair(dict(successor,afterReceipt='different'))
        self.assertEqual(evidence(),'execution recorded')
        f.pair(dict(successor,afterReceipt=cmd['id']))
        observed=f.now
        self.assertEqual(f.choose('Current intermediate objective visibly achieved'),'yielded')
        self.assertEqual(evidence(),'operation with post-input observation')
        facts=resident_plan.view(f.mind,f.view())['milestones'][0]['observedEvidence']
        self.assertEqual(facts['latestReport']['status'],'objective-reported-complete')
        self.assertFalse(facts['latestReport']['executed'])
        self.assertEqual(facts['lastExecutedOperation']['operation'],cmd['id'])
        self.assertEqual(facts['postInputObservation']['observedAt'],observed)
        self.assertEqual(facts['postInputObservation']['after'],{'package':'org.sample.shelf'})
