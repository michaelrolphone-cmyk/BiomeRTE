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
