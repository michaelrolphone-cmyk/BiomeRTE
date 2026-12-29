import copy, json, sqlite3, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import brain, quinn_config as q, quinn_local as local, thought_budget
from world import World

def native(slots=2,ctx=32768):
    return dict(slots=slots,contextPerSlot=ctx,known=dict(slots=slots,contextPerSlot=ctx,batch=2048,ubatch=512,flashAttention='on'),source='fixture loaded instance',instance='local-fixture')

class LocalConfiguration(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.path=Path(t.name)
    def test_generation_drain_stable_ids_and_native_pending(self):
        ctl=local.Controller(self.path,q.MODEL_ALIAS,2,native=native())
        first=ctl.plan([]);self.assertEqual([r[0]['id'] for r in first],['quick','reflect'])
        a=ctl.admit(*first[0],'q1','notice',1);b=ctl.admit(*first[1],'r1','reflect',1)
        ctl.native_enter(a,'q1','local-fixture',attest=False);ctl.native_enter(b,'r1','local-fixture',attest=False)
        self.assertEqual(ctl.plan([]),[])
        c=q.default();c['lanes']=[c['lanes'][2],q.lane('creative-id','design','creative-prompt',1000,effort='low',context=20000)]
        c['prompts']['creative-prompt']=dict(base='reflect',instruction='Explore alternatives based on recorded evidence.')
        c['lanes'][1]['outputTokens']=1600;c['servers']['local'].update(slots=3,cacheK='q8_0')
        c['backend']='rented';ctl.store.submit(c,0);self.assertTrue(ctl.refresh())
        self.assertEqual(ctl.last_receipt['requestedBackend'],'rented')
        self.assertEqual(ctl.last_receipt['native']['backend'],'local');self.assertTrue(ctl.last_receipt['routeSwitchRequired'])
        self.assertIn('cacheK',ctl.last_receipt['restartRequired']);self.assertIn('slots',ctl.last_receipt['restartRequired'])
        self.assertEqual(ctl.last_receipt['native']['slots'],2);self.assertEqual(ctl.plan([]),[])
        self.assertEqual({r['laneId'] for r in ctl.threads() if r.get('draining')},{'quick','reflect'})
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        ctl.native_leave(a,'q1');receipt=local.record_result(db,a,'q1','completed',2);ctl.settled('quick','q1',receipt)
        self.assertEqual(ctl.last_receipt['priorResults']['quick']['generation'],0)
        current=ctl.plan([]);self.assertEqual(len(current),1)
        self.assertEqual(current[0][0]['id'],'critical')
        live=ctl.admit(*current[0],'c1','consider',3);self.assertEqual(live['generation'],1)
        ctl.native_leave(b,'r1');ctl.settled('reflect','r1',local.record_result(db,b,'r1','completed',4))
        current=ctl.plan([]);self.assertEqual(current[0][0]['id'],'creative-id')
        x=ctl.admit(*current[0],'creative','explore',5)
        self.assertEqual(x['profile']['instruction'],c['prompts']['creative-prompt']['instruction'])
        self.assertEqual(x['row']['outputTokens'],1600);self.assertEqual(x['row']['reasoningTokens'],1000)
        self.assertEqual(x['resourceKey'],'quinn:creative-id')
        self.assertEqual(ctl.store.status()['applied']['appliedGeneration'],1)
        self.assertEqual(db.execute('SELECT count(*) FROM quinn_lane_receipts').fetchone()[0],2)
        self.assertEqual(local.record_result(db,a,'q1','completed',5),receipt)
        with self.assertRaises(ValueError):local.record_result(db,a,'q1','different',5)
    def test_many_lanes_rotate_and_invalid_edit_keeps_generation(self):
        ctl=local.Controller(self.path,q.MODEL_ALIAS,2,native=native())
        c=q.default();c['lanes']=[q.lane('arbitrary-'+str(i),'role-'+str(i),'reflect',256,effort='minimal',context=16000) for i in range(13)]
        ctl.store.submit(c,0);ctl.refresh();seen=[]
        for turn in range(7):
            rows=ctl.plan([]);self.assertEqual(len(rows),2)
            executions=[ctl.admit(*r,'ticket-'+str(turn)+'-'+str(i),'focus',turn) for i,r in enumerate(rows)]
            for e in executions:
                seen.append(e['id']);ctl.settled(e['id'],ctl.lanes.running[e['id']]['ticket'],dict(id='completed-'+e['id']))
        self.assertEqual(len(set(seen)),13)
        c['lanes'][0]['promptRef']='unknown';ctl.store.submit(c,1);ctl.refresh()
        self.assertIn('arbitrary-0',ctl.last_receipt['unresolvedPrompts'])
        self.assertEqual(next(r for r in ctl.threads() if r['laneId']=='arbitrary-0')['status'],'prompt unavailable')
        ctl.store.path.write_text('invalid')
        self.assertFalse(ctl.refresh());self.assertEqual(ctl.desired['generation'],2)
        restarted=local.Controller(self.path,q.MODEL_ALIAS,2,native=native())
        self.assertEqual(restarted.desired['generation'],2);self.assertTrue(restarted.error)
        self.assertEqual(ctl.store.path.read_text(),'invalid')
    def test_optional_output_and_advisory_quick_depth_preserve_native_budget(self):
        ctl=local.Controller(self.path,q.MODEL_ALIAS,2,native=native())
        ctl.plan([]);pending=[dict(topic='advisory',depth='quick',budgetTokens=800)]
        rows=ctl.plan(pending)
        self.assertEqual(rows[1][1]['reasoningEffort'],'none')
        self.assertEqual(rows[1][1]['reasoningTokens'],0)
        c=q.default();del c['lanes'][0]['outputTokens']
        ctl.store.submit(c,0);ctl.refresh()
        self.assertIsNone(ctl.plan([])[0][1].get('outputTokens'))
    def test_sleep_is_serial_and_default_model_capacity_is_measured(self):
        ctl=local.Controller(self.path,'local',2,native=native(2,8192))
        self.assertEqual(len(ctl.plan([],night=True)),1)
        row=ctl.plan([],night=True)[0];self.assertEqual(row[0]['id'],'deep');self.assertEqual(row[1]['contextTokens'],8192)
        e=ctl.admit(*row,'night','sleep review',0);self.assertEqual(ctl.plan([],night=True),[])
        ctl.settled(e['id'],'night',dict(id='sleep'));self.assertEqual(ctl.plan([],night=True,done=True),[])
    def test_explicit_wire_and_shared_budget_preserve_final_response(self):
        row=q.lane('custom','design','reflect',1000,effort='low',context=8192)
        row['outputTokens']=1800;body=dict(model='local',messages=[dict(role='user',content='Observed facts')],response_format={'json_schema':{'name':'decision'}})
        selected=q.lane_wire(body,row,prompt_tokens=1400,actual_context=32768)
        self.assertEqual(selected['messages'],body['messages']);self.assertEqual(selected['response_format'],body['response_format'])
        self.assertEqual(brain.selective_reasoning_body(selected,'resident_decision',configured_output=True)['max_tokens'],1800)
        self.assertEqual(brain.selective_reasoning_body(selected,'resident_decision')['max_tokens'],1000+thought_budget.FINAL_RESERVE)
        self.assertEqual(selected['thinking_budget_tokens'],1000)
        pool=thought_budget.SharedContext(lambda _:None,threading.Event())
        with pool.reserve('quinn:custom',32768,1400,1000,lane_context=8192,answer_reserve=800,strict=True) as result:
            self.assertEqual(result,1000)
            self.assertEqual(pool.adjust('quinn:custom',32768,2000,1000,lane_context=8192,answer_reserve=800,strict=True),1000)
            self.assertEqual(pool.snapshot()['active']['quinn:custom']['total'],3800)
        with self.assertRaises(ValueError):
            with pool.reserve('quinn:custom',32768,7000,1000,lane_context=8192,answer_reserve=800,strict=True):pass
        row['outputTokens']=None;self.assertEqual(q.lane_wire(body,row,prompt_tokens=3000,actual_context=32768)['max_tokens'],5192)
    def test_configured_actual_native_body_keeps_schema_and_measured_budget(self):
        from test_resident_capacity import sample
        ctl=local.Controller(self.path,'local',2,native=native())
        cfg=q.default();cfg['lanes']=[q.lane('custom','synthesis','custom-profile',1700,effort='low',context=20000)]
        cfg['prompts']['custom-profile']=dict(base='reflect',instruction='Distinguish facts and uncertain interpretations.')
        cfg['lanes'][0]['outputTokens']=2400
        ctl.store.submit(cfg,0);ctl.refresh();execution=ctl.admit(*ctl.plan([])[0],'native-call','observe',0)
        svc=SimpleNamespace(data=self.path,brain={},world=SimpleNamespace(lock=threading.RLock()),quinn_controller=ctl)
        svc.thought_budget=thought_budget.SharedContext(lambda _:None,threading.Event())
        meta=dict(thoughtId='native-call',thoughtLane=1,thoughtLaneId='custom',thinkingDepth='reflect',
                  requestedReasoningTokens=1700,quinnLane=dict(execution['row'],explicit=True,generation=1),_quinnExecution=execution)
        def refresh():return dict(observation=dict(sample('reflect'),**meta),eyes=None,screen=None)
        with patch.object(thought_budget,'measure',return_value=(32768,4900)),patch.object(brain,'_complete',return_value={'operation':{'action':'think'}}) as wire:
            brain.resident_choose(dict(model='local',slot=False,vision=False),meta,service=svc,refresh=refresh)
        body=wire.call_args.args[0]
        self.assertEqual(body['max_tokens'],2400);self.assertEqual(body['thinking_budget_tokens'],1700)
        self.assertEqual(body['reasoning_effort'],'low')
        self.assertIn(cfg['prompts']['custom-profile']['instruction'],body['messages'][0]['content'])
        self.assertIn('operation',body['response_format']['json_schema']['schema']['properties'])
        self.assertNotIn('_quinnExecution',json.dumps(body))
        self.assertEqual(svc.brain['laneUsage']['quinn:custom']['allocated'],1700)
        self.assertEqual(svc.brain['laneUsage']['quinn:custom']['requestedContext'],20000)
        self.assertEqual(svc.thought_budget.snapshot()['reserved'],0)
    def test_actual_loop_drains_removed_lanes_before_reusing_slot(self):
        now=time.time();w=World(self.path/'room.sqlite',now,portrait=True);self.addCleanup(w.db.close)
        w.s['paused']=False;w.s.setdefault('residentMind',{})['goals']=['A preexisting intention']
        one=q.default();one['lanes']=one['lanes'][:2]
        store=q.Store(self.path);store.submit(one,0)
        stop=threading.Event();release=threading.Event();entered=threading.Event();nextcall=threading.Event();guard=threading.Lock();calls=[]
        svc=SimpleNamespace(world=w,data=self.path,brain={},stop=stop,epoch=1,fabric=[],eye_revision=None,display=lambda _:None)
        def decide(config,obs,**kw):
            bundle=kw['refresh']();kw['on_dispatch'](bundle)
            with guard:
                calls.append((obs['thoughtLaneId'],obs['quinnLane']['generation'],obs['requestedReasoningTokens']))
                if len(calls)==2:entered.set()
                if obs['thoughtLaneId']=='new-lane':nextcall.set()
            release.wait(5)
            return dict(action='think',target='reflect',intent='Consider current facts',text='')
        with patch.object(brain,'read_config',return_value=dict(model=q.MODEL_ALIAS,slot=False,vision=False)),patch.object(brain,'resident_parallel_capacity',return_value=2),patch.object(local,'configured_native',return_value=native()),patch.object(brain,'choose',side_effect=decide),patch('resident_nova.ensure_worker'),patch('mflux_jobs.local_image_work_pending',return_value=False):
            thread=threading.Thread(target=brain.loop,args=(svc,),daemon=True);thread.start()
            try:
                self.assertTrue(entered.wait(5),svc.brain)
                two=q.default();two['lanes']=[q.lane('new-lane','creative','critical',500,effort='low')]
                store.submit(two,1)
                for _ in range(50):
                    if svc.brain.get('quinnConfiguration',{}).get('appliedGeneration')==2:break
                    time.sleep(.03)
                self.assertEqual(svc.brain['quinnConfiguration']['appliedGeneration'],2)
                self.assertEqual(len(calls),2)
                self.assertEqual(len(svc.brain['quinnConfiguration']['draining']),2)
                release.set();self.assertTrue(nextcall.wait(5),svc.brain)
                self.assertEqual(calls[:2],[('quick',1,0),('reflect',1,256)])
                self.assertEqual(calls[2],('new-lane',2,500))
                with w.lock:
                    receipts=list(w.db.execute('SELECT lane_id,generation FROM quinn_lane_receipts WHERE generation=1 ORDER BY lane_id'))
                    self.assertEqual([tuple(r) for r in receipts],[('quick',1),('reflect',1)])
                    self.assertIn('A preexisting intention',w.s['residentMind']['goals'])
            finally:release.set();stop.set();thread.join(6)
            self.assertFalse(thread.is_alive())
