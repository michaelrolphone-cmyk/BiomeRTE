import hashlib,json,sqlite3,tempfile,unittest,zlib
from pathlib import Path
from types import SimpleNamespace
import motion_dataset as dataset
import native_motion_evidence as evidence
import resident_experience as history
from world import World

class MotionDataset(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        evidence.initialize(self.db)
        self.db.execute("CREATE TABLE resident_experience_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,identity TEXT UNIQUE NOT NULL,body TEXT NOT NULL)")
        dataset.initialize(self.db)
        self.state={}
    def event(self,**value):
        history.put(self.db,value)
    def action(self,op,action='grasp_fabric',target='quilt'):
        return dict(id=op,action=action,target=target,start=100.,duration=1.)
    def sample(self,world,action,i,contact=False,arrival=1000.):
        x=i*.012
        m=dict(clock=10.+i/45,progress=i/10,observedAt=arrival,revision='scene',
               physicalFrame=dict(id=action['id'],clock=10.+i/45,elapsed=i/45,pose=[]),
               posture='standing',status='measured',positions={'Pelvis':[0,1,0],'HandR':[x,1,0]},
               nativeControls={'HandR':[x,0,0]},requested={'HandR':[.12,0,0]},applied={'HandR':[x,0,0]},
               quaternionActual=[0,0,0,1],quiltMeasurement=dict(epoch='material-epoch',clock=dict(attemptedSteps=i,acceptedSteps=i,acceptedAt=200+i),settled=False),
               textileContact=dict(accepted=True,surfaces={'quilt':dict(accepted=True,contacts={'finger':2} if contact else {})}),
               tactile=dict(status='measured',contacts=[dict(hand='right',kind='fabric',mesh='quilt',surface='quilt',clearanceM=-.001)] if contact else []))
        evidence.record(world,action,m)
        return m
    def get(self,key):
        return next(x for x in dataset.episodes(self.db) if x['episode']==key)
    def test_exact_verified_grip_failure_unknown_and_digital_exclusion(self):
        for name in ('success','failure','missing','digital'):
            a=self.action(name,'phone' if name=='digital' else 'grasp_fabric','tap' if name=='digital' else 'quilt')
            w=SimpleNamespace(db=self.db,s={'lastOutcome':{'id':name,'action':a['action'],'ok':name!='failure'}})
            dataset.admit(self.db,a,dict(action=a['action'],target=a['target'],intent='move material point'),w.s,100.)
            for i in range(11):
                self.sample(w,a,i,contact=(4<=i<9),arrival=3000.-100*i)
            if name=='success':
                a['fabricReceipt']=dict(ok=True,outcome='held')
                w.s['lastOutcome']['fabricContact']=dict(contact='held',actualHand=[.08,1,0])
            if name!='missing':
                error='missed grasp' if name=='failure' else None
                evidence.finalize(w,a,101.,error)
                dataset.finish(self.db,a,w.s['lastOutcome'],w.s,101.,error)
        self.event(kind='action result',operation='failure',action='grasp_fabric',target='quilt',status='operation-failed',executed=True,
                   physical=dict(contact='missed',grip=None,materialDisplacementM=.0945,handToClothMm=77.7,actualHand=[.12,1,0],requestedM=[.14,1,0],movement='executed reach'))
        self.assertGreater(dataset.refresh(self.db,self.state,full=True),0)
        records={x['record']['operationId']:x['record'] for x in dataset.episodes(self.db)}
        self.assertEqual(set(records),{'success','failure','missing'})
        self.assertEqual(records['success']['label']['label'],'success')
        self.assertTrue(records['success']['label']['operationSucceeded'])
        self.assertEqual(records['failure']['label']['label'],'failure')
        self.assertIsNone(records['missing']['label']['operationSucceeded'])
        self.assertEqual(records['missing']['label']['label'],'unknown')
        output=records['failure']['outputs']
        self.assertEqual(output['targetMotion'][0]['values']['materialDisplacementM'],.0945)
        self.assertEqual(output['contact'][0]['values']['handToClothMm'],77.7)
        self.assertEqual(output['contact'][0]['values']['grip'],None)
        self.assertEqual(output['executedMovement'][0]['values']['movement'],'executed reach')
        frames=records['success']['outputs']['executedTrajectory']
        self.assertLess(len(frames),11)
        self.assertEqual(frames[0]['ref']['clock'],10.)
        self.assertEqual(frames[-1]['ref']['progress'],1.)
        self.assertEqual(frames[-1]['ref']['quiltMeasurement']['clock']['acceptedSteps'],10)
        self.assertEqual(frames[-1]['measurement']['observedAt'],2000.)
        self.assertEqual(len(records['success']['evidence']['rawSampleRefs']),11)
        snapshot=[dict(x) for x in dataset.episodes(self.db,all_revisions=True)]
        self.assertEqual(dataset.refresh(self.db,self.state,full=True),0)
        self.assertEqual(list(dataset.episodes(self.db,all_revisions=True)),snapshot)
        self.assertFalse(dataset.metrics(self.db)['trainingEnabled'])
    def test_verified_receipt_is_not_a_command_or_displacement_claim(self):
        self.assertFalse(dataset._verified_receipt(dict(ok=True,physical=dict(materialDisplacementM=.0945,grip=None))))
        self.assertFalse(dataset._verified_receipt(dict(ok=True,rigidContact=dict(acceptedSamples=0,gripState='released'))))
        self.assertTrue(dataset._verified_receipt(dict(ok=True,rigidContact=dict(acceptedSamples=3,gripState='released'))))
        self.assertFalse(dataset._verified_receipt(dict(ok=True,rigidContact=dict(acceptedSamples=3,gripState='released',error='lost contact'))))
        self.assertFalse(dataset._verified_receipt(dict(ok=True,uncertain=True),dict(ok=True)))
    def test_repeat_noop_aggregation_and_exact_goal_intention(self):
        goal=dict(id='g',revision=2,state='active')
        state=dict(residentMind=dict(novaGoal=goal))
        self.event(kind='resident physical goal',goalId='g',goalRevision=2,intent='arrange material',originalIntent='make bed')
        self.event(kind='physical selection',goalId='g',goalRevision=2,action='grasp_fabric',target='quilt',status='not-started',executed=False,parameters={'uv':[.1,.1]})
        self.assertEqual(dataset.refresh(self.db,state),1)
        first=list(dataset.episodes(self.db,all_revisions=True))
        self.event(kind='physical selection',goalId='g',goalRevision=2,action='grasp_fabric',target='quilt',status='not-started',executed=False,parameters={'uv':[.2,.2]})
        self.assertEqual(dataset.refresh(self.db,state),0)
        goal['state']='yielded'
        self.assertEqual(dataset.refresh(self.db,state),1)
        last=list(dataset.episodes(self.db))[0]['record']
        self.assertTrue(last['groupFinalized'])
        self.assertEqual(last['label']['label'],'no-op')
        self.assertEqual(len(last['evidence']['experienceRefs']),2)
        self.assertEqual(last['goals'][0]['intent'],'arrange material')
        self.assertEqual(first[0],list(dataset.episodes(self.db,all_revisions=True))[0])
        self.assertEqual(dataset.refresh(self.db,state),0)
    def test_late_intention_is_append_only_and_bad_sample_does_not_corrupt_others(self):
        a=self.action('ok');w=SimpleNamespace(db=self.db,s={'lastOutcome':{'ok':True}})
        self.sample(w,a,0);evidence.finalize(w,a,101.,None)
        self.assertEqual(dataset.refresh(self.db,self.state),1)
        initial=self.get('operation:ok')
        self.event(kind='decision and dispatch result',operation='ok',action='grasp_fabric',target='quilt',intent='move the quilt')
        self.assertEqual(dataset.refresh(self.db,self.state),1)
        latest=self.get('operation:ok')
        self.assertEqual(latest['revision'],2)
        self.assertEqual([r for r in dataset.episodes(self.db,all_revisions=True) if r['episode']=='operation:ok'][0],initial)
        self.assertEqual(latest['record']['intention'][0]['values']['intent'],'move the quilt')
        b=self.action('bad');self.db.execute('insert into native_motion_samples values(?,?,?,?)',('bad',0,0,b'corrupt'))
        evidence.finalize(w,b,101.,'failure')
        self.assertEqual(dataset.refresh(self.db,self.state),0)
        self.assertEqual(dataset.metrics(self.db)['faults'],1)
        self.assertEqual(self.db.execute('select body from native_motion_samples where operation=?',('bad',)).fetchone()[0],b'corrupt')
    def test_source_transaction_is_not_committed_by_collector_and_real_world_hooks(self):
        self.db.commit()
        self.db.execute('CREATE TABLE unrelated_source(x)')
        self.db.execute('INSERT INTO unrelated_source VALUES(1)')
        dataset.admit(self.db,self.action('rollback'),dict(action='grasp_fabric',target='quilt'),{},1.)
        self.db.rollback()
        self.assertEqual(self.db.execute('select count(*) from unrelated_source').fetchone()[0],0)
        self.assertEqual(self.db.execute('select count(*) from motion_dataset_contexts').fetchone()[0],0)
        with tempfile.TemporaryDirectory() as tmp:
            # Real World begin/finish/persist, isolated local room only.
            w=World(Path(tmp)/'room.sqlite',now=1798394400.,silk=False)
            now=1798394400.
            op=w.begin(dict(action='look',target='vanity',intent='look toward vanity'),now)
            a=w.s['activity'];self.assertEqual(a['id'],op)
            self.sample(w,a,0,arrival=now)
            self.sample(w,a,10,arrival=now+.1)
            with w.lock,w.db:w.finish(now+a['duration']+1)
            out=list(dataset.episodes(w.db))
            self.assertEqual(len(out),1)
            self.assertEqual(out[0]['record']['operationId'],op)
            self.assertEqual(out[0]['record']['counts']['rawSamples'],2)
            self.assertEqual(out[0]['record']['intention'][0]['values']['intent'],'look toward vanity')
            self.assertEqual(dataset.metrics(w.db)['admissionAndCompletionRecords'],2)
            w.db.close()

if __name__=='__main__':unittest.main()
