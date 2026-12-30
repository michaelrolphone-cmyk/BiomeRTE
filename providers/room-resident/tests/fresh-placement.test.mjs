import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints} from '../web/textile_physics.js';
import {kinematicSurfaceContacts} from '../web/textile_contact.js';
import {prepareClearAssembly} from '../web/ivory-cloud.js';
function fresh(){
 const material=PRESETS.cotton;
 const p=[new Vector3(-1,0,-1),new Vector3(-1,0,2),new Vector3(2,0,-1)];
 const skin={id:'surface',p,prev:p.map(q=>q.clone()),faces:[[0,1,2]],kinematicSurface:true,material};
 const uv=[[0,0],[.03,0],[0,.03]];
 const panel={id:'chart',p:uv.map(([x,z])=>[x,material.thickness*.3,z]),uv,faces:[[0,1,2]],material:'cotton'};
 const m=assemblePattern({panels:[panel],seams:[]},'article',material);
 return {m,skin,s:constraints(m)};
}
test('a new loft may solve thickness only within the original dressing radius',()=>{
 const {m,skin,s}=fresh(),radius=.001,uv=structuredClone(m.uv),faces=structuredClone(m.faces);
 const report=prepareClearAssembly(m,s,skin,radius,8);
 assert.ok(report.initialThicknessWitnesses>0&&report.contactPasses>0);
 assert.ok(report.maxDressingCorrectionM<=radius);
 assert.deepEqual(m.uv,uv);assert.deepEqual(m.faces,faces);
 assert.ok(m.p.every((q,i)=>q.equals(m.prev[i])));
 assert.equal(kinematicSurfaceContacts([m],constraints,skin,1/240,{collectOnly:true}).witnesses.length,0);
});
test('out-of-radius or already moving cloth is never repositioned',()=>{
 for(const moving of [false,true]){
   const {m,skin,s}=fresh();
   if(moving){m.stepSeconds=1/240;m.prev[0].x-=.0001;}
   const before=JSON.stringify([m.p,m.prev]);
   assert.throws(()=>prepareClearAssembly(m,s,skin,moving?.001:1e-10,8),/physically clear/);
   assert.equal(JSON.stringify([m.p,m.prev]),before);
 }
});

test('passive fitted contact projects the actual selected material vertex, not a coarse chord',()=>{
 const {m,skin}=fresh(),before=m.p.map(v=>v.clone());
 const report=kinematicSurfaceContacts([m],constraints,skin,1/240,{vertexOnly:true,verticesByMesh:new Map([[m,new Set([0])]])});
 assert.ok(m.p[0].y>before[0].y);assert.ok(m.p[1].equals(before[1]));assert.ok(m.p[2].equals(before[2]));
 assert.ok(report.normalImpulseNs>0);
 const actual=kinematicSurfaceContacts([m],constraints,skin,1/240,{collectOnly:true,vertexOnly:true});
 assert.ok(actual.witnesses.every(w=>w.aIds.length===1));assert.ok(actual.witnesses.some(w=>w.aIds[0]===1));
});
