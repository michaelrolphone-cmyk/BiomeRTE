import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Group} from 'three';
import {worker} from './textile-batch-worker.mjs';
import {panel,pack} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {quiltController,Sheet,H,saveDynamics,quant,box} from '../web/room_fabric.js';
import {sceneSolver,textileController} from '../web/textile_view.js';
import {RemoteTextileDriver} from '../web/textile_remote_client.js';
import {runScene} from '../web/textile_async.js';

const patch=()=>panel({id:'cloth-1',width:.09,length:.09,pitch:.03,center:[0,1,0],material:{...PRESETS.cotton,color:'#eee'}});
const control=()=>({roomRevision:2,physicalEpoch:2,actionId:'',physicalElapsed:0});
const plan=()=>Array.from({length:3},()=>({shapes:[],handles:[],options:{dt:H}}));
const pose=x=>({joints:{ForearmL:[x,.7,0],HandL:[x,.4,0]},pads:{right:{thumb:[x,1.2,0],index:[x,.8,0],radiusM:.016}}});

// Keep the real catch-up clocks, per-tool gravity and streamed moving hand.
// The static first step intentionally has no remote window.
async function run(driver,{sheet=true,tool=true,active=false}={}){
 const pivot=new Group(),catalog={quilt:{center:[0,0,0]}},items=new Map([['quilt',{pivot}]]);
 const quilt=quiltController(pivot,catalog,items),view=textileController(new Group(),catalog,items);
 const textiles={epoch:'e',seq:0,serial:5,pieces:[pack(patch())],events:[],holds:{},seams:[],
   tools:tool?[{id:'needle-2',kind:'needle',p:[1,1.4,1],bottom:.001,yaw:0,size:[.068,.002,.002]}]:[]};
 const m=new Sheet(),xyz=quant(m.p);
 const quiltSurface=sheet?{seq:42,positions:xyz,previous:xyz,dynamics:saveDynamics(m.mesh)}:undefined;
 const seen=[];
 for(const wall of [0,3.15*H,6.25*H]){
   const owner={...control(),physicalElapsed:wall};
   const state={...owner,silk:true,textiles,clock:wall,quiltSurface};
   if(active)state.fabricOperation={action:'grasp_fabric',hand:'right',uv:[.5,.5]};
   const frame=pose(1.7+3*wall),sample=()=>frame;
   await runScene(due=>view.updateSteps(state,sample,true,wall,
     sheet?advance=>quilt.updateSteps(state,sample,true,wall,advance,due):null,
     due,driver?{driver,owner}:undefined),event=>{
     if(!event?.acceptedBoundary)return;
     if(sheet){
       assert.equal(event.quilt.materialClock.acceptedSteps,view.shop.seq);
       assert.deepEqual(event.quilt.positions,quant(quilt.sheet.p));
     }
     seen.push({step:view.shop.seq,workshop:view.presentAccepted(),sheet:sheet&&saveDynamics(quilt.sheet.mesh)});
   },()=>0,async()=>{});
 }
 return {seen,workshop:view.shop.snapshot(),sheet:sheet&&saveDynamics(quilt.sheet.mesh),
   attempted:quilt.materialClock.attemptedSteps,accepted:quilt.materialClock.acceptedSteps};
}

