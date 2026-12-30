import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {interactiveResolution,interactiveLiftIssues,trialDense} from '../web/adaptive_garment.js';
import {constraints} from '../web/textile_physics.js';
function curved(id){
 const n=16,p=[],uv=[],faces=[];
 for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){
  p.push([x*.006,y*.006,.008*Math.sin(x*.3)*Math.sin(y*.3)]);uv.push([x*.006,y*.006]);
 }
 for(let y=0;y<n;y++)for(let x=0;x<n;x++){const i=y*(n+1)+x;faces.push([i,i+1,i+n+2],[i,i+n+2,i+n+1]);}
 const draft={panels:[{id:'panel',p,uv,faces,material:'cotton'}],seams:[]};
 const dense=assemblePattern(draft,id,PRESETS.cotton);dense.stepSeconds=1/45;
 return {m:dense,dense,draft,binding:null,extra:new Map(),inv:constraints(dense).inv};
}
test('dense local deformation witnesses preserve unrelated article and accepted source',()=>{
 const a=curved('a'),b=curved('b'),r={adaptive:[]};assert.ok(interactiveResolution(a,.03,new Set(),r));assert.ok(interactiveResolution(b,.03,new Set(),r));
 trialDense(a);trialDense(b);assert.equal(interactiveLiftIssues([a,b]).size,0);
 const source=a.dense.p.map(v=>v.clone()),saved=a.m.p.map(v=>v.clone());
 const node=Math.floor(a.m.p.length/2);a.m.p[node].add(new Vector3(.075,0,0));trialDense(a);
 const bad=interactiveLiftIssues([a,b]);assert.ok(bad.get(a)?.size);assert.ok(!bad.has(b));
 const ids=bad.get(a);assert.ok(ids.size<source.length);assert.ok(a.dense.p.every((v,i)=>v.equals(source[i])));
 saved.forEach((v,i)=>a.m.p[i].copy(v));trialDense(a);assert.equal(interactiveLiftIssues([a,b]).size,0);
 assert.ok(interactiveResolution(a,.03,ids,r));assert.ok([...ids].every(i=>a.binding.retained.has(i)));
 const actual=a.binding.dense;const exact=interactiveLiftIssues([a,b],[{a:actual,aIds:[17],depth:.001},{a:b.binding.dense,aIds:[23],depth:0}]);
 assert.ok(exact.get(a).has(17));assert.ok(!exact.has(b));
});

import {auditOutfit} from '../web/outfit-audit.js';
test('static crossing and collapsed material are identified by exact authored addresses',()=>{
 const m={id:'cloth',p:[[0,0,0],[1,0,0],[0,1,0],[2,0,0],[2,0,0],[2,1,0]],faces:[[0,1,2],[3,4,5]]};
 const skin=[[[.1,.1,-1],[.1,.1,1],[.5,.1,0]]];
 const r=auditOutfit([m],[],skin,{collectSites:true});
 assert.ok(r.body>0);assert.deepEqual([...r.materialSites.get('cloth')].sort(),[0,1,2,3,4,5]);assert.deepEqual([...r.materialFaces.get('cloth')].sort(),[0,1]);
 assert.throws(()=>auditOutfit([m],[],skin),/Collapsed garment face/);
});

test('crossed physical chord maps to its actual original material face support',()=>{
 const a=curved('a'),r={adaptive:[]};assert.ok(interactiveResolution(a,.03,new Set(),r));
 const f=a.m.faces.findIndex((f,i)=>{const p=a.binding.sourceSitesForFaces([i]);return p.size>3&&p.size<a.dense.p.length/2;});
 assert.ok(f>=0);
 const local=a.binding.sourceSitesForFaces([f]);
 for(const i of a.m.faces[f])assert.ok(local.has(a.binding.sourceIndex[i]));
 assert.ok(local.size<a.dense.p.length/2);
 assert.ok(interactiveResolution(a,.03,local,r));assert.ok([...local].every(i=>a.binding.retained.has(i)));
});

import {repairLocalMaterialContacts} from '../web/textile_physics.js';
test('local self/contact repair applies existing impulse only to implicated material articles',()=>{
 const make=(id,y)=>assemblePattern({panels:[{id:'p',material:'cotton',uv:[[0,0],[.04,0],[0,.04]],p:[[0,y,0],[.04,y,0],[0,y,.04]],faces:[[0,1,2]]}],seams:[]},id,PRESETS.cotton);
 const a=make('a',.0001),b=make('b',0),c=make('c',.0001);
 // Both actual opposing surfaces are in the original contact thickness;
 // the unrelated article is deliberately omitted from the local witness.
 const initial=c.p.map(v=>v.clone());
 const result=repairLocalMaterialContacts([a,b,c],[],1/240,new Map([[a,new Set([0,1,2])],[b,new Set([0,1,2])]]));
 assert.ok(result.normalImpulseNs>0);assert.ok(c.p.every((v,i)=>v.equals(initial[i])));
 assert.ok(a.p.some(v=>v.y!==.0001)||b.p.some(v=>v.y!==0));
});
