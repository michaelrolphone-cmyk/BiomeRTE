import test from 'node:test';
import assert from 'node:assert/strict';
import {writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {captureCameraFromSource} from '../web/view_capture.js';
import {Scene,PerspectiveCamera} from 'three';
import {buildBedroom} from '../web/bedroom.js';
import {buildBody} from '../web/body.js';
import {Sheet,saveDynamics,H,quant} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {capturePhysical,completedCaptureBoundary} from '../web/host_checkpoint.js';
import {freezeScene} from '../web/capture_scene.js';

test('native accepted-material yield has one scoped capture aperture, not a migration permission',async t=>{
 const context=new Proxy({},{get:()=>()=>({addColorStop(){}})});
 const old=globalThis.document;globalThis.document={createElement:()=>({getContext:()=>context})};
 t.after(()=>{globalThis.document=old});
 const scene=new Scene(),room=buildBedroom(scene,{domElement:{dataset:{lite:'1'}},shadowMap:{}});
 t.after(()=>room.dispose());
 const body=buildBody(scene),q=new Sheet();
 for(const row of [q.p,q.prev])for(const v of row){v.x+=1.5;v.y+=1.0;v.z+=1.5;}
 q.mesh.refinement=0;q.mesh.refinementPhase=0;
 const xyz=quant(q.p);
 const state={roomRevision:'neutral',portraitDigest:'f'.repeat(64),physicalEpoch:3,clock:17,x:2,z:1,yaw:.3,posture:'standing',outfit:'Pink',silk:true,
    quiltSurface:{seq:0,revision:'neutral',operationId:'',positions:xyz,previous:xyz,dynamics:saveDynamics(q.mesh),materialClock:{attemptedSteps:0,acceptedSteps:0,acceptedAt:null}},
    textiles:{epoch:9,seq:4,serial:1,tools:[],seams:[],holds:{},events:[],pieces:[{id:'cloth-1',width:.12,length:.10,center:[.06,2,2],material:{...PRESETS.jersey,color:'#eee'}}]}};
 body.update(state,state.clock);
 await room.updateAsync(state,{wall:0},body.fabricBody,true,()=>{});
 let n=0,lastToken,record;const docs=[];
 const camera=new PerspectiveCamera(45,1,.05,10);camera.updateMatrixWorld();
 state.clock+=3*H;body.update(state,state.clock);
 await room.updateAsync(state,{wall:3*H},body.fabricBody,true,async event=>{
   const token=event?.acceptedCaptureBoundary;if(!token)return;
   n++;lastToken=token;
   assert.equal(room.writing,true);
   assert.equal(room.acceptedCaptureBoundary,token);
   assert.equal(completedCaptureBoundary(room,body,{}),false);
   assert.equal(completedCaptureBoundary(room,body,token),true);
   await assert.rejects(capturePhysical({room,body,state,acceptedCaptureBoundary:token}),/in-flight/);
   const checkpoint=token.checkpoint;
   const shutter={...state,quiltSurface:checkpoint.quilt??state.quiltSurface,textiles:checkpoint.workshop?.state??state.textiles};
   const before=saveDynamics(room.quiltPhysics.sheet.mesh),seq=room.quiltPhysics.sequence;
   const r=await freezeScene({room,body,state:shutter,camera,requestId:n.toString(16).padStart(32,'0'),lens:'room',focus:1,acceptedCaptureBoundary:token});
   assert.equal(r.physical.payload.quilt.seq,seq);
   assert.equal(r.state.quiltSurface.seq,seq);
   assert.deepEqual(saveDynamics(room.quiltPhysics.sheet.mesh),before);
   assert.equal(room.quiltPhysics.sequence,seq);
   const base={fov:45,near:.05,far:10,minDistance:.3,maxDistance:12,minPolar:.1,maxPolar:3.04,target:[0,1.08,-.25],position:[0,2,3]};
   r.cameraBases={room:base,follow:base,eyes:{matrix:camera.matrixWorld.toArray(),fov:45,near:.05,far:10},phone:{matrix:camera.matrixWorld.toArray(),fov:45,near:.05,far:10},eyePosition:[0,1.5,0]};
   const view={yaw:n*.2,pitch:.05,zoom:1,aspect:2/3};
   r.testView={...view,...captureCameraFromSource(r,'room',view,32,48)};
   const nextView={...view,yaw:view.yaw+.17};r.testView2={...nextView,...captureCameraFromSource(r,'room',nextView,32,48)};
   docs.push(r);record=r;
 });
 assert.ok(n>0,'No actual accepted suspended boundary');
 assert.equal(room.acceptedCaptureBoundary,null);
 assert.equal(room.writing,false);
 assert.ok(record);assert.ok(docs.length>=2);
 assert.equal(docs[0].state.clock,docs[1].state.clock);
 assert.notEqual(docs[0].state.quiltSurface.seq,docs[1].state.quiltSurface.seq);
 if(process.env.ROOM_CAPTURE_AB_TEST_DIR)for(let i=0;i<2;i++)writeFileSync(join(process.env.ROOM_CAPTURE_AB_TEST_DIR,'source-'+i+'.json'),JSON.stringify(docs[i]));
 assert.ok(room.quiltPhysics.sequence>=record.state.quiltSurface.seq);
 assert.ok(lastToken);
 console.log(JSON.stringify({acceptedBoundarySamples:n,lastClock:record.state.clock,quilt:record.state.quiltSurface.seq,finalQuilt:room.quiltPhysics.sequence}));
});


test('failed passive suffix exposes exact previously accepted prefix before invalidation',async t=>{
 const context=new Proxy({},{get:()=>()=>({addColorStop(){}})});
 const old=globalThis.document;globalThis.document={createElement:()=>({getContext:()=>context})};
 t.after(()=>{globalThis.document=old});
 const scene=new Scene(),room=buildBedroom(scene,{domElement:{dataset:{lite:'1'}},shadowMap:{}});
 t.after(()=>room.dispose());
 const body=buildBody(scene),q=new Sheet();
 for(const row of [q.p,q.prev])for(const v of row){v.x+=1.5;v.y+=1;v.z+=1.5;}
 q.mesh.refinement=0;q.mesh.refinementPhase=0;const xyz=quant(q.p);
 const state={roomRevision:'neutral',portraitDigest:'f'.repeat(64),physicalEpoch:3,clock:17,x:2,z:1,yaw:.3,posture:'standing',outfit:'Pink',silk:true,
    quiltSurface:{seq:0,revision:'neutral',operationId:'',positions:xyz,previous:xyz,dynamics:saveDynamics(q.mesh),materialClock:{attemptedSteps:0,acceptedSteps:0,acceptedAt:null}}};
 body.update(state,state.clock);await room.updateAsync(state,{wall:0},body.fabricBody,true,()=>{});
 let prefix=null,flushed=false;
 state.clock+=4*H;body.update(state,state.clock);
 const deliberate=Error('neutral suffix interruption');
 await assert.rejects(room.updateAsync(state,{wall:4*H},body.fabricBody,true,event=>{
  if(event?.acceptedBoundary){
    if(prefix)throw deliberate;
    prefix=structuredClone(event.checkpoint.quilt);
  }
 },null,error=>{
  assert.equal(error,deliberate);assert.ok(prefix);assert.equal(room.writing,true);
  assert.ok(prefix.materialClock.acceptedSteps>0);assert.ok(prefix.dynamics);flushed=true;
 }),/neutral suffix interruption/);
 assert.ok(flushed);assert.equal(room.writing,false);assert.equal(room.acceptedCaptureBoundary,null);
});
