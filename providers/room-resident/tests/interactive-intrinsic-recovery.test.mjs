import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {makeShell} from '../web/textile_shell.js';
import {interactiveEdges,repairInteractiveFragments} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';

function patch(){
 const p=[[0,0,0],[.1,0,0],[0,.1,0],[.1,.1,0],[.2,0,0],[.2,.1,0]].map(v=>new Vector3(...v));
 return {id:'fixture',p,prev:p.map(v=>v.clone()),uv:[[0,0],[.1,0],[0,.1],[.1,.1],[.2,0],[.2,.1]],faces:[[0,1,2],[1,3,2],[1,4,3],[4,5,3]],material:PRESETS.wardrobe};
}
test('intrinsic rest survives remesh and corrupted persisted rest',()=>{
 const m=patch();m.p[0].set(-2,0,0);m.interactiveRest=new Float64Array(9).fill(2);
 const a=makeShell(m),r=interactiveEdges(a);
 assert.ok(Math.max(...r)<.15);
 assert.deepEqual([...interactiveEdges(makeShell(m))],[...r]);
 assert.ok(r.some(v=>Math.abs(v-.1)<1e-12));
});
test('localized impossible fragment returns to last actual endpoint, unaffected stays',()=>{
 const m=patch(),s=makeShell(m),rest=interactiveEdges(s),old=m.p.map(v=>v.clone());
 m.p[0].set(-100,0,0);m.prev[0].copy(m.p[0]);m.p[5].y+=.001;
 const actual=m.p[5].clone(),bad=repairInteractiveFragments(m,s,rest,old,.2);
 assert.ok(bad.has(0));assert.ok(!bad.has(5));assert.ok(m.p[0].equals(old[0]));assert.ok(m.prev[0].equals(old[0]));assert.ok(m.p[5].equals(actual));
});

test('interactive edge response derives finite directional material coefficients',()=>{
 const m=patch(),s=makeShell(m);
 const e=[...s.edges.values()];assert.ok(e.every(x=>x.materialElastic>0&&Number.isFinite(x.materialElastic)&&x.materialHardening>0));
 const horizontal=e.find(x=>[x.a,x.b].includes(0)&&[x.a,x.b].includes(1)),vertical=e.find(x=>[x.a,x.b].includes(0)&&[x.a,x.b].includes(2));
 assert.ok(horizontal.materialElastic>vertical.materialElastic);
 assert.ok(horizontal.materialHardening>vertical.materialHardening);
});

import {dampFittedMaterialVelocity,dissipateFittedContactVelocity,constraints} from '../web/textile_physics.js';
test('calibrated material viscosity dissipates relative velocity without removing translation',()=>{
 const m=patch(),s=constraints(m),v=m.p.map((_,i)=>new Vector3(i%2?1:-1,.2,0));
 const momentum=()=>v.reduce((q,w,i)=>q.addScaledVector(w,1/s.inv[i]),new Vector3());
 const energy=()=>v.reduce((q,w,i)=>q+w.lengthSq()/(2*s.inv[i]),0);
 const before=momentum(),e=energy();dampFittedMaterialVelocity(m,v,1/45);
 assert.ok(energy()<e);assert.ok(momentum().distanceTo(before)<1e-10);
 const uniform=m.p.map(()=>new Vector3(.5,.2,.1));dampFittedMaterialVelocity(m,uniform,1/45);assert.ok(uniform.every(w=>w.equals(new Vector3(.5,.2,.1))));
});
test('actual body contact eliminates artificial rebound and uses measured Coulomb impulse',()=>{
 const row={normal:new Vector3(0,1,0),bodyTravel:new Vector3(),impulseNs:1,staticFriction:.5,kineticFriction:.3};
 let v=new Vector3(1,2,0);dissipateFittedContactVelocity(v,new Vector3(1,0,0),1,1/45,[row]);
 assert.ok(Math.abs(v.y)<1e-12);assert.ok(v.x<1&&v.x>=0);
 v=new Vector3(.1,-1,0);dissipateFittedContactVelocity(v,new Vector3(.1,-.8,0),1,1/45,[row]);assert.ok(v.length()<1e-12);
});

import {boundFittedMaterialWork} from '../web/textile_physics.js';
test('local material work contracts an unsupported stretched fragment while retaining actual translation',()=>{
 const m=patch(),old=m.p.map(v=>v.clone()),incoming=m.p.map(()=>new Vector3());
 // A rigid translation costs no local strain work.
 for(const p of m.p)p.add(new Vector3(.02,.03,.04));
 assert.equal(boundFittedMaterialWork(m,old,incoming,new Map(),1/45).size,0);
 m.p[0].x-=.2;
 const repaired=boundFittedMaterialWork(m,old,incoming,new Map(),1/45);assert.ok(repaired.has(0));
 const s=constraints(m);for(const e of s.edges.values())assert.ok(Math.abs(m.p[e.a].distanceTo(m.p[e.b])-old[e.a].distanceTo(old[e.b]))<1e-10);
});
