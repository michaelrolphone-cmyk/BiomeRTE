import test from 'node:test';
import assert from 'node:assert/strict';
import {Matrix4,Object3D,Scene,Vector3} from 'three';
import {roomAttention,wardrobeAttention} from '../web/physical_attention.js';
import {buildBody,bodyResolution} from '../web/body.js';
import {lodPolicy,recordLOD} from '../web/physical_lod.js';
import {patternWear} from '../web/ivory-cloud.js';
import {Workshop} from '../web/textile_shop.js';

const V=(...p)=>new Vector3(...p);
const joint=(x,y,z)=>({matrixWorld:new Matrix4().makeTranslation(x,y,z)});
const near=(a,b)=>assert.ok(V(...a).distanceTo(V(...b))<1e-10,JSON.stringify({a,b}));
const points=(a,k)=>a.points.filter(row=>row.kind===k).map(row=>row.p);

test('current semantic attention resolves to solved bones and named material samples without publishing memory',()=>{
  const state={residentMind:{spatialAttention:{eventId:19,eventTopic:'private left hand'},
    activeAttentions:['left strap','ivory']},wardrobeItems:{top:'Ivory',bottom:'CloudSweaterShorts'}};
  const sim={joints:{HandL:joint(1,2,3),HandR:joint(-1,2,3),Chest:joint(0,1.3,0),Pelvis:joint(0,.8,0)}};
  sim.wardrobeTextiles={articles:[{slot:'top',dense:{p:[V(.15,1.3,.1),V(.01,1.3,.08)]}}]};
  const seam={joint:'Chest',points:[V(.13,.12,.04),V(.12,.12,.04)],mean:V(.12,.12,0)};
  const seams=new Map([['left_strap',seam],['right_strap',seam]]);
  const hints=wardrobeAttention(state,sim,{seams});
  assert.deepEqual(hints.focus,['HandL','left_strap','Ivory']);
  assert.equal(JSON.stringify(hints).includes('private'),false);
  near(points(hints,'focus')[0],[1,2,3]);
  near(points(hints,'focus')[1],[.12,1.42,.04]);
  near(points(hints,'focus')[2],[.01,1.3,.08]);
  // Move the solved bone, then clear the event. Neither old coordinate nor
  // old topic can keep the site focused after its source changes.
  sim.joints.HandL=joint(2,0,1);
  near(points(wardrobeAttention(state,sim),'focus')[0],[2,0,1]);
  state.residentMind={};
  assert.deepEqual(wardrobeAttention(state,sim,{seams}).points,[]);
});

test('native contacts, measured grips, planned seams and eye channels keep distinct frames and meanings',()=>{
  const sim={joints:{Head:joint(0,1.5,0),Chest:joint(0,1,0)},contact15:{
    hands:{L:{index:V(10,20,30),thumb:V(9,20,30),pinch:V(9.5,20,30),probes:[{p:V(8,22,29)}]}},
    holds:{L:{probe:0}},intent:{L:0},pointer:{hit:{},prev:V(5,0,0),cursor:V(10,0,0)}}};
  const state={physicalLOD:{mode:'full'}},plan={L:V(.1,.02,.03),seam:{joint:'Chest'}};
  const before=JSON.stringify([sim,state,plan]);
  const hints=wardrobeAttention(state,sim,{plan});
  near(hints.gaze.origin,[0,1.557,.103]);near(hints.gaze.direction,[0,0,1]);
  assert.equal(hints.policy.mode,'full');
  near(points(hints,'hand')[0],[.024,.048,.072]);
  near(points(hints,'touch')[0],[.0192,.0528,.0696]);near(points(hints,'touch')[1],[.012,0,0]);
  near(points(hints,'intent')[0],[.0228,.048,.072]);near(points(hints,'intent')[1],[.024,0,0]);
  near(points(hints,'intent')[2],[.1,1.02,.03]);
  const changed=wardrobeAttention(state,sim,{plan:{...plan,cancelled:true},readings:{gazeY:.65}});
  assert.ok(changed.gaze.direction[1]>.4);assert.equal(points(changed,'intent').length,2);
  assert.equal(JSON.stringify([sim,state,plan]),before);
});