test('paired quilt, article, tool, fingers and arm preserve every local material boundary across resident batches',async t=>{
 const w=worker(),receipts=[],driver=new RemoteTextileDriver(w.request,r=>receipts.push(r));
 t.after(()=>{driver.invalidate();w.close();});
 const ref=await run(),actual=await run(driver);
 assert.deepEqual(w.requests,['batch','batch-accepted','batch','batch-accepted']);
 assert.deepEqual(w.calls,['init','batch','batchCommit','batch','batchCommit']);
 for(const i of [0,2]){
   const {baseClock}=w.payloads[i],row=w.payloads[i+1];
   assert.equal(row.acceptedIntervals,3);assert.equal(row.rejectedApplied,false);
   assert.equal(row.seq,i?6:3);assert.equal(row.stateHash,receipts[i/2].stateHash);
   assert.equal(row.materialClock.acceptedSteps,i?7:4);
   assert.equal(row.materialClock.acceptedSteps,baseClock.acceptedSteps+3);
   assert.equal(row.materialClock.attemptedSteps,baseClock.attemptedSteps+3);
 }
 assert.deepEqual(receipts.map(x=>[x.mode,x.seq,x.acceptedSeconds]),[['remote',3,3*H],['remote',6,3*H]]);
 assert.equal(actual.accepted,7);assert.equal(actual.attempted,7);
 assert.deepEqual(actual.seen.map(x=>x.step),[2,3,5,6]);assert.deepEqual(actual,ref);
 const first=w.payloads[0];
 assert.deepEqual(first.asset.meshes.map(x=>x.id),['cloth-1','quilt']);
 assert.deepEqual(first.inputs[0].shapes.map(x=>x.id),['resident','needle-2','finger','finger']);
 assert.ok(first.inputs[1].shapeUpdates.some(x=>x.value.id==='needle-2'&&x.value.a[1]<x.value.oldA[1]));
 assert.ok(first.inputs[1].shapeUpdates.some(x=>x.value.id==='resident'&&x.value.a[0]>x.value.oldA[0]));
});
test('passive workroom does not require a quilt to batch its own complete contact set',async t=>{
 const w=worker(),driver=new RemoteTextileDriver(w.request);
 t.after(()=>{driver.invalidate();w.close();});
 const options={sheet:false};
 const actual=await run(driver,options);assert.deepEqual(actual,await run(undefined,options));
 assert.deepEqual(w.requests,['batch','batch']);
});
test('dependent hand operation or single step never initiates a network exchange, even without adaptive placement',async()=>{
 const calls=[],driver=new RemoteTextileDriver(async q=>{calls.push(q.kind);return {};});
 await runScene(due=>sceneSolver({},due,{driver,owner:control()})([patch()],[],[],[],{dt:H}));
 const actual=await run(driver,{active:true});
 assert.deepEqual(calls,[]);assert.deepEqual(actual,await run(undefined,{active:true}));
});
test('after a prefix, fresh parent, collider, body and owner fences prevent stale application',async t=>{
 const w=worker(),driver=new RemoteTextileDriver(w.request);
 t.after(()=>{driver.invalidate();w.close();});
 for(const change of ['owner','mesh','collider','body']){
   const m=patch(),inputs=plan(),owner=control();
   let rig;
   const batch=await runScene(due=>sceneSolver({textileSurfaces:()=>rig},due,{driver,owner}).batch([m],inputs,[]));
   assert.ok(batch.apply(0)?.checked);
   if(change==='owner')owner.physicalEpoch++;
   if(change==='mesh')m.prev[0].x+=1e-6;
   if(change==='collider')inputs[1].shapes.push(box('moved',[0,0,0],[1,1,1]));
   if(change==='body')rig={meshes:[{...patch(),id:'wardrobe',worldStart:m.p.map(p=>p.clone())}]};
   const kept=structuredClone(pack(m));
   assert.equal(batch.apply(1),null,change);assert.equal(driver.session,null);
   assert.deepEqual(pack(m),kept);
 }
});
test('a second plan opens from the adopted prefix and ignores a late row from the previous owner',async t=>{
 const w=worker(),driver=new RemoteTextileDriver(w.request);
 t.after(()=>{driver.invalidate();w.close();});
 const m=patch(),owner=control();
 const first=await driver.proposeBatch([m],plan(),[],owner);
 assert.ok(first.apply(0)?.checked);
 const second=await driver.proposeBatch([m],plan(),[],owner),session=driver.session;
 assert.deepEqual(w.requests,['batch','close','batch']);
 assert.equal(first.apply(1),null);assert.equal(driver.session,session);
 assert.ok(second.apply(0)?.checked);
});
