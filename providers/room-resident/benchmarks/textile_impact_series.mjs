// Consecutive real impact intervals. No reload or reset between samples.
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {Group,Mesh,CircleGeometry} from 'three';
import {unpack} from '../web/textile_mesh.js';
import {box,authoredCollider,H} from '../web/room_fabric.js';
import {constraints,stepCloth} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';
const pivot=new Group(),g=new CircleGeometry(1,96).scale(1.84,1.425,1),part=new Mesh(g);
part.rotation.x=-Math.PI/2;part.position.set(.21,.009,.68);pivot.add(part);
const disk=authoredCollider('support',pivot,pivot),plane=box('plane',[.21,.009,.68],[3.68,6.38378239159465e-16,2.85]);
const bytes=readFileSync(new URL('../tests/fixtures/cut-impact.json',import.meta.url));
const digest=data=>createHash('sha256').update(data).digest('hex');
for(const obstacle of [plane,disk]) {
 const m=unpack(JSON.parse(bytes)),s=constraints(m),initial=shellEnergy(s,m.stepSeconds),run={fixture:digest(bytes),obstacle:obstacle.id,initial,intervals:[]};
 const t0=performance.now();
 for(let n=0;n<16;n++){
   const t1=performance.now();let result;
   try {
     const r=stepCloth([m],[obstacle],[],[]);
     result={accepted:true,substeps:r.substeps,retries:r.retries,unresolvedJ:r.unresolvedJ,workBoundJ:r.workBoundJ,restartedFrom:r.restartedFrom,driftRetry:r.driftRetry,refinement:m.refinement,seconds:m.stepSeconds,phase:m.refinementPhase};
   }catch(e){result={accepted:false,error:e.message,detail:e.detail}}
   result.elapsedMS=performance.now()-t1;
   const final=shellEnergy(s,m.stepSeconds),digestState=digest(JSON.stringify([m.p,m.prev,m.relaxedStrain,m.stepSeconds,m.contactEstimate,m.tension]));
   result.peakOverlapM=Math.max(0,...m.p.map(p=>-obstacle.distance(p)));
   result.supportN=m.contactEstimate?.forceN;
   Object.assign(result,{final,digestState});
   run.intervals.push(result);
   if(!result.accepted)break;
 }
 run.wallMS=performance.now()-t0;
 run.rate=run.intervals.filter(r=>r.accepted).length*H*1000/run.wallMS;
 console.log(JSON.stringify(run));
}
