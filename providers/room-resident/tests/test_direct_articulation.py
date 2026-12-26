import io,json,math,os,subprocess,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import world as native
import sensenova_manual as manual
import appearance,articulation,native_motion_evidence,performance
import pose_grounding,face_grounding

ROOT=Path(__file__).resolve().parents[1]

def fixture(world):
    b=io.BytesIO();Image.new('RGB',(360,640),'gray').save(b,format='JPEG')
    return SimpleNamespace(world=world,eye=b.getvalue(),eye_revision=world.s['roomRevision'],eye_at=time.time(),epoch=0)

def provider(action,target,requests):
    pending=list(requests.items());selected=None
    def predict(payload):
        nonlocal selected
        if 'placementRegistration' in payload['state']:
            meta=payload['state']['placementRegistration'];lo,hi=(meta.get('limitsDegrees') or meta['range'])
            l,t,r,b=meta['plotPixels'];w,h=meta['imagePixels']
            key=(meta['joint'],meta['axis']) if 'joint' in meta else meta['channel']
            assert key==selected
            x=(l+(requests[key]-lo)/(hi-lo)*(r-l))/w;y=(t+b)/2/h
            return {'answers':{'result':{'box':{'x1':x-.00001,'x2':x+.00001,'y1':y-.00001,'y2':y+.00001}}}}
        answers={}
        for name,q in payload['questions'].items():
            criteria=q['criteria'];instructions=q['instructions']
            if 'select the native physical action' in instructions:prefix=action+':'
            elif 'select exact native target' in instructions:prefix=target+':'
            elif 'select the next face' in instructions or 'choose the next native joint axis' in instructions:
                if pending:
                    selected,_=pending.pop(0)
                    prefix=selected if isinstance(selected,str) else selected[0]+' / '+performance.AXES[selected[0]][selected[1]][0]
                else:prefix='Apply the selected'
            else:raise AssertionError(instructions)
            answer=next(k for k,v in criteria.items() if v.startswith(prefix))
            answers[name]={'choice':answer}
        return {'answers':answers}
    return SimpleNamespace(predict=predict)

