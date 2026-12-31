import {readFileSync} from 'node:fs';
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {LocalPhysicalDriver} from '../web/textile_local_trial.js';
import assert from 'node:assert/strict';
import {gzipSync} from 'node:zlib';import {createHash} from 'node:crypto';
import {encodePhysicalValue,decodePhysicalValue,equalPhysicalValue} from '../web/host_checkpoint.js';
const states=JSON.parse(readFileSync(process.env.STATE_PATH)),pack=readFileSync(process.env.PORTRAIT_PACK);
let sim;const {gltf,physics,kit}=await loadRig(pack);
class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
const body=buildBody(new Scene());await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
const events=[];
const driver=new LocalPhysicalDriver(q=>fetch(process.env.LOCAL_PHYSICAL_FIXTURE,{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer neutral-local-fixture'},body:JSON.stringify(q)}).then(r=>r.json()),e=>{events.push(e);console.log(JSON.stringify({type:'native',mode:e.mode,reason:e.reason,seq:e.seq}));});
sim.wardrobeTextiles.observeAdaptive=x=>console.log(JSON.stringify({type:'adaptive',...x}));
body.setLocalPhysicalDriver(driver);
try{
 for(let i=0;i<states.length;i++){
  const s=states[i],start=performance.now();await body.updateAsync(s,s.clock);
  const p=sim.wardrobeTextiles.pattern;assert.ok(p.report?.accepted&&p.report.result.checked&&p.report.result.unresolvedJ===0);
  const recovery=body.wardrobeRecovery();assert.ok(recovery?.material.checked&&recovery.material.unresolvedJ===0);
  const max=Math.max(...recovery.pose.map((v,j)=>Math.abs(v-s.physicalRecoveryPose[j])));
  assert.ok(max<1e-8,'Exact durable body pose mismatch: '+max);
  console.log(JSON.stringify({type:'accepted',i,elapsed:s.physicalElapsed,ms:performance.now()-start,resolution:p.articles.map(a=>[a.m.faces.length,a.dense.faces.length]),native:events.at(-1)?.mode,maxPoseComponentError:max,material:recovery.material,audit:p.report.audit??null}));
  const beginCapture=performance.now(),original=body.wardrobeCheckpoint();assert.ok(original,'No durable wardrobe capture');
  const encoded=encodePhysicalValue(original),blob=JSON.stringify(encoded),digest=createHash('sha256').update(blob).digest('hex');
  const capturedMs=performance.now()-beginCapture;
  const base=process.env.LOCAL_PHYSICAL_FIXTURE.replace('/api/textile-local-physical',''),url=base+'/api/wardrobe-checkpoint';
  const identity={revision:s.roomRevision,actionId:s.actionId||'',portraitDigest:process.env.FIXTURE_PORTRAIT,outfit:s.outfit,
    patternVersion:s.outfitPatternVersion,fit:s.wardrobeFitScales??null,root:[s.x,s.z,s.yaw,s.posture],quiltSeq:s.quiltSurface?.seq??null,shopSeq:s.textiles?.seq??null};
  const startGzip=performance.now(),packed=gzipSync(blob,{level:1}),gzipMs=performance.now()-startGzip;
  const wardrobeState={identity,frame:body.wardrobeCheckpointFrame(),blob:null,packed:packed.toString('base64'),sha256:digest};
  const packet={revision:s.roomRevision,physicalEpoch:s.physicalEpoch,actionId:s.actionId,wardrobeState,wardrobeRecovery:recovery};
  const compressed=Buffer.from(JSON.stringify(packet));
  const startCommit=performance.now(),resp=await fetch(url,{method:'PUT',headers:{'Authorization':'Bearer neutral-local-fixture','Content-Type':'application/json'},body:compressed});
  assert.equal(resp.status,200);const committed=await resp.json();assert.equal(committed.accepted,true);assert.equal(committed.sha256,digest);
  const commitMs=performance.now()-startCommit;
  assert.equal((await fetch(url,{headers:{Authorization:'Bearer neutral-owner'}})).status,403);
  const startRead=performance.now(),read=await fetch(url,{headers:{Authorization:'Bearer neutral-local-fixture'}}).then(x=>x.json());
  assert.ok(read.available);assert.equal(read.checkpoint.sha256,digest);assert.equal(read.checkpoint.blob,blob);
  const readMs=performance.now()-startRead;
  const ref={...packet,wardrobeRecovery:undefined,wardrobeState:{...wardrobeState,blob:null,packed:undefined}};
  const startReference=performance.now(),reused=await fetch(url,{method:'PUT',headers:{'Authorization':'Bearer neutral-local-fixture','Content-Type':'application/json'},body:JSON.stringify(ref)}).then(x=>x.json());
  assert.equal(reused.accepted,true);assert.equal(reused.sha256,digest);
  console.log(JSON.stringify({type:'checkpoint',bytes:Buffer.byteLength(blob),compressedBytes:packed.length,wireBytes:compressed.length,capturedMs,gzipMs,commitMs,readMs,referenceMs:performance.now()-startReference,entries:original.pattern.entries.map(a=>({slot:a.slot,adaptive:!!a.adaptive.binding}))}));
  let restoredSim;class Fresh extends kit.Mechanics{constructor(...args){super(...args);restoredSim=this;}}
  const fresh=buildBody(new Scene()),next=await loadRig(pack);
  class FreshRig extends next.kit.Mechanics{constructor(...args){super(...args);restoredSim=this;}}
  await fresh.loadPortrait(next.gltf,next.physics,{...next.kit,Mechanics:FreshRig});
  const saved=decodePhysicalValue(JSON.parse(read.checkpoint.blob)),t=performance.now();
  await fresh.updateAsync({...s,wardrobeCheckpoint:saved},s.clock);
  const readback=encodePhysicalValue(fresh.wardrobeCheckpoint());
  function first(a,b,path='root'){
    if(Object.is(a,b))return null;
    if(!a||!b||typeof a!=='object'||typeof b!=='object')return path;
    for(const k of new Set([...Object.keys(a),...Object.keys(b)])){
      if(!Object.hasOwn(a,k)||!Object.hasOwn(b,k))return path+'.'+k;
      const x=first(a[k],b[k],path+'.'+k);if(x)return x;
    }return null;
  }
  const physical=x=>{const y=structuredClone(x);if(y.controller){delete y.controller.wall;delete y.controller.garment.previous;delete y.controller.garment.settleUntil;delete y.controller.tissue.lastTime;}return y;};
  const readDiff=first(physical(encoded),physical(readback));assert.equal(readDiff,null,'Exact wardrobe checkpoint readback differs '+readDiff);
  console.log(JSON.stringify({type:'restored',ms:performance.now()-t,exact:true,noAdditionalNativeProposals:events.filter(e=>e.mode==='local-device').length===1}));
  // Same actual subsequent sampled trajectory, with independently rebound
  // native contexts from the accepted material checkpoint.
  const nextState={...JSON.parse(readFileSync(process.env.NEXT_STATE_PATH)),physicalRecoveryReconstructed:false};
  const advance=async(rig)=>{const t=performance.now();try{await rig.updateAsync(nextState,nextState.clock);return {status:'accepted',ms:performance.now()-t,state:encodePhysicalValue(rig.wardrobeCheckpoint()?.pattern?.entries)}}catch(e){return {status:'rejected',reason:e.message,ms:performance.now()-t}}};
  driver.invalidate();body.setLocalPhysicalDriver(null);
  const inputs=[[],[]];const fork=i=>new LocalPhysicalDriver(async q=>{
    if(q.kind==='local-physical-propose'){const {bodyFrame,...input}=q.input;const packet={asset:q.asset,input};inputs[i].push(packet);if(i===1){const prev=inputs[0][inputs[i].length-1];console.log(JSON.stringify({type:"input-parity",trial:inputs[i].length,path:prev?first(prev,packet):"missing"}));}}
    return fetch(process.env.LOCAL_PHYSICAL_FIXTURE,{method:"POST",headers:{"Content-Type":"application/json","Authorization":"Bearer neutral-local-fixture"},body:JSON.stringify(q)}).then(r=>r.json());
  },e=>console.log(JSON.stringify({type:"fork-native",branch:i,mode:e.mode,reason:e.reason,seq:e.seq})));
  const firstDriver=fork(0);body.setLocalPhysicalDriver(firstDriver);const a=await advance(body);firstDriver.invalidate();body.setLocalPhysicalDriver(null);
  const secondDriver=fork(1);
  fresh.setLocalPhysicalDriver(secondDriver);
  const b=await advance(fresh);secondDriver.invalidate();fresh.setLocalPhysicalDriver(null);
  assert.equal(a.status,b.status);if(a.status==='accepted'){const diff=first(a.state,b.state);if(diff){const aa=decodePhysicalValue(a.state),bb=decodePhysicalValue(b.state);const numeric=aa.map((x,i)=>{const y=bb[i];const p=x.physical.values, q=y.physical.values;const max=(a,b)=>a?.length===b?.length?Math.max(0,...a.map((x,i)=>typeof x==='number'?Math.abs(x-b[i]):x.distanceTo(b[i]))):null;return {slot:x.slot,positionMax:max(p.p,q.p),previousMax:max(p.prev,q.prev),historyMax:max(p.relaxedStrain,q.relaxedStrain)};});console.log(JSON.stringify({type:'divergence',path:diff,numeric}));}assert.equal(diff,null,'Next original/restored physical material diverged '+diff);}else assert.equal(a.reason,b.reason);
  console.log(JSON.stringify({type:'continuation',original:{status:a.status,ms:a.ms,reason:a.reason},restored:{status:b.status,ms:b.ms,reason:b.reason},same:true}));

 }
 assert.ok(events.filter(e=>e.mode==='local-device').length>=states.length);
}finally{driver.invalidate();body.setLocalPhysicalDriver(null);}
