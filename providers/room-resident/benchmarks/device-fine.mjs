import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {reduceDraft,denseBinding,installConstitutiveHistory} from '../web/adaptive_garment.js';
import {constraints,stepCloth,acceptedMaterialSubsteps,acceptedFineHistory,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240;
function panel(id,offset){
 const n=8,p=[],uv=[],faces=[];
 for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){p.push([offset+x*.01,.5+y*.01,0]);uv.push([x*.01,y*.01]);}
 for(let y=0;y<n;y++)for(let x=0;x<n;x++){const a=y*(n+1)+x,b=a+1,c=a+n+1,d=c+1;faces.push([a,b,d],[a,d,c]);}
 return {id,p,uv,faces,material:'cotton'};
}
const draft={panels:[panel('a',0),panel('b',.08)],seams:[{name:'seam',a:['a',Array.from({length:9},(_,i)=>8+9*i)],b:['b',Array.from({length:9},(_,i)=>9*i)]}]};
const reduced=reduceDraft(draft,PRESETS.cotton,.5),mesh=assemblePattern(reduced.draft,'sample',PRESETS.cotton),bound=denseBinding(draft,reduced,mesh,PRESETS.cotton);
const full=assemblePattern(draft,'sample',PRESETS.cotton);
constraints(full);const initial=full.relaxedStrain.map((_,i)=>.0001*Math.sin(i));installConstitutiveHistory(full,initial);
mesh.stepSeconds=dt;mesh.refinement=1;mesh.refinementPhase=1;
softContacts([mesh],constraints,dt,null,{},null,true);
const backend=process.argv.includes('--reference')?null:await variationalDevice();if(!process.argv.includes('--reference'))assert.ok(backend);
setVariationalDevice(backend);
const captureMaterialSubsteps=new Set([mesh.id]),deviceFineHistory=new Map([[mesh.id,bound.deviceHistoryDescriptor(full)]]);
const report=stepCloth([mesh],[],mesh.links,[],{dt,gravity:0,captureMaterialSubsteps,deviceFineHistory});
const receipts=report[acceptedMaterialSubsteps];
assert.ok(receipts.length>=2);
const exact=bound.advanceHistory(full,receipts.map(r=>({seconds:r.seconds,p:r.rows[0].p}))),native=report[acceptedFineHistory]?.get(mesh.id);
assert.deepEqual(full.relaxedStrain,initial);
let error=0;if(backend){
 assert.ok(native,JSON.stringify(backend.stats));assert.equal(native.length,exact.length);
 for(let i=0;i<native.length;i++)error=Math.max(error,Math.abs(native[i]-exact[i]));
 assert.ok(error<1e-12,error);assert.equal(backend.stats.fineReadbacks,1);
}
const held=full.relaxedStrain.slice(),p=mesh.p.map(v=>v.clone()),history=mesh.relaxedStrain.slice();
assert.throws(()=>stepCloth([mesh],[],mesh.links,[],{dt,gravity:0,captureMaterialSubsteps,deviceFineHistory,validateEndpoint(){throw RangeError('intentional postcondition rejection');}}),/intentional postcondition rejection/);
assert.deepEqual(full.relaxedStrain,held);assert.deepEqual(mesh.relaxedStrain,history);
for(let i=0;i<p.length;i++)assert.ok(mesh.p[i].equals(p[i]));
if(backend)assert.equal(backend.stats.faults,0,JSON.stringify(backend.stats));
setVariationalDevice(null);console.log(JSON.stringify({scope:'Physical reduced sewn chart with actual dense fine constitutive law and postcondition rollback',coarseFaces:mesh.faces.length,denseFaces:full.faces.length,substeps:receipts.length,unresolved:report.unresolvedJ,error,device:backend?.stats}));
