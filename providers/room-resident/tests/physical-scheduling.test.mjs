import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Scene,Vector3} from 'three';
import {buildBedroom} from '../web/bedroom.js';
import {runScene,sceneVersion} from '../web/textile_async.js';
import {panel,V} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth,stepClothSteps} from '../web/textile_physics.js';
import {solveImplicitContactMetric} from '../web/textile_contact_metric.js';
import {Sheet,saveDynamics} from '../web/room_fabric.js';

test('a scheduler interruption cannot count a trial or move a grip',async()=>{
 const make=()=>panel({id:'swatch',material:PRESETS.jersey,width:.12,length:.08,pitch:.04,center:[0,.2,0]});
 const makeGrip=()=>({id:'swatch',uv:[.06,.04],goal:V(.001,.2,0),capacityN:1});
 const a=make(),b=make(),c=make(),h=makeGrip(),g=makeGrip(),k=makeGrip();
 const expected=stepCloth([a],[],[],[h]);
 let turns=0;
 const run=(m,grip,present)=>runScene(()=>stepClothSteps([m],[],[],[grip],{shouldYield:()=>true}),present,
    ()=>0,async()=>{turns++});
 const result=await run(b,g,()=>{});
 assert.ok(turns>=6);
 assert.deepEqual(result,expected);
 assert.deepEqual(b,a);assert.deepEqual(g,h);
 const before=structuredClone([c.p,c.prev]);
 await assert.rejects(run(c,k,()=>{throw Error('superseded')}),/superseded/);
 assert.deepEqual(structuredClone([c.p,c.prev]),before);
 assert.equal(k.forceEstimateN,undefined);
});

test('new observations do not replace the physical generation',()=>{
 const s={actionId:'hold',physicalElapsed:5,physicalEpoch:3,roomRevision:4,portraitDigest:'a',
   objects:{bed:[0,0,0]},textiles:{epoch:2,seq:3},quiltSurface:{seq:8}};
 const valid=sceneVersion(s,9,4);
 assert.ok(valid({...s,physicalElapsed:6,clock:300,observer:{lens:'room'},quiltSurface:{seq:9}}));
 for(const change of [{actionId:'other'},{physicalEpoch:4},{roomRevision:5},{physicalElapsed:1},
   {objects:{bed:[.001,0,0]}},{textiles:{epoch:3,seq:1}},{textiles:{epoch:2,seq:5}},
   {quiltSurface:{seq:10}},{portraitDigest:'b'}])assert.equal(valid({...s,...change}),false);
});

test('only identical active tangents reuse the factor. Native fallback keeps the same solution',()=>{
 const m={mass:Float64Array.of(1,1,1),diag:Float64Array.of(1,1,1),terms:[]};
 const rows=[{gradient:new Map([[0,new Vector3(1,0,0)]]),depth:.01}];
 const events=[];
 const r=solveImplicitContactMetric([m],rows,50,1e-8,e=>events.push(e));
 const primal=events.filter(e=>e.phase==='primal');
 assert.ok(primal.length>1&&!primal[0].reused&&primal.some(e=>e.factorReused));
 const other=solveImplicitContactMetric([m],rows,50,1e-8,null,()=>null);
 assert.deepEqual(r,other);assert.ok(r.remaining<=1e-8);
 assert.ok(primal.every(e=>e.lineSearchMs>=0&&e.factorMs>=0));
});

test('a suspended joined scene never re-enters the writer or exposes speculative sensors',async t=>{
 const context=new Proxy({},{get:()=>()=>({addColorStop(){}})});
 const old=globalThis.document;
 globalThis.document={createElement:()=>({getContext:()=>context})};
 t.after(()=>{globalThis.document=old});
 const room=buildBedroom(new Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}});
 t.after(()=>room.dispose());
 const q=new Sheet(),xyz=q.p.flatMap(v=>v.toArray().map(n=>Math.round(n*1000)));
 q.mesh.refinement=2;q.mesh.refinementPhase=1;
 const s={quiltSurface:{seq:22,positions:xyz,previous:xyz,dynamics:saveDynamics(q.mesh)},
    textiles:{epoch:1,seq:2,serial:1,tools:[],pieces:[],holds:{},seams:[],events:[]},
    silk:true,roomRevision:10,objects:{},outfit:'Pink',clock:40};
 // An earlier observation can match the current operation even while
 // the next numerical trial has changed holds and incremented seq.
 room.textiles.update(s,()=>({}),true,-1/45);
 assert.ok(room.textileSensors.padFeedback(s));
 let calls=0;
 await assert.rejects(room.updateAsync(s,{wall:0},()=>({}),true,()=>{
   calls++;
   assert.throws(()=>room.update(s,0),/in progress/);
   assert.deepEqual(room.textileSensors.readings(),[]);
   assert.equal(room.textileSensors.padFeedback(s),undefined);
   assert.equal(room.quiltPhysics.pending(),null);
   throw Error('newer world');
 }),/newer world/);
 assert.equal(calls,1);
 assert.equal(room.quiltPhysics.pending(),null);
 assert.equal(room.textiles.shop,null);
 assert.equal(room.quiltPhysics.sheet,null);
 const later={...s,roomRevision:11};
 await room.updateAsync(later,{wall:.03},()=>({}),true);
 const r=room.quiltPhysics.pending();
 assert.equal(r.revision,11);assert.equal(r.seq,23);
 assert.equal(r.materialClock.attemptedSteps,1);
 assert.equal(r.materialClock.acceptedSteps,+r.mechanics.accepted);
});

test('checkpoint custody sees actual cross-clock reaction without accepted flag',async()=>{
 const {retainedRigReaction}=await import('../web/textile_async.js');
 const {coupleSurfaces}=await import('../web/textile_physics.js');
 const make=(id,y)=>panel({id,material:PRESETS.cotton,width:.06,length:.06,pitch:.015,center:[0,y,0]});
 const a=make('room',.5),b=make('body',.5003);
 a.stepSeconds=b.stepSeconds=1/45;let committed=0;
 const reaction=coupleSurfaces([a],[b],1/45,()=>{committed++;return true;});
 assert.ok(committed>0);assert.ok(retainedRigReaction(reaction),JSON.stringify(reaction));
 assert.equal(retainedRigReaction({...reaction,accepted:false}),false);
 assert.equal(retainedRigReaction(coupleSurfaces([make('other',.5)],[make('far',1)])),false);
});
