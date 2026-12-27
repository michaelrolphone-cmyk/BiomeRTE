// A continuous sheet folded back along two mesh edges. The intrinsic
// metric is still the original flat panel. No rest curvature is imposed.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {V,panel} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {H} from '../web/room_fabric.js';
import {stepCloth,constraints} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';
import {staticSelfIntersections} from '../web/textile_static_contact.js';

const frames=Number(process.argv[2]??12),pitch=1/64,material=PRESETS.kes_twill;
assert.ok(Number.isSafeInteger(frames)&&frames>0);
const m=panel({id:'fold',material,width:33*pitch,length:16*pitch,pitch,center:[0,0,0]});
const hash=createHash('sha256'),record=o=>hash.update(JSON.stringify(o,(_,v)=>v instanceof Set?[...v]:v));
for(const [i,[u,v]] of m.uv.entries()){
 const top=u>=17*pitch;
 m.p[i].set((top?33*pitch-u:u)-8*pitch,material.thickness/2+(top?pitch:0),v-8*pitch);
 m.prev[i].copy(m.p[i]);
}
// Independent topology for the static audit. Never force the solver's
// own hierarchy to take its initial ordering from diagnostic geometry.
function audit(){
 const {proper,coplanar,boundary}=staticSelfIntersections([{id:m.id,p:m.p,prev:m.p,faces:m.faces,material}]);
 return {proper,coplanar,boundary};
}
const energy=()=>shellEnergy(constraints(m),m.stepSeconds??H);
const initial=energy(),before=audit(),times=[];
assert.equal(before.proper+before.coplanar,0);
let peakStrain=0,maxDepth=0,positiveJ=0,retries=0,substeps=0,peakGripErrorM=0,peakN=0;
record([m,initial,before]);
for(let i=0;i<frames;i++){
 const grips=i<frames/2?[{id:m.id,uv:[33*pitch,8*pitch],capacityN:1,
   goal:V(-8*pitch,material.thickness/2+pitch+.003*(i+1),0)}]:[];
 const start=performance.now(),r=stepCloth([m],[],[],grips);
 times.push(performance.now()-start);
 assert.ok(r.checked&&!r.rejected);
 peakStrain=Math.max(peakStrain,m.tension);
 for(const p of m.p)maxDepth=Math.max(maxDepth,material.thickness/2-p.y);
 for(const g of grips){
   peakGripErrorM=Math.max(peakGripErrorM,g.goal.distanceTo(m.p[8*34+33]));
   peakN=Math.max(peakN,g.forceEstimateN);
 }
 retries+=r.retries;substeps+=r.substeps;positiveJ+=r.unresolvedJ;
 record([r,grips,m,energy()]);
}
const after=audit(),wallMs=times.reduce((a,b)=>a+b),coldMs=times[0];
times.sort((a,b)=>a-b);
console.log(JSON.stringify({frames,vertices:m.p.length,faces:m.faces.length,simulatedS:frames*H,
 coldMs,wallMs,stepMs:[.5,.95,.99,1].map(q=>times[Math.ceil(q*frames)-1]),initial,final:energy(),
 peakGripErrorM,peakN,peakStrain,maxDepth,positiveJ,retries,substeps,before,after,sha256:hash.digest('hex')}));
