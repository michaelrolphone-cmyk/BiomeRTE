import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';
import {refineMaterialChart} from '../web/textile_chart_refine.js';
const V=(...x)=>new Vector3(...x),reference=[V(0,0,0),V(1,0,0),V(0,1,0),V(0,0,1)],faces=[[0,1,2],[1,0,3]],uv=[[83,0],[0,0],[83,1],[0,-1]],positions=reference.map(p=>p.clone());
const area=(p,f)=>p[f[1]].clone().sub(p[f[0]]).cross(p[f[2]].clone().sub(p[f[0]])).length()*.5;
const mix=(p,f,w)=>f.reduce((v,i,j)=>v.addScaledVector(p[i],w[j]),V());
test('conforming shared edge and adjacent edge preserve each intrinsic parent and periodic material addresses',()=>{
 const q=refineMaterialChart({faces,uv,reference,positions,periodU:84},[[0,1],[1,2]]);
 assert.equal(q.faces.length,5);assert.equal(q.reference.length,6);assert.equal(q.uv[4][0],83.5);
 assert.equal(q.faces.filter(f=>f.includes(0)&&f.includes(1)).length,0);
 for(let i=0;i<faces.length;i++){
  assert.equal(q.faces.reduce((s,f,j)=>s+(q.parents[j]===i?area(q.reference,f):0),0),area(reference,faces[i]));
  for(const w of [[.2,.3,.5],[.5,.5,0],[1,0,0],[0,0,1]]){
   const row=q.rebind(i,w);assert.ok(mix(q.reference,row.f,row.w).distanceTo(mix(reference,faces[i],w))<1e-15);
  }
 }
});
test('physical new node placement changes only posed configuration, not rest metric',()=>{
 const q=refineMaterialChart({faces,uv,reference,positions,periodU:84},[[0,1]],({position})=>position.add(V(0,.1,0)));
 assert.deepEqual(q.reference[4].toArray(),[.5,0,0]);assert.deepEqual(q.positions[4].toArray(),[.5,.1,0]);assert.equal(q.reference.length,5);assert.equal(q.faces.length,4);
 assert.deepEqual(q.rebind(0,[.5,.5,0]).w.filter(x=>x!==0),[1]);
});
test('invalid edge and nonfinite placement fail without modifying source',()=>{
 assert.throws(()=>refineMaterialChart({faces,uv,reference,positions},[[2,3]]),/missing/);
 assert.throws(()=>refineMaterialChart({faces,uv,reference,positions},[[0,1]],()=>V(Infinity,0,0)),/Non-finite/);
 assert.equal(reference.length,4);assert.equal(faces.length,2);
});
test('matching multiple fractional seam knots retain both material sides and exact attachment parameters',()=>{
 const q=refineMaterialChart({faces,uv,reference,positions,periodU:84},[[0,1,.25],[1,0,.25]]);
 assert.equal(q.faces.length,6);assert.equal(q.reference.length,6);
 assert.deepEqual(q.newSites.map(r=>r.t),[.25,.75]);
 for(let i=0;i<faces.length;i++){
  assert.equal(q.faces.reduce((s,f,j)=>s+(q.parents[j]===i?area(q.reference,f):0),0),area(reference,faces[i]));
  for(const w of [[.2,.3,.5],[.75,.25,0],[.25,.75,0],[0,0,1]]){
   const row=q.rebind(i,w);assert.ok(mix(q.reference,row.f,row.w).distanceTo(mix(reference,faces[i],w))<1e-15);
  }
 }
});
