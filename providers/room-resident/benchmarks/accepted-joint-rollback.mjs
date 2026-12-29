// Read-only enrolled custody qualification. No live endpoint, no network, no
// user media output. Run once after actual host memory admission.
import assert from 'node:assert/strict';
import {readFileSync,writeSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {gunzipSync} from 'node:zlib';
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {decodePhysicalValue,encodePhysicalValue,checkpointMesh} from '../web/host_checkpoint.js';
import {localPhysicalInput} from '../web/textile_local_trial.js';
import {hashPhysical} from './accepted-physical-hash.mjs';
const read=path=>{const b=readFileSync(path);return JSON.parse(b[0]===31&&b[1]===139?gunzipSync(b):b)};
const sha=b=>createHash('sha256').update(b).digest('hex');
const hash=hashPhysical;
const emit=(stage,detail={})=>writeSync(1,JSON.stringify({stage,...detail,rssBytes:process.memoryUsage.rss()})+'\n');
const state=read(process.env.STATE_PATH),row=read(process.env.WARDROBE_PATH);
const saved=row.checkpoint??row,pack=readFileSync(process.env.PORTRAIT_PACK);
assert.equal(sha(pack),state.portraitDigest);assert.equal(sha(saved.blob),saved.sha256);
assert.ok(state.outfitPatternVersion&&state.silk&&!state.actionId,'Choose durable passive fixture, not an active user operation');
emit('input-verified');
let decoded=decodePhysicalValue(JSON.parse(saved.blob));
state.clock=saved.frameClock;state.physicalRecoveryPose=saved.pose;state.wardrobeCheckpointDigest=saved.sha256;
state.shutter=state.viewCapture=null;
const recovered={...state,wardrobeCheckpoint:decoded,physicalRecoveryReconstructed:true,physicalRecoveryRestored:true,physicalRecoveryPending:true};
const {gltf,physics,kit}=await loadRig(pack);
const body=buildBody(new Scene());
await body.loadPortrait(gltf,physics,{...kit,surfaceFibres:null});
emit('enrolled');
await body.updateAsync(recovered,decoded.controller.previousTime);
const proof=body.wardrobeRecovery();
assert.ok(proof?.material?.checked&&proof.material.unresolvedJ===0);
const parent={...state};body.rememberAcceptedWardrobe(saved.blob,parent);
let before=body.wardrobeCheckpoint();const poseHash=hash(before.pose),nativeHash=hash(before.native),patternHash=hash(before.pattern);
assert.equal(poseHash,hash(decoded.pose));assert.equal(nativeHash,hash(decoded.native));assert.equal(patternHash,hash(decoded.pattern));
before=null;decoded=null;delete recovered.wardrobeCheckpoint;globalThis.gc?.();
emit('accepted-parent',{poseHash,nativeHash,patternHash,phase:body.physiologyClock()});
let inputs=[],rejected=false;
const deliberate=new Error('fixture deliberate rejection before physical commit');
body.setLocalPhysicalDriver({invalidate(){},async propose(meshes,shapes,seams,handles,options,s){
  const input=localPhysicalInput(meshes,shapes,handles,options,{clock:s.clock,elapsed:s.physicalElapsed??null});
  // Capture actual native numerical inputs, including previous material
  // velocities and fine-contact surface, without printing any geometry.
  inputs.push(hash({input,mesh:meshes.map(checkpointMesh)}));
  throw deliberate;
}});
async function trial(sample){
 const target=body.provisionalBodyTarget(sample);rejected=false;
 try{await body.updateAsync(target.state,target.time);}
 catch(e){if(e!==deliberate)throw e;rejected=true;}
 assert.ok(rejected,'Expected actual candidate rejection');
 assert.ok(await body.rollbackAcceptedWardrobe(),'Exact body rollback failed');
 const verify=body.wardrobeCheckpoint();
 assert.equal(hash(verify.pose),poseHash);assert.equal(hash(verify.native),nativeHash);assert.equal(hash(verify.pattern),patternHash);
 emit('rejected-restored',{phase:body.physiologyClock(),inputHash:inputs.at(-1)});
}
await trial({...parent,clock:parent.clock+11});
await trial({...parent,clock:parent.clock+111});
assert.equal(inputs[0],inputs[1],'Passive retry input drift');
await trial({...parent,clock:parent.clock+211,roomRevision:'qualification-new-owner',x:parent.x+.025});
assert.notEqual(inputs[1],inputs[2],'Actual new physical input was suppressed');
emit('passed',{passiveInputsIdentical:true,newOwnerInputChanged:true,bodyRollbackExact:true});