test('world hand pads and operation targets stay distinct from measured touch, even during a miss',()=>{
  const eyes=new Object3D();eyes.position.set(-1,1,0);eyes.rotation.set(0,-Math.PI/2,0);
  const state={spatialAttention:{topic:'quilt'},quiltSurface:{positions:[0,0,0,1340,570,-300,0,0,0]},
    fabricOperation:{start:[.1,0,.1],goal:[.4,.6,.3]},textileOperation:{id:'cloth-1',goal:[.2,0,.4]}};
  const pose={pads:{right:{index:[.9,.2,.7],thumb:[.89,.2,.7]}}};
  const initial=roomAttention(state,pose,undefined,eyes);
  near(initial.gaze.origin,[-1,1,0]);near(initial.gaze.direction,[1,0,0]);
  assert.deepEqual(points(initial,'touch'),[]);
  assert.equal(points(initial,'intent').length,3);
  near(points(initial,'focus')[0],[1.34,.57,-.3]);
  pose.physicalAttention=initial;
  state.fabricHold={handPosition:[.7,.3,.12]};
  const updated=roomAttention(state,pose);
  assert.deepEqual(updated.gaze,initial.gaze);
  near(points(updated,'touch')[0],[.7,.3,.12]);
});

test('moving scissors and needle refinement follow the real Workshop cutting and piercing geometry',()=>{
  const t={kind:'scissors',p:[1,.8,-2],yaw:Math.PI/2,id:'scissors-3',press:0};
  const shop={tools:[t],holds:{right:{id:t.id,at:[1,.8,-2]}}};
  const stroke=points(roomAttention({}, {}, shop),'construction');
  let actual;
  Workshop.prototype.act.call({slice:(a,b)=>{actual=[a,b];}},t,1,[]);
  near(stroke[0],actual[0].toArray());near(stroke.at(-1),actual[1].toArray());
  Object.assign(t,{kind:'needle',press:0,p:[-1,.8,2],yaw:-.3});
  const updated=points(roomAttention({}, {}, shop),'construction');
  Workshop.prototype.act.call({stitch:(_,p)=>{actual=p;}},t,1,[]);
  assert.equal(updated.length,1);near(updated[0],actual.toArray());
  t.press=0;shop.holds={};assert.deepEqual(roomAttention({}, {}, shop).points,[]);
});

test('browser fabricBody passes the current world-space camera and LOD through an articulated update',t=>{
  const ctx=new Proxy({},{get:()=>()=>({addColorStop(){}})}),old=globalThis.document;
  globalThis.document={createElement:()=>({getContext:()=>ctx})};
  t.after(()=>{globalThis.document=old;});
  const body=buildBody(new Scene());
  assert.equal(body.inspectPhysicalLOD(),null);
  assert.throws(()=>body.requestFullResolution(),/No built wardrobe pattern/);
  const state={x:-1.7,z:1.4,yaw:.9,posture:'standing',physicalLOD:{mode:'adaptive',spacingM:.021},
    residentMind:{spatialAttention:{topic:'right hand'}}};
  body.update(state,0);
  const p=body.fabricBody(),a=p.physicalAttention;
  assert.deepEqual(a.policy,state.physicalLOD);assert.deepEqual(a.focus,['HandR']);
  near(points(a,'focus')[0],p.joints.HandR);
  near(a.gaze.origin,body.eyes.getWorldPosition(V()).toArray());
  near(a.gaze.direction,body.eyes.getWorldDirection(V()).negate().toArray());
});

test('body resolves the current physical pattern and retains the original release owner through a swap',()=>{
  const mesh={id:'cloth',faces:[[]],p:[V()]};
  // Supply a tiny article fixture in place of the private portrait. Both
  // methods and the associated owner of the scope are the real pattern API.
  const make=()=>Object.defineProperty(patternWear({contact15:{}}),'articles',{value:[]});
  let current=make();
  const body=bodyResolution(()=>current),first=current;
  assert.throws(()=>body.requestFullResolution(),/No built wardrobe pattern/);
  current.articles.push({m:mesh,dense:mesh});
  const release=body.requestFullResolution();
  assert.equal(lodPolicy({},first).mode,'full');
  assert.equal(body.inspectPhysicalLOD(),null);
  recordLOD(first,{accepted:true,adaptive:[],lod:{mode:'full'}},first.articles);
  const reading=body.inspectPhysicalLOD();assert.equal(reading.full,true);
  reading.articles[0].physicalFaces=0;
  assert.equal(body.inspectPhysicalLOD().articles[0].physicalFaces,1);
  current=make();current.articles.push({m:mesh,dense:mesh});
  const next=body.requestFullResolution();
  release();release();
  assert.equal(lodPolicy({},first).mode,'adaptive');
  assert.equal(lodPolicy({},current).mode,'full');
  assert.equal(body.inspectPhysicalLOD(),null);
  next();
});
