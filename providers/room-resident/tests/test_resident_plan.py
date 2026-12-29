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
