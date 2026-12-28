import {Vector3} from 'three';
import assert from 'node:assert/strict';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {reduceDraft,denseBinding} from '../web/garment_coarse_benchmark.js';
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
