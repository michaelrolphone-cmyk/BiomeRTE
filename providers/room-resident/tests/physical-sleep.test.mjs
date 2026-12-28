import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3,Group,Box3} from 'three';
import {PhysicalIslandSleep,islandBounds,supportedIsland} from '../web/physical_sleep.js';
import {box,capsule,describeCollider,H,saveDynamics,quiltController,quant,Sheet} from '../web/room_fabric.js';
import {panel,pack,cut} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth} from '../web/textile_physics.js';
import {textileController} from '../web/textile_view.js';
import catalog from '../web/objects.json' with {type:'json'};
const V=(...v)=>new Vector3(...v),floor=box('floor',[0,-.05,0],[1,.1,1]);
const supported=m=>Object.keys(m.contacts||{}).length>0;
const make=(y=.04)=>panel({id:'neutral',material:PRESETS.cotton,width:.04,length:.04,pitch:.02,center:[0,y,0]});
test('real unsupported gravity fall, accepted supported equilibrium, clock freeze and support motion wake',()=>{
 const m=make(.045),island=new PhysicalIslandSleep(),dt=H;
 let accepted=0,fall=0,settledAt=null,clock=0;
 const started=performance.now();
 for(let i=0;i<500;i++){
   island.environment(islandBounds([m]),[floor],describeCollider);
   if(island.sleeping){settledAt=i;break;}
   const before=island.before([m]),report=stepCloth([m],[floor],[],[],{dt});
   accepted++;clock+=dt;
   if(!supported(m))fall++;
   island.observe(before,[m],{dt,report,supported:supported(m)});
 }
 assert.ok(fall>0);assert.ok(settledAt!==null,JSON.stringify({accepted,fall,reason:island.reason}));
 const freeze=JSON.stringify(pack(m)),proof=island.certificate(),at=performance.now();
 for(let i=0;i<1000;i++){
   island.environment(islandBounds([m]),[floor,box('far',[3+i*.001,1,3],[.1,.1,.1])],describeCollider);
   assert.ok(island.sleeping);
 }
 const sleptMs=performance.now()-at;
 assert.equal(JSON.stringify(pack(m)),freeze);assert.ok(Math.abs(clock-accepted*dt)<1e-12);
 const restored=new PhysicalIslandSleep();restored.environment(islandBounds([m]),[floor],describeCollider);assert.ok(restored.restore(proof));
 const swept=capsule('hand',V(1,.02,0),V(1,.02,.02),.03,V(-1,.02,0),V(-1,.02,.02));
 island.environment(islandBounds([m]),[floor,swept],describeCollider);assert.equal(island.sleeping,false);
 island.environment(islandBounds([m]),[box('floor',[2,-.05,0],[1,.1,1])],describeCollider);assert.equal(island.sleeping,false);
 const prior=m.p.map(v=>v.clone());const report=stepCloth([m],[],[],[],{dt});
 assert.ok(report.checked&&m.p.some((v,i)=>v.distanceTo(prior[i])>1e-6));
 console.log('native sleep metrics',JSON.stringify({accepted,fall,settledAt,clock,wallMs:performance.now()-started,sleptMs,skippedIntervals:1000,retained:true}));
});
test('retained elastic state is not a veto, but unresolved work and stress evolution are',()=>{
 const m=make(.02),island=new PhysicalIslandSleep();
 const shape=box('support',[0,-.05,0],[1,.1,1]);
 island.environment(islandBounds([m]),[shape],describeCollider);
 for(let i=0;i<12;i++)island.observe(island.before([m]),[m],{dt:H,supported:true,report:{checked:true,totalJ:100,membraneJ:80,gravityJ:20}});
 assert.ok(island.sleeping);
 const proof=island.checkpoint(),restored=new PhysicalIslandSleep();restored.restoreCheckpoint(proof);
 assert.ok(restored.sleeping);assert.deepEqual(restored.checkpoint(),proof);
 restored.observe(restored.before([m]),[m],{dt:H,supported:true,report:{checked:true,accepted:false}});
 assert.equal(restored.sleeping,false);
 const before=island.before([m]);m.relaxedStrain=[.1];
 island.observe(before,[m],{dt:H,supported:true,report:{checked:true}});
 assert.equal(island.sleeping,false);
});
test('existing quilt controller freezes only actual accepted clock and wakes on a swept pad/contact',()=>{
 const pivot=new Group();pivot.position.fromArray(catalog.quilt.center);
 const c=quiltController(pivot,catalog,new Map([['quilt',{pivot}]]));
 const s={textiles:{},roomRevision:'test'};let calls=0;
 // Deterministic endpoint verdict fixture; the first test uses real solver.
 const accepted=([m])=>{calls++;m.contactNodes.mattress=new Set([0]);return {checked:true,accepted:true};};
 for(let i=0;i<14;i++)c.update(s,null,true,i*H*1.00001,accepted);
 assert.equal(c.awake(),false);const n=calls,bytes=JSON.stringify(saveDynamics(c.sheet.mesh)),clock=c.materialClock;
 const settled=c.read();assert.ok(settled.sleepState);
 const pivot2=new Group();pivot2.position.fromArray(catalog.quilt.center);
 const loaded=quiltController(pivot2,catalog,new Map([['quilt',{pivot:pivot2}]]));
 loaded.update({...s,quiltSurface:settled},null,true,0,()=>assert.fail('recomputed durable sleeping state'));
 assert.equal(loaded.awake(),false);assert.deepEqual(loaded.materialClock,clock);
 assert.equal(JSON.stringify(saveDynamics(loaded.sheet.mesh)),bytes);

 const ghost={joints:{UpperArmL:[4,1,4],ForearmL:[4,.9,4],HandL:[4,.8,4]}};
 c.update(s,()=>ghost,true,15*H,accepted);
 assert.equal(calls,n);assert.equal(JSON.stringify(saveDynamics(c.sheet.mesh)),bytes);assert.deepEqual(c.materialClock,clock);
 // Pose sample near the sheet immediately retires sleep, before material work.
 let t=16.01*H;const pt=c.sheet.p[160];const hand={joints:{UpperArmL:[pt.x,pt.y+.20,pt.z],ForearmL:[pt.x,pt.y+.08,pt.z],HandL:[pt.x,pt.y,pt.z]}};
 c.update(s,()=>hand,true,t,accepted);assert.ok(c.awake());assert.ok(calls>n);
});

