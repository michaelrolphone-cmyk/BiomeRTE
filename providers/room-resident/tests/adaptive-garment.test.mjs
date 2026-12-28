import {Vector3} from 'three';
import assert from 'node:assert/strict';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {reduceDraft,denseBinding,transferRepresentation,useFull,updateAcceptedDense,protectContacts,projectConstitutiveHistory,installConstitutiveHistory} from '../web/adaptive_garment.js';
const panel=(id,offset,reverse=false)=>{
 const n=8,p=[],uv=[],faces=[];
 for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){p.push([offset+x*.01,y*.01,0]);uv.push([x*.01,y*.01]);}
 for(let y=0;y<n;y++)for(let x=0;x<n;x++){const a=y*(n+1)+x,b=a+1,c=a+n+1,d=c+1;faces.push([a,b,d],[a,d,c]);}
 return {id,p,uv,faces,material:'cotton'};
};
const p=panel('a',0),q=panel('b',.08),draft={panels:[p,q],seams:[{name:'seam',a:['a',Array.from({length:9},(_,i)=>8+9*i)],b:['b',Array.from({length:9},(_,i)=>9*i)]}]};
const reduced=reduceDraft(draft,PRESETS.cotton,.5),mesh=assemblePattern(reduced.draft,'sample',PRESETS.cotton),bound=denseBinding(draft,reduced,mesh,PRESETS.cotton);
assert.ok(bound.evidence.solverFaces<bound.evidence.originalFaces);
assert.ok(bound.evidence.massErrorKg<1e-12);assert.ok(bound.evidence.maxInitialDisplacementM<1e-12);
for(const q of mesh.p)q.add(new Vector3(.1,.2,.3));assert.ok(bound.update().sharedJoinErrorM<1e-12);
console.log(JSON.stringify(bound.evidence));

const full=assemblePattern(draft,'sample',PRESETS.cotton);
full.stepSeconds=.01;
for(let i=0;i<full.p.length;i++)full.prev[i].copy(full.p[i]).add(new Vector3(-.0001,0,0));
let a=transferRepresentation(draft,full,.5);
assert.ok(a);assert.ok(a.positionError<1e-13);assert.ok(a.historyError<1e-13);
const original=full.p.map(v=>v.clone()),history=full.prev.map(v=>v.clone()),identity=full.faces;
a.dense=full;
const additions=protectContacts(a,[{a:full,b:null,aIds:full.faces[40],bIds:[]}]);
assert.ok(additions>0);
assert.ok(a.binding.strainSites().length===0);
assert.ok(useFull(a));assert.equal(a.m,full);assert.equal(full.faces,identity);
for(let i=0;i<full.p.length;i++){assert.ok(original[i].distanceTo(full.p[i])<1e-13);assert.ok(history[i].distanceTo(full.prev[i])<1e-13);}
const bent=assemblePattern(draft,'sample',PRESETS.cotton);bent.prev[20].z=.002;
assert.equal(transferRepresentation(draft,bent,.5),null); // preserve actual nonrepresentable velocity
console.log('exact source-address transfer, velocity, weld, protected contact, nonrepresentable history fallback verified');

import {constraints,stepCloth,acceptedMaterialSubsteps} from '../web/textile_physics.js';
import {endShell} from '../web/textile_shell.js';
const material=assemblePattern(draft,'sample',PRESETS.cotton);
constraints(material);const before=material.relaxedStrain.map((_,i)=>.01*Math.sin(i));
installConstitutiveHistory(material,before);
const coarse=assemblePattern(reduced.draft,'sample',PRESETS.cotton);
const metrics=projectConstitutiveHistory(material,coarse);assert.ok(metrics.targetIntegral.every((n,i)=>Math.abs(n-metrics.sourceIntegral[i])<1e-12));assert.deepEqual(material.relaxedStrain,before);
const flat={panels:[{id:'a',p:[[0,0,0],[.02,0,0],[0,.02,0]],uv:[[0,0],[.02,0],[0,.02]],faces:[[0,1,2]],material:'cotton'}],seams:[]};const tracking=assemblePattern(flat,'sample',PRESETS.cotton);
tracking.p[1].x+=.0001;tracking.prev[1].x+=.0001;tracking.refinement=1;tracking.refinementPhase=1;
const report=stepCloth([tracking],[],tracking.links,[],{dt:1/240,gravity:0,captureMaterialSubsteps:new Set(['sample'])});
const receipts=report[acceptedMaterialSubsteps];assert.ok(receipts.length>=2);assert.equal(receipts[0].from,0);assert.equal(receipts.at(-1).to,1);
const shadow=assemblePattern(flat,'sample',PRESETS.cotton),shell=constraints(shadow);
for(const r of receipts){for(const [i,q] of r.rows[0].p.entries())shadow.p[i].copy(q);endShell(shell,r.seconds);}
assert.deepEqual(shadow.relaxedStrain,tracking.relaxedStrain);
const old=material.relaxedStrain.slice();
const proposed=bound.advanceHistory(material,[{seconds:1/240,p:mesh.p}]);assert.deepEqual(material.relaxedStrain,old);assert.ok(proposed.length===old.length);
console.log('constitutive state integral, native substep receipt and speculative history custody verified');

const savedP=tracking.p.map(v=>v.clone()),savedHistory=tracking.relaxedStrain.slice();
assert.throws(()=>stepCloth([tracking],[],[],[],{dt:1/240,gravity:0,captureMaterialSubsteps:new Set(['sample']),validateEndpoint(){throw RangeError('reject test');}}),/reject test/);
assert.deepEqual(tracking.relaxedStrain,savedHistory);for(let i=0;i<savedP.length;i++)assert.ok(savedP[i].equals(tracking.p[i]));
