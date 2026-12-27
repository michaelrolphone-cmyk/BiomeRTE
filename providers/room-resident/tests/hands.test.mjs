import {test} from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {gunzipSync} from 'node:zlib';
import {Vector3,Quaternion,Scene,Euler} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {buildBody} from '../web/body.js';
import {fitHands,articulate,postureFor} from '../web/hands.js';

const v=(...p)=>new Vector3(...p);
const trial=(gap=0.014,height=.86)=>({
  grip:{id:'brush',hands:[{
    side:-1,axis:[-1,0,0],weight:1,thumb:[-.1-gap,height+.023,.37],
    fingers:[0,1,2,3].map(i=>[-.1+gap,height+.015*(1.5-i),.37])
  }]}
});
const fit=s=>fitHands(s,v,new Quaternion());

test('digits flex independently, the wrist follows the commanded pinch even when the item slips',()=>{
  const active=trial(), open=fit(trial(.026)),closed=fit(active);
  assert.ok(closed[0].angles.Index[1]>open[0].angles.Index[1]);
  const edits={};
  for(const d of ['Thumb','Index','Middle','Ring','Little'])edits[d+'R']=[0,0,0,0];
  articulate(closed,edits);
  assert.ok(edits.ThumbR[0]>15&&edits.MiddleR[1]>20);
  assert.notDeepEqual(edits.LittleR,edits.IndexR);
  active.objects={brush:[.52,.1,.87,0]};
  assert.deepEqual(fit(active),closed);
  const floor=postureFor(fit(trial(.014,.03)));
  assert.ok(floor.squat>.28&&floor.bend>.9);
});

test('a released handset and the camera stay at the measured world pose through locomotion',()=>{
  const body=buildBody(new Scene());
  const phone=[-.36,.811,-2.05,.8];
  for(const yaw of [0,.81,-1.2]){
    body.update({action:'walk',x:.2,z:.9,platform:.4,distance:.2,moving:true,
      progress:.5,yaw,objects:{phone}});
    assert.ok(body.phone.getWorldPosition(v()).distanceTo(v(...phone))<1e-6);
    assert.ok(body.screen.getWorldPosition(v()).distanceTo(v(...phone))<.01);
    assert.equal(body.root.position.y,.4);
  }
});

