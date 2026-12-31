// Private, same-host replay through the existing durable body and native
// variational device. Print aggregate data only. Never synthesize a rig.
import {intervalSummary,persistentSummary,quiltProgress} from './accepted-profile.mjs';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {join,dirname} from 'node:path';
import {buildBedroom} from '../web/bedroom.js';
import {H} from '../web/room_fabric.js';
import * as codec from '../web/host_checkpoint.js';
import {PerspectiveCamera,Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {outfitKey} from '../web/ivory-cloud.js';
import {decodePhysicalValue,encodePhysicalValue,equalPhysicalValue} from '../web/host_checkpoint.js';
import {setVariationalDevice} from '../web/textile_physics.js';
import {variationalDevice} from '../textile_gpu.mjs';

const [file,checkpoint,portrait,spacing]=process.argv.slice(2);
const [origin,...targets]=JSON.parse(readFileSync(file));
assert.equal(origin.outfit,outfitKey);
assert.ok(targets.length&&Number.isFinite(+spacing)&&+spacing>=0);
const whole=process.env.ROOM_REPLAY_WHOLE==='1';
const policy=whole?origin.physicalLOD:+spacing?{mode:'adaptive',spacingM:+spacing}:{mode:'full'};
const print=value=>console.log(JSON.stringify(value));
// Keep the temporary copies used for restoring and verifying the full
// checkpoint out of the measured interval. A stop before the "restored"
// record is a startup failure, never a failed numerical trial.
function cold(phase){
 globalThis.gc?.();
 if(process.env.ROOM_REPLAY_COLD_PROFILE==='1'){
   const {rss,heapUsed,external}=process.memoryUsage();
   print({kind:'memory',phase,rss,heapUsed,external});
 }
}
cold('started');
let {gltf,physics,kit}=await loadRig(portrait);
cold('rig');
let sim;
class Measured extends kit.Mechanics {constructor(...args){super(...args);sim=this;}}
const scene=new Scene(),body=buildBody(scene);
// Durable traversal includes both fixed camera nodes, even in a headless solve.
const eye=new PerspectiveCamera(79,1,.045,40),phone=new PerspectiveCamera(83,9/16,.012,35);
body.eyes.add(eye);body.phone.add(phone);phone.position.set(-.023,.057,-.008);
assert.equal(typeof body.wardrobeCheckpoint,'function','Use the durable body source for both sides');
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured,surfaceFibres:null});
gltf=physics=kit=undefined;
cold('portrait');
let compact=false;
function material(){
 const saved=JSON.parse(readFileSync(checkpoint));
 if(!whole)return decodePhysicalValue(saved);
 assert.equal(saved.sha256,origin.wardrobeCheckpointDigest);
 if(!saved.interactive)return decodePhysicalValue(JSON.parse(saved.blob));
 compact=true;
 const {anchorBlob,patchBlob,patchEncoding,patchBinary,baseBinary}=saved.interactive;
 const bytes=value=>Uint8Array.from(Buffer.from(value,'base64'));
 const decoded=patchEncoding==='binary/1'?codec.decodePhysicalBinary(bytes(patchBinary),baseBinary?bytes(baseBinary):null):
   decodePhysicalValue(JSON.parse(patchBlob));
 decoded.pattern=codec.mergeInteractivePattern(decodePhysicalValue(JSON.parse(anchorBlob)),decoded.pattern,decoded.native);
 return decoded;
}
let encoded=material();
cold('read');
const replayState={...origin,physicalLOD:policy,wardrobeCheckpoint:encoded};
encoded=undefined;
cold('decoded');
await body.updateAsync(replayState,origin.clock);
delete replayState.wardrobeCheckpoint;
cold('updated');
const recovery=body.wardrobeRecovery();
assert.equal(recovery?.material.reconstructionIntervalS,0);
assert.equal(recovery.checkpointDigest,origin.wardrobeCheckpointDigest);
function normalized(x){
 delete x.controller.wall;delete x.controller.garment.previous;
 delete x.controller.garment.settleUntil;delete x.controller.tissue.lastTime;
 return x;
}
// Read the same frozen file again. Compare each field of the plain root
// separately, preserving the codec's signed zeros, maps and typed arrays.
if(!compact){
 encoded=normalized(whole?encodePhysicalValue(material()):JSON.parse(readFileSync(checkpoint)));
 cold('checking');
 let actual=normalized(body.wardrobeCheckpoint());
 assert.equal(Object.keys(actual).length,Object.keys(encoded).length);
 for(const key of Object.keys(encoded)){
  assert.ok(Object.hasOwn(actual,key)&&equalPhysicalValue(encoded[key],encodePhysicalValue(actual[key])),
    'Material recovery mismatch in '+key);
  delete encoded[key];
  cold('readback-'+key);
 }
 actual=encoded=undefined;
}
let room,retained;
if(whole){
 retained=JSON.parse(readFileSync(join(dirname(checkpoint),'quilt')));
 assert.equal(retained.quilt.dynamics.format,'f64le-v1');
 const ctx=new Proxy({},{get:()=>()=>({addColorStop(){}})});
 globalThis.document={createElement:()=>({getContext:()=>ctx})};
 room=buildBedroom(scene,{domElement:{dataset:{}},shadowMap:{}});
 room.usePrivateWardrobe('Portrait');
}
cold('verified');
let revision=body.wardrobeCheckpointRevision();
const device=await variationalDevice();
assert.ok(device);
setVariationalDevice(device);
const rows=[];
device.profile(); // clear startup window
const backend=device.stats.device;
assert.equal(backend,process.env.TEXTILE_GPU_DEVICE);
const counter=backend==='cuda'?'deviceIntervals':'portableIntervals';
const startupMs=process.env.ROOM_REPLAY_START_NS?Date.now()-Number(process.env.ROOM_REPLAY_START_NS)/1e6:performance.now();
print({kind:'restored',startupMs,whole,checkpoint:recovery.checkpointDigest,policy,clock:origin.clock,device:device.stats.device});
for(const [i,s] of targets.entries()){
 const before={...device.stats},start=performance.now();
 let error,quilt,bodyMs,roomMs,nativeBody=false;
 try{
   const state={...s,physicalLOD:policy};
   if(room)Object.assign(state,{quiltSurface:retained.quilt,objects:s.objects??retained.objects});
   await body.updateAsync(state,s.clock);
   const end=performance.now();bodyMs=end-start;
   nativeBody=device.stats[counter]>before[counter];
   if(room){
     const control=room.quiltPhysics;
     const prior=i?control.materialClock:retained.quilt.materialClock;
     // The real solver carries one H on workshop attachment, otherwise
     // its first call only binds the retained quilt. No fabricated ticks.
     await room.updateAsync(state,{wall:i*(H+1e-10)},body.fabricBody,true);
     roomMs=performance.now()-end;
     quilt=quiltProgress(prior,control.materialClock,control.awake());
     if(!i&&!state.textiles&&!quilt.attempted&&quilt.awake)quilt.initializing=true;
     const packet=control.pending();
     if(packet)control.acknowledge(packet.seq);
   }
 }catch(e){error=e.message.slice(0,180);}
 const ms=performance.now()-start,measured=device.profile(),host=measured?.nativeHost;
 const r=sim.wardrobeTextiles.pattern.report,result=r.result,frame=body.wardrobeCheckpointFrame();
 const next=body.wardrobeCheckpointRevision();
 const delta=k=>(device.stats[k]??0)-(before[k]??0);
 const interactive=whole&&policy.mode==='interactive'&&r.quality==='interactive-position';
 const endpoint=interactive?result?.approximation?.endpoint?.accepted===true:
   r.audit?.body===0&&r.audit.self===0&&r.audit.between===0;
 const bodyAccepted=!!(!error&&r.accepted&&next>revision&&r.dt>0&&result?.checked&&result.unresolvedJ===0&&
   !r.rejected&&endpoint&&
   frame?.id===s.actionId&&frame.epoch===s.physicalEpoch&&frame.clock===s.clock&&frame.elapsed===s.physicalElapsed&&
   (nativeBody||interactive)&&!delta('faults')&&!delta('fallbacks'));
 // The installed interactive policy can bypass either numerical worker.
 // Report that real advance without claiming CPU or GPU native credit.
 const bodyBackend=nativeBody?backend:interactive?'interactive-js':'unconfirmed';
 const accepted=bodyAccepted&&(!room||quilt?.accepted===true);
 const timing=whole&&!error?body.physicalTiming?.():undefined;
 const parts=(result?.components??(result?[result]:[])).map(({ids,netWorkResidualJ,unresolvedJ,workBoundJ,substeps,retries})=>
   ({ids,netWorkResidualJ,unresolvedJ,workBoundJ,substeps,retries}));
 const row={kind:'interval',index:i,accepted,ms,bodyMs,roomMs,timing,quilt,bodyBackend,nativeBody,kernels:measured?.kernels,seconds:accepted?r.dt:0,error,policy,parts,lod:body.inspectPhysicalLOD(),
   attempted:delta('attempts'),sweeps:delta('nativeOuterSweeps'),rejected:delta('nativeOuterRejected'),
   faults:delta('faults'),fallbacks:delta('fallbacks'),lastRejection:delta('nativeOuterRejected')?device.stats.lastOuterRejection:undefined,
   raw:[r.audit?.body,r.audit?.self,r.audit?.between],material:accepted?r.readings:undefined,host};
 rows.push(row);print(row);
 if(!accepted&&!(quilt?.initializing&&bodyAccepted))break;
 revision=next;
}
setVariationalDevice(null);
room?.dispose();
print({kind:'summary',policy,backend,startupMs,...intervalSummary(rows),...(whole?persistentSummary(rows):{})});
