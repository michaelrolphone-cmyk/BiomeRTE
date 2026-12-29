// Private, same-host replay through the existing durable body and native
// variational device. Print aggregate data only. Never synthesize a rig.
import {intervalSummary} from './accepted-profile.mjs';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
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
const policy=+spacing?{mode:'adaptive',spacingM:+spacing}:{mode:'full'};
const print=value=>console.log(JSON.stringify(value));
const {gltf,physics,kit}=await loadRig(portrait);
let sim;
class Measured extends kit.Mechanics {constructor(...args){super(...args);sim=this;}}
const body=buildBody(new Scene());
// Durable traversal includes both fixed camera nodes, even in a headless solve.
const eye=new PerspectiveCamera(79,1,.045,40),phone=new PerspectiveCamera(83,9/16,.012,35);
body.eyes.add(eye);body.phone.add(phone);phone.position.set(-.023,.057,-.008);
assert.equal(typeof body.wardrobeCheckpoint,'function','Use the durable body source for both sides');
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured,surfaceFibres:null});
const encoded=JSON.parse(readFileSync(checkpoint));
await body.updateAsync({...origin,physicalLOD:policy,wardrobeCheckpoint:decodePhysicalValue(encoded)},origin.clock);
const recovery=body.wardrobeRecovery();
assert.equal(recovery?.material.reconstructionIntervalS,0);
assert.equal(recovery.checkpointDigest,origin.wardrobeCheckpointDigest);
function normalized(x){
 delete x.controller.wall;delete x.controller.garment.previous;
 delete x.controller.garment.settleUntil;delete x.controller.tissue.lastTime;
 return x;
}
assert.ok(equalPhysicalValue(normalized(encoded),normalized(encodePhysicalValue(body.wardrobeCheckpoint()))),'Material recovery mismatch');
let revision=body.wardrobeCheckpointRevision();
const device=await variationalDevice();
assert.ok(device);
setVariationalDevice(device);
const rows=[];
device.profile(); // clear startup window
print({kind:'restored',checkpoint:recovery.checkpointDigest,policy,clock:origin.clock,device:device.stats.device});
for(const [i,s] of targets.entries()){
 const before={...device.stats},start=performance.now();
 let error;
 try{await body.updateAsync({...s,physicalLOD:policy},s.clock);}catch(e){error=e.message.slice(0,180);}
 const ms=performance.now()-start,host=device.profile()?.nativeHost;
 const r=sim.wardrobeTextiles.pattern.report,result=r.result,frame=body.wardrobeCheckpointFrame();
 const next=body.wardrobeCheckpointRevision();
 const delta=k=>(device.stats[k]??0)-(before[k]??0);
 const accepted=!!(!error&&r.accepted&&next>revision&&r.dt>0&&result?.checked&&result.unresolvedJ===0&&
   !r.rejected&&r.audit?.body===0&&r.audit.self===0&&r.audit.between===0&&
   frame?.id===s.actionId&&frame.epoch===s.physicalEpoch&&frame.clock===s.clock&&frame.elapsed===s.physicalElapsed&&
   delta('portableIntervals')>0&&!delta('faults')&&!delta('fallbacks'));
 const parts=(result?.components??(result?[result]:[])).map(({ids,netWorkResidualJ,unresolvedJ,workBoundJ,substeps,retries})=>
   ({ids,netWorkResidualJ,unresolvedJ,workBoundJ,substeps,retries}));
 const row={kind:'interval',index:i,accepted,ms,seconds:accepted?r.dt:0,error,policy,parts,lod:body.inspectPhysicalLOD(),
   attempted:delta('attempts'),sweeps:delta('nativeOuterSweeps'),rejected:delta('nativeOuterRejected'),
   faults:delta('faults'),fallbacks:delta('fallbacks'),lastRejection:delta('nativeOuterRejected')?device.stats.lastOuterRejection:undefined,
   raw:[r.audit?.body,r.audit?.self,r.audit?.between],material:accepted?r.readings:undefined,host};
 rows.push(row);print(row);
 if(!accepted)break;
 revision=next;
}
setVariationalDevice(null);
print({kind:'summary',policy,...intervalSummary(rows)});