class NativeBinding(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.w=native.World(Path(tmp.name)/'room.db',now=time.time(),portrait=True,silk=True,lip_rig=True)
        self.addCleanup(self.w.db.close);self.svc=fixture(self.w)
    def test_continuous_native_axes_and_face(self):
        self.w.s['jointOffsets']={'Head':[3.25,7.1,-2.]}
        snap=manual.capture(self.svc)
        request={('Head',2):12.37,('UpperArmL',1):27.6,('IndexR',3):-3.72}
        operation,_=manual.select(provider('pose','custom',request),snap,'Change actual body coordinates.')
        edits={r['joint']:r['angles'] for r in operation['joints']}
        self.assertEqual(edits['Head'][:2],[3.25,7.1])
        for (k,i),v in request.items():self.assertAlmostEqual(edits[k][i],v,7)
        self.assertEqual(sum(map(len,performance.AXES.values())),81)
        req={'jawOpen':.3087,'gazeX':-.273,'smileR':.44}
        operation,_=manual.select(provider('express','custom',req),snap,'Change my expression and gaze.')
        self.assertEqual(set(v['channel'] for v in operation['faceChannels']),set(req))
        for r in operation['faceChannels']:self.assertAlmostEqual(r['value'],req[r['channel']],7)
    def test_schema_allows_all_native_axes_and_no_invalid_command(self):
        s=self.w.s
        for posture in ('standing','sitting','lying'):
            s.update(posture=posture,phoneHeld=True)
            d=dict(action='pose',target='custom',joints={'Head':[1.25,-7.2,3.1],'FootR':[6.7,0,0]})
            a=native.motion(s,d,time.time())
            self.assertNotIn('phases',a);self.assertEqual(a['poses'],[])
            self.assertIn('custom',native._physical(s)['pose'])
        with self.assertRaises(ValueError):native.motion(s,dict(action='pose',target='custom',joints={'Head':[100,0,0]}),time.time())

@unittest.skipUnless(os.environ.get('PORTRAIT_PACK'),'requires the actual enrolled rig asset')
class EnrolledMotion(NativeBinding):
    @classmethod
    def setUpClass(cls):
        cls.proc=subprocess.Popen(['node','tests/direct_articulation_driver.mjs'],cwd=ROOT,env=os.environ.copy(),
          stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
    @classmethod
    def tearDownClass(cls):
        cls.proc.stdin.close();cls.proc.wait(timeout=120)
        if cls.proc.returncode:raise RuntimeError(cls.proc.stderr.read()[-4000:])
        cls.proc.stdout.close();cls.proc.stderr.close()
    def frame(self,when):
        s=self.w.snapshot(when,room_only=True)
        self.proc.stdin.write(json.dumps(s)+'\n');self.proc.stdin.flush()
        line=self.proc.stdout.readline()
        if not line:raise RuntimeError(self.proc.stderr.read()[-4000:])
        d=json.loads(line);packet=dict(articulation=d['report'],revision=s['roomRevision'],actionId=s['actionId'],
                        outfit=s['outfit'],clock=s['clock'],fitMotionId='')
        return s,d,packet
    def accept(self,when,packet):
        with self.w.lock,self.w.db:
            self.assertTrue(appearance.receive(self.w,packet,when,'renderer'),packet['articulation']['constraints'])
    def move(self,request,key,*,action='pose',target='custom',arguments=None,phases=(0,.21,.52,.81,1)):
        now=time.time();w=self.w;self.svc.eye_revision=w.s['roomRevision'];self.svc.eye_at=now
        with w.db:manual.write(w,dict(id=key,command='Adjust measured native controls',status='queued',executed=False,arguments=arguments or {}))
        row=manual.run(self.svc,key,provider(action,target,request))
        self.assertEqual(row['status'],'running',{k:row.get(k) for k in ('status','meaning','selected')})
        a=w.s['activity'];start=a['start'];duration=a['duration'];results=[]
        self.assertNotIn('phases',a)
        for p in phases:
            t=start+p*duration
            w.tick(t);s,d,packet=self.frame(t)
            self.assertTrue(s['paused']);self.assertEqual(s['actionId'],a['id'])
            self.assertAlmostEqual(s['progress'],p,5)
            if p==1:self.assertIsNotNone(w.s['activity'],'elapsed alone must not finish direct movement')
            self.accept(t,packet);results.append((d,packet))
        w.tick(start+duration+.03)
        row=manual.status(w,key)
        self.assertIn(row['status'],('operation-complete','operation-failed'),{k:row.get(k) for k in ('status','meaning','selected')})
        self.assertIsNone(w.s['activity']);self.assertTrue(w.s['paused'])
        return row,results
    def test_enrolled_arbitrary_joint_pose_persistence_and_physical_admission(self):
        w=self.w;w.pause(True,time.time())
        t=time.time();s,d,packet=self.frame(t);self.accept(t,packet)
        self.assertGreaterEqual(len(d['report']['positions']),29)
        self.assertEqual(len(d['report']['nativeControls']),27)
        self.assertEqual(len(d['report']['faceLandmarks']),468)
        self.assertGreater(d['anchors'],0);self.assertTrue(d['tissue'] and d['cloth'])
        self.assertEqual(d['report']['tactile']['hands']['left']['measured'],29)
        self.assertGreater(len(d['report']['environment']['parts']),0)
        before=d['report']['positions']['HandL']
        row,frames=self.move({('Head',2):12.37,('UpperArmL',0):37.1,('UpperArmL',1):25,('ForearmL',0):20,('IndexR',3):3.7},'a'*32)
        self.assertEqual(row['status'],'operation-complete',{'meaning':row.get('meaning'),'actualResult':row.get('actualResult'),'constraints':(row.get('outcome',{}).get('articulation',{}).get('measurement') or {}).get('constraints')})
        final=frames[-1][0]['report'];self.assertGreater(math.dist(before,final['positions']['HandL']),.1)
        self.assertAlmostEqual(w.s['jointOffsets']['Head'][2],12.37,5)
        stale=frames[-1][1]
        self.assertFalse(appearance.receive(w,stale,time.time(),'renderer'))
        t=time.time();s,d,packet=self.frame(t);self.accept(t,packet)
        self.assertAlmostEqual(d['report']['applied']['Head'][2],12.37,5)
        ex=native_motion_evidence.examples(w,[row['operationId']])[0]
        self.assertEqual(ex['outcome']['status'],'verified')
        self.assertEqual(len(ex['samples']),5)
        self.assertEqual(ex['samples'][-1]['posture'],'standing')
        print('native-standing',json.dumps(dict(handTravelM=math.dist(before,final['positions']['HandL']),
             updateMs=frames[-1][0]['updateMs'],senseMs=frames[-1][0]['senseMs'])))
    def test_actual_face_controls_and_explicit_learned_native_model(self):
        import native_motion_learning as learning
        w=self.w;w.pause(True,time.time());now=time.time()
        s,d,p=self.frame(now);self.accept(now,p)
        req={'jawOpen':.27,'gazeX':-.19,'smileR':.36}
        row,results=self.move(req,'d'*32,action='express')
        self.assertEqual(row['status'],'operation-complete',{k:row.get(k) for k in ('status','actualResult','meaning')})
        self.assertTrue(row['outcome']['face']['requestedControlsReached'])
        for k,v in req.items():self.assertAlmostEqual(results[-1][0]['report']['face'][k],v,4)
        # Actual measured movement examples and a deliberate label chosen by
        # this test stand in for a cognitive review. No training automatically
        # creates practice or a new resident goal.
        now=time.time();s,d,p=self.frame(now);self.accept(now,p)
        req={('Head',1):17.35,('UpperArmR',0):18.2,('IndexL',3):4.8}
        row,results=self.move(req,'e'*32,arguments={'seconds':3},phases=[i/20 for i in range(21)])
        self.assertEqual(row['status'],'operation-complete',row.get('actualResult'))
        self.assertIsNone(w.s['activity'])
        before_models=len(w.s.get('motorSkills',{}))
        fitted=learning.train(w,'Neutral measured arm and gaze calibration',[row['operationId']])
        self.assertEqual(fitted['status'],'trained',fitted.get('validation'))
        self.assertEqual(len(w.s['motorSkills']),before_models+1)
        self.assertIsNone(w.s['activity'],'review must not create mandatory practice')
        skill=w.s['motorSkills']['articulation Neutral measured arm and gaze calibration']
        self.assertTrue(skill['nets'])
        self.assertTrue(any(n.get('weights') for n in skill['nets'].values()))
        self.assertEqual(len(native_motion_evidence.examples(w,[row['operationId']])[0]['samples']),21)
        now=time.time();s,d,p=self.frame(now);self.accept(now,p)
        row,results=self.move({},'f'*32,action='learned_motion',target='Neutral measured arm and gaze calibration',
                             phases=[i/12 for i in range(13)])
        self.assertIsNone(w.s['activity'])
        receipt=row['outcome']['articulation']
        self.assertEqual(receipt['modelLabel'],'Neutral measured arm and gaze calibration')
        self.assertTrue(receipt['measurement']['localRotations'])
        self.assertIn('intended task/contact success',receipt['meaning'])
        self.assertGreaterEqual(results[-1][0]['report']['policyGeneration'],10)
        if 'bodyPose' in skill['nets']:
            self.assertEqual(len(receipt['measurement']['bodyPoseActual']),71)
            self.assertIsNotNone(receipt['bodyPoseError'])
            self.assertEqual(len(w.s['nativeBodyPose']),71)
        print('native-fit',json.dumps(dict(tracks=list(skill['nets']),validation=fitted.get('validation'),
              bodyError=receipt.get('bodyPoseError'),appliedControlOutcome=row['status'],
              domain=receipt.get('bodyDomain') and receipt['bodyDomain'].get('supported'))))
    def test_enrolled_seated_and_lying_direct_adjustment_keeps_phone_and_support(self):
        w=self.w
        # Use the real native bed entry sequence, then pause reasoning. No
        # invented live owner state; this is a disposable clothed fixture.
        t=time.time();w.begin({'action':'sit'},t);w.tick(t+60)
        self.assertEqual(w.s['posture'],'sitting')
        w.s['phoneHeld']=True;w.pause(True,t+60.01)
        # Wall time monotonically follows the simulated entry in this fixture.
        now=t+60.02;s,d,p=self.frame(now);self.accept(now,p)
        before=d['report']['positions']['HandR'];position=(w.s['x'],w.s['z'])
        with patch('sensenova_manual.time.time',return_value=now+.01):
            row,frames=self.move({('Head',1):11.2,('UpperArmR',0):22.4,('ForearmR',0):18.2,('FootL',0):6.3},'b'*32)
        self.assertEqual(w.s['posture'],'sitting');self.assertEqual((w.s['x'],w.s['z']),position);self.assertTrue(w.s['phoneHeld'])
        final=frames[-1][0]['report']
        self.assertGreater(math.dist(before,final['positions']['HandR']),.02)
        self.assertTrue(row['outcome']['articulation']['measurement']['positions'])
        # The second native baseline places the body lying; its direct edit
        # must neither stand nor discard a phone or existing free joint state.
        w.pause(False,now+2);w.begin({'action':'lie'},now+2.1);w.tick(now+7)
        self.assertEqual(w.s['posture'],'lying');w.pause(True,now+7.1)
        now+=7.2;s,d,p=self.frame(now);self.accept(now,p)
        before=d['report']['positions']['HandR']
        with patch('sensenova_manual.time.time',return_value=now+.01):
            row,frames=self.move({('Head',1):-8.1,('UpperArmR',1):19.1,('ForearmR',0):24.3,('ShinR',0):8.6},'c'*32)
        self.assertEqual(w.s['posture'],'lying');self.assertTrue(w.s['phoneHeld'])
        self.assertEqual((w.s['x'],w.s['z']),position)
        final=frames[-1][0]['report']
        self.assertGreater(math.dist(before,final['positions']['HandR']),.01)
        print('native-seated-lying',json.dumps(dict(finalConstraints=final['constraints'],floor=final['support']['floorClearance'],
              support=final['support']['supportClearance'],handTravel=math.dist(before,final['positions']['HandR']))))

if __name__=='__main__': unittest.main()