// Use the live Python planner, a private model supplied by the test runner
// and the native contact probes after deformation. No model data is copied.
test('measured thumb and index pads meet the commanded contacts on the articulated rig',
 {skip:!process.env.PORTRAIT_PACK},async()=>{
  const frames=JSON.parse(execFileSync('python3',['-B','-c',`
import grasp,json
out=[]
for key,mode,points in [('phone','pick',[.42,.61,.93]),('brush','apply',[.14,.4,.6]),
                        ('bed','move',[.36]),('rug','move',[.36]),('book_1','move',[.36])]:
    x,z,yaw=grasp.stance(dict(x=.1,z=-1.54),key)
    s=dict(x=x,z=z,yaw=yaw)
    goal=grasp.destination(s,key) if mode=='move' else None
    a=grasp.plan(s,key,goal,mode=mode)['grasp']
    for t in points:
        state=dict(progress=t,action='pick_up' if mode=='pick' else mode)
        grasp.sample(state,a,t)
        out.append(state)
# Verify the actual world-planned approach, carry and release poses for
# every object. Both hands and the step height matter on high shelves.
import tempfile,world
from pathlib import Path
with tempfile.TemporaryDirectory() as d:
    w=world.World(Path(d)/'room.sqlite',0,silk=True)
    for key in grasp.OBJECTS:
        state=dict(w.s,outfit='Berry' if key=='outfit_pink' else 'Pink')
        activity=world.motion(state,dict(action='move_object',target=key),0)
        assert not activity.get('failure'), (key,activity.get('failure'))
        if 'fabricOperation' in activity:
            # A loose quilt has no rigid two-hand trajectory or object pivot.
            # Its real opposed pads and held material are exercised together
            # by qualify_room_fabric.py through the same native world path.
            assert key=='quilt' and activity['fabricOperation']['action']=='carry_fabric'
            assert not activity.get('grasp') and not activity.get('fabricReceipt')
            continue
        step=activity['phases'][-1]['motion']
        for dt in (.72,step['duration']*.49,step['duration']-1.01):
            snap=world.sample(dict(state,activity=activity),step['start']+dt)
            assert snap['grip']['contact'],key
            out.append({k:snap[k] for k in ('action','target','x','z','yaw','moving','platform',
                       'progress','distance','objects','outfit','grip')})
    w.db.close()
print(json.dumps(out))
`],{cwd:new URL('../',import.meta.url),maxBuffer:4*1024*1024}));
  const pack=gunzipSync(readFileSync(process.env.PORTRAIT_PACK));
  const m=12+pack.readUInt32LE(0),p=m+pack.readUInt32LE(4);
  const source=pack.toString('utf8',p).replaceAll('"three"',JSON.stringify(import.meta.resolve('three')));
  const kit=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));
  const bytes=(a,b)=>pack.buffer.slice(pack.byteOffset+a,pack.byteOffset+b);
  globalThis.ProgressEvent??=class extends Event {};
  globalThis.self??=globalThis;
  globalThis.createImageBitmap??=async()=>({width:1,height:1});
  const gltf=await new GLTFLoader().parseAsync(bytes(12,m),'');
  let sim;
  class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this}}
  const body=buildBody(new Scene());
  await body.loadPortrait(gltf,bytes(m,p),{...kit,Mechanics:Measured});
  if(!sim.contact15)return;
  let clock=1;
  for(const f of frames){
    body.update(f,clock+=1/24);
    for(const h of f.grip.hands){
      const measured=sim.contact15.hands[h.side===1?'L':'R'];
      const world=p=>p.clone().multiplyScalar(.0024).applyMatrix4(body.root.matrixWorld);
      for(const [point,target] of [[measured.thumb,h.thumb],[measured.index,h.fingers[0]]]){
        const error=world(point).distanceTo(v(...target));
        assert.ok(error<.012,f.grip.id+' pad error '+error);
      }
    }
    if(f.action==='apply'&&f.progress>.25){
      const [x,y,z,yaw,pitch]=f.objects.brush;
      const tip=v(0,.1,0).applyEuler(new Euler(pitch,yaw,0,'YXZ')).add(v(x,y,z));
      const local=sim.joints.Head.worldToLocal(tip);
      assert.ok(local.z>.066&&local.z<.102&&Math.abs(local.x)<.046);
      assert.ok(local.y>.012&&local.y<.08);
    }
  }
});

test('a supported pinch keeps its calibrated pad midpoint and opening while the wrist clears the table',()=>{
 const table={kind:'table',p:[1.47,.762,1.48],size:[1.22,.044,.7],yaw:0};
 for(const side of [-1,1])for(const gap of [.02,.024,.034,.048]){
  const center=[1.51,.773,1.51],half=side*gap/2;
  const hand={center,weight:1,side,axis:[side,0,0],thumb:[center[0]+half,center[1],center[2]],
    fingers:[0,1,2,3].map(i=>[center[0]-half,center[1],center[2]+.016*i])};
  const state={grip:{id:'textiles',hands:[hand]},textiles:{tools:[]}};
  const [free]=fit(state);
  state.textiles.tools=[table];
  const [supported]=fit(state);
  assert.ok(supported.wrist.y>=table.p[1]+.044+.009);
  assert.deepEqual(supported.angles,free.angles);
  const localMid=v(...center).sub(free.wrist).applyQuaternion(free.rotation.clone().invert());
  assert.ok(localMid.applyQuaternion(supported.rotation).add(supported.wrist).distanceTo(v(...center))<1e-10);
  state.textiles.tools=[{...table,p:[.1,.762,.1]}];
  assert.deepEqual(fit(state)[0],free);
 }
});

test('a partly released supported grip clears the wrist barrier over the work surface',()=>{
  const body=buildBody(new Scene(),{preview:true});
  const table={kind:'table',p:[0,.762,.48],size:[1.22,.044,.7],yaw:0};
  const hand={center:[-.12,.773,.4],side:-1,axis:[-1,0,0],thumb:[-.144,.773,.4],
    fingers:[0,1,2,3].map(i=>[-.096,.773,.4+.016*i]),close:0};
  for(const weight of [1,.9,.8,.7,.6,.5]){
    const state={grip:{id:'textiles',held:1,hands:[{...hand,weight}]},action:'release_textile',
      progress:1-weight/2,textiles:{tools:[table]}};
    body.update(state,0);
    const {HandR:wrist,ForearmR:elbow}=body.fabricBody().joints;
    assert.ok(wrist[1]-.044>=table.p[1]+.009);
    assert.ok(elbow[1]-.056>=table.p[1]+.009);
  }
});
