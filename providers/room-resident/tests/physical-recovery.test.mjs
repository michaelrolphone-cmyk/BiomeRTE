import {test} from 'node:test';
import assert from 'node:assert/strict';
import {PhysicalRecovery} from '../web/physical_recovery.js';
import {Scene} from 'three';
import {buildBedroom} from '../web/bedroom.js';
import {H,Sheet,saveDynamics,quant,poseStamp,sweepBreak} from '../web/room_fabric.js';
const current={roomRevision:'r',physicalEpoch:'e',actionId:'a',outfit:'actual',wardrobeFitScales:{},outfitPatternVersion:'version',physicalElapsed:.06,clock:20,observer:{id:'owner'},viewCapture:{id:'capture'},shutter:true};
test('cold origin and accepted shared intervals preserve current ownership and pending capture',async()=>{
 const c=new PhysicalRecovery(),seen=[];
 const request=async q=>{seen.push(q);return {mode:'sample',state:{...current,physicalElapsed:q.physicalElapsed,clock:100+q.physicalElapsed,progress:q.physicalElapsed/.06}}};
 const a=await c.sample(current,true,request);assert.equal(a.physicalElapsed,0);assert.equal(a.viewCapture,null);assert.equal(a.shutter,null);assert.equal(a.physicalRecoveryPending,true);
 const retry=await c.sample(current,false,request);assert.equal(retry.physicalElapsed,0);c.accepted(a);
 const b=await c.sample(current,false,request);assert.equal(b.physicalElapsed,H);assert.equal(b.clock,100+H);assert.equal(b.observer.id,'owner');c.accepted(b);
 const d=await c.sample(current,false,request);assert.equal(d.physicalElapsed,2*H);c.accepted(d);
 const e=await c.sample(current,false,request);assert.equal(e.physicalElapsed,.06);assert.equal(e.viewCapture.id,'capture');assert.equal(e.physicalRecoveryPending,false);c.accepted(e);
 assert.equal(a.physicalRecoveryStep,0);assert.equal(b.physicalRecoveryStep,H);
 assert.equal(e.physicalRecoveryStep,.06-2*H);
 assert.equal(await c.sample(current,false,request),current);
 assert.deepEqual(seen.map(x=>x.physicalElapsed),[0,0,H,2*H,.06]);
});
test('replaying an interrupted recording leaves frame zero for the current pose',async()=>{
 const c=new PhysicalRecovery(),recording={id:'v',framesRecorded:0};
 const incoming={...current,physicalElapsed:H,recording,videoFrame:0};
 const sample=async q=>({mode:'sample',state:{...incoming,physicalElapsed:q.physicalElapsed}});
 const old=await c.sample(incoming,true,sample);
 assert.equal(old.recording,null);assert.equal(old.videoFrame,null);assert.equal(old.viewCapture,null);
 c.accepted(old);
 const recovered=await c.sample(incoming,false,sample);
 assert.equal(recovered.videoFrame,0);assert.equal(recovered.recording,recording);
 assert.equal(recovered.shutter,true);assert.equal(recovered.viewCapture,incoming.viewCapture);
});
test('new owner never consumes old sampled or accepted interval',async()=>{
 const c=new PhysicalRecovery(),old=await c.sample(current,true,async q=>({mode:'sample',state:{...current,physicalElapsed:q.physicalElapsed}}));c.accepted(old);
 const next={...current,actionId:'b'};
 await assert.rejects(c.sample(next,true,async()=>({mode:'sample',state:old})),e=>e.name==='AbortError');
});

test('cold durable frame reconstructs only there and resumes next real interval',async()=>{
 const c=new PhysicalRecovery(),seen=[],pose=[0,0,0,1];
 const request=async q=>{seen.push(q);return q.initial?{mode:'resume',state:{...current,physicalElapsed:.03,clock:100.03,physicalRecoveryPose:pose}}:{mode:'sample',state:{...current,physicalElapsed:q.physicalElapsed,clock:100+q.physicalElapsed}}};
 const a=await c.sample(current,true,request);
 assert.equal(a.physicalElapsed,.03);assert.equal(a.clock,100.03);assert.deepEqual(a.physicalRecoveryPose,pose);
 assert.equal(a.physicalRecoveryReconstructed,true);assert.equal(a.viewCapture,null);assert.equal(a.shutter,null);
 c.accepted(a);const next=await c.sample(current,false,request);
 assert.equal(next.physicalElapsed,.03+H);assert.equal(next.physicalRecoveryReconstructed,false);assert.equal(next.physicalRecoveryPose,undefined);
 assert.deepEqual(seen.map(q=>q.physicalElapsed),[0,.03+H]);
});

test('slow replay advances both room journals once per accepted sample and preserves the sweep',async t=>{
 const old=globalThis.document,ctx=new Proxy({},{get:()=>()=>({addColorStop(){}})});
 globalThis.document={createElement:()=>({getContext:()=>ctx})};
 t.after(()=>{globalThis.document=old});
 const room=buildBedroom(new Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}});
 t.after(()=>room.dispose());
 // Use the native material-checkpoint fixture's suspended, unobstructed quilt.
 const sheet=new Sheet();
 for(const row of [sheet.p,sheet.prev])for(const v of row){v.x+=1.5;v.y+=1;v.z+=1.5;}
 const state={...current,silk:true,objects:{},physicalElapsed:.125+3*H,
   quiltSurface:{seq:22,positions:quant(sheet.p),previous:quant(sheet.prev),dynamics:saveDynamics(sheet.mesh)},
   textiles:{epoch:1,seq:2,serial:1,tools:[],pieces:[],holds:{},seams:[],events:[]}};
 const c=new PhysicalRecovery();
 const request=async q=>q.initial?{mode:'resume',state:{...state,physicalElapsed:.125,clock:9.125,physicalRecoveryPose:[0,0,0,1]}}:
   {mode:'sample',state:{...state,physicalElapsed:q.physicalElapsed,clock:9+q.physicalElapsed}};
 const restored=await c.sample(state,true,request);
 room.update(restored,restored.clock,null,false);c.accepted(restored);
 let prior,intermediate=0;
 for(const [wall,count,retry] of [[5,1],[1005,2],[1006,2,true],[1006.001,3]]){
   const sample=await c.sample(state,false,request);
   const stamp=poseStamp(sample,wall,true);
   if(prior)assert.equal(sweepBreak(prior,stamp),undefined);
   prior=stamp;
   await room.updateAsync(sample,{wall},null,true,event=>{if(event?.acceptedBoundary)intermediate++});
   assert.equal(room.quiltPhysics.materialClock.attemptedSteps,count);
   assert.equal(room.quiltPhysics.materialClock.acceptedSteps,count);
   assert.equal(room.textiles.shop.seq,2+count);
   const shop=room.textiles.pending(sample,10),quilt=room.quiltPhysics.pending();
   if(retry){assert.ok(!shop&&!quilt);}
   else{
     assert.equal(shop.state.seq,2+count);
     assert.equal(quilt.seq,22+count);
     room.textiles.ack(shop.state.epoch,shop.state.seq);room.quiltPhysics.acknowledge(quilt.seq);
   }
   if(wall!==1005)c.accepted(sample);
 }
 assert.equal(intermediate,0);
 assert.equal(await c.sample(state,false,request),state);
 assert.equal(sweepBreak(prior,poseStamp(state,2000,true)),'clock-gap');
});
