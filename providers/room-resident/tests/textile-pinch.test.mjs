import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Group} from 'three';
import {V,panel,pack} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {Workshop} from '../web/textile_shop.js';
import {H,padReading,pinchDepth,quiltController,initialSheet} from '../web/room_fabric.js';

// Measured radii, prescribed probe paths. These are solver/controller
// tests. Only an enrolled physical replay can qualify digit articulation.
const thumbRadiusM=.00875818873213845,indexRadiusM=.007091996729438942;
const pose=(p,gap=.015)=>({silk:true,pads:{right:{
 thumbRadiusM,indexRadiusM,
 thumb:[p.x,p.y-(gap+thumbRadiusM-indexRadiusM)/2,p.z],
 index:[p.x,p.y+(gap-thumbRadiusM+indexRadiusM)/2,p.z]}}});
const id='cloth-1',uv=[.02,.02],centre=V(0,.4,0);
const stock=()=>({seq:0,serial:1,epoch:'test',pieces:[
 pack(panel({id,width:.04,length:.04,center:centre.toArray(),material:PRESETS.cotton}))
],tools:[],holds:{},seams:[],events:[]});
const cmd=(action,p=centre)=>({action,id,uv,hand:'right',goal:p.toArray()});

test('unequal native radii centre the contact surfaces. A sub-2 mm opening releases thin cloth',()=>{
 const shop=new Workshop(stock());
 const half=PRESETS.cotton.thickness/2;
 const read=gap=>padReading(pose(centre,gap).pads.right,true);
 assert.equal(pinchDepth(read(.022192),centre,half),0);
 assert.ok(read(.015).at.distanceTo(centre)<1e-12);
 assert.ok(shop.step(pose(centre),[],cmd('take_textile'),1,'take'));
 assert.equal(shop.holds.right.id,id);
 for(let i=1;i<=5;i++){
   const goal=centre.clone().add(V(.001*i,0,0));
   assert.ok(shop.step(pose(goal),[],cmd('move_textile',goal),1,'move'+i));
   const {integration,touches:{right:r}}=shop.observation;
   assert.ok(integration.checked&&integration.workBoundJ>0);
   assert.ok(r.forceEstimateN>0&&r.forceEstimateN<=2*PRESETS.cotton.response.staticFriction*180*.001371);
   assert.ok(r.slipM<.0001&&shop.point({id,uv}).distanceTo(goal)<.0001);
 }
 const p=shop.point({id,uv});
 assert.ok(shop.step(pose(p,.0165),[],cmd('release_textile',p),1,'open'));
 assert.equal(shop.events.at(-1).kind,'released');
 assert.equal(shop.holds.right,undefined);
 assert.equal(shop.observation.touches.right,undefined);
 assert.ok(shop.point({id,uv}).y<p.y);
});

test('rejected first pinch cannot leak pressure, identity or a final verdict. Lateral slip is not release',()=>{
 const shop=new Workshop(stock()),start=shop.snapshot();
 assert.equal(shop.step(pose(centre),[],cmd('take_textile'),.8,'take',()=>({accepted:false})),false);
 assert.deepEqual(shop.holds,{});assert.deepEqual(shop.observation.touches,{});
 assert.deepEqual(shop.snapshot().pieces,start.pieces);
 assert.equal(shop.observation.complete,false);assert.equal(shop.lastReading,undefined);
 assert.equal(shop.lastPads,null);assert.ok(!shop.changed);
 assert.ok(shop.step(pose(centre),[],cmd('take_textile'),1,'take'));
 assert.equal(shop.holds.right.id,id);
 const resumed=new Workshop(shop.snapshot());
 assert.ok(resumed.step(pose(V(.016,.4,0)),[],cmd('release_textile'),1,'open'));
 assert.equal(resumed.events.at(-1).kind,'lost contact');
 assert.equal(resumed.observation.effect,false);
});

test('restored thin grip can open across the contact span only at its saved material point',()=>{
 const shop=new Workshop(stock());
 shop.step(pose(centre),[],cmd('take_textile'),1,'take');
 const saved=shop.snapshot();
 for(const shifted of [false,true]){
   const resumed=new Workshop(saved);
   if(shifted)resumed.holds.right.at[0]+=.1;
   const p=resumed.point({id,uv});
   assert.ok(resumed.step(pose(p,.0165),[],cmd('release_textile',p),1,'open'));
   assert.equal(resumed.observation.effect,!shifted);
   assert.equal(resumed.events.at(-1).kind,shifted?'lost contact':'released');
   assert.equal(resumed.holds.right,undefined);
   assert.ok(resumed.point({id,uv}).y<p.y);
 }
});

test('a failed quilt approach is reported but does not consume subsequent accepted contact',()=>{
 const pivot=new Group(),q=quiltController(pivot,{quilt:{center:[0,0,0]}},new Map([['quilt',{pivot}]]));
 const c=initialSheet()[161],grasp={actionId:'pinch',physicalEpoch:1,clock:0,progress:.7,
   textiles:stock(),fabricOperation:{action:'grasp_fabric',hand:'right',uv:[.5,.5],start:c.toArray()}};
 q.update(grasp,()=>pose(c,.022192),true,0,()=>({accepted:false}));
 const failed=q.read();
 assert.equal(failed.outcome,'integration-rejected');assert.equal(failed.grip,null);
 assert.equal(failed.mechanics.handForceEstimateN,0);assert.equal(failed.materialClock.acceptedSteps,0);
 q.update({...grasp,progress:1,clock:H},()=>pose(c,.022192),true,H);
 const accepted=q.read();
 assert.equal(accepted.materialClock.attemptedSteps,2);assert.equal(accepted.materialClock.acceptedSteps,1);
 assert.equal(accepted.outcome,'held');assert.equal(accepted.grip.hand,'right');
 assert.equal(accepted.contactDiagnostic.last.contactTest,'contact-established');
});

test('machine feed begins at the resolved face witness. Rejection restores feed travel',()=>{
 const s=stock();
 s.tools.push({id:'machine-2',kind:'machine',p:[0,.39,0],yaw:0,feedLeft:.004,pitch:.004,bottom:.028});
 const shop=new Workshop(s);
 let seen=0;
 const step=()=>shop.step({joints:{}},[],null,0,'',(_,shapes,seams,handles)=>{
   for(const h of handles){
     seen++;assert.ok(h.origin.distanceTo(shop.point(h))<1e-12);
     assert.ok(Math.abs(h.origin.distanceTo(h.goal)-.0014)<1e-12);
   }
   throw Object.assign(new RangeError('test rollback'),{detail:{gain:1}});
 });
 assert.equal(step(),false);assert.ok(seen);
 assert.equal(shop.tools[0].feedLeft,.004);assert.deepEqual(shop.tools[0].p,s.tools[0].p);
});