test('actual workshop passive connected set sleeps, then support change and cutting epoch wake it',()=>{
 const m=make(.045),root=new Group(),def={floor:{center:[0,-.05,0],size:[1,.1,1]}};
 const c=textileController(root,def,null),state={roomRevision:'test',physicalEpoch:'world',actionId:'',
    textiles:{epoch:'shop',seq:0,serial:0,tools:[],pieces:[pack(m)],seams:[],holds:{},events:[]},objects:{}};
 let i=0;
 for(;i<200&&((i===0)||c.awake());i++)c.update(state,null,true,i*H*1.000001);
 assert.ok(!c.awake(),JSON.stringify(c.sleepStatus()));const snap=c.shop.snapshot(),packet=c.pending(state,10000);
 assert.ok(packet?.state.sleepState&&packet.settled);
 const before=performance.now();
 for(let j=1;j<=200;j++)c.update(state,null,true,(i+j)*H*1.000001);
 assert.deepEqual(c.shop.snapshot(),snap);
 console.log('workshop sleep metrics',JSON.stringify({settledOuterFrames:i,skippedFrames:200,wallMs:performance.now()-before}));
 state.objects.floor=[2,-.05,0,0];
 c.update(state,null,true,(i+201.01)*H);assert.ok(c.awake());
 assert.ok(c.shop.seq>snap.seq);
 const cutPieces=cut(make(.045),V(-.03,.045,0),V(.03,.045,0),V(0,1,0),.02,()=> 'cut-child');
 assert.ok(cutPieces.length>1);
 state.textiles={...state.textiles,epoch:'cut-shop',seq:c.shop.seq+1,pieces:cutPieces.map(pack)};
 c.update(state,null,true,(i+202.1)*H);assert.ok(c.awake());assert.equal(c.shop.meshes.length,cutPieces.length);

});

test('isolated airborne internal contact is not support; an actual stitched support path is',()=>{
 const a=make(),b=make();a.id='a';b.id='b';
 a.contacts={b:1};b.contacts={a:1};assert.equal(supportedIsland([a,b]),false);
 a.contacts.floor=1;assert.equal(supportedIsland([a,b]),true);
 b.contacts={};a.contacts={floor:1};assert.equal(supportedIsland([a,b]),false);
 assert.equal(supportedIsland([a,b],[],[{kind:'stitch',a:{id:'a'},b:{id:'b'}}]),true);
});

test('moving rigid tools contribute their predicted physical sweep, not only display bounds',()=>{
 const tool={id:'tool',p:[-1,.02,0],size:[.02,.02,.02],vx:2/H,vy:0,vz:0};
 const target=new Box3(V(-.04,-.04,-.04),V(.04,.04,.04));
 assert.equal(islandBounds([], [tool]).intersectsBox(target),false);
 assert.equal(islandBounds([], [tool],H).intersectsBox(target),true);
});
