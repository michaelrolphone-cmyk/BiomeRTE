import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {referenceBoundaryAttachment} from '../web/native_fitted_lower.js';
const V=(...a)=>new Vector3(...a);
test('a real adjacent material boundary is attached by its reference geometry, not body coordinates',()=>{
 const p=[V(.1,0,.1),V(.2,0,.1),V(.1,.2,.1),V(.2,.2,.1)];
 const section={first:400,m:{id:'band',referenceP:p},ring:{rows:2,coarse:{uv:[[0,0],[1,0],[0,1],[1,1]]}}};
 const leg={id:'leg',referenceP:[V(0,.19,0),V(.3,.19,0),V(0,.19,.3),V(.3,.19,.3)],faces:[[0,1,2],[2,1,3]]};
 const result=referenceBoundaryAttachment(section,[leg]);
 assert.equal(result.evidence.boundary,1);assert.equal(result.links.length,2);
 assert.ok(Math.abs(result.evidence.meanM-.01)<1e-12);
 for(const [j,l] of result.links.entries()){assert.deepEqual(l.a.binding.f,[j+2]);assert.equal(l.b.id,'leg');assert.ok(Math.abs(l.b.binding.w.reduce((a,b)=>a+b)-1)<1e-12);assert.ok(Math.abs(l.slack-.01)<1e-12);}
});
test('multi-panel fit uses one garment-local metric and preserves actual seam length scaling and mass',async()=>{
 const {fittedMetric}=await import('../web/native_fitted_runtime.js');
 const {authoredPiece}=await import('../web/wardrobe_textiles.js');
 const {PRESETS}=await import('../web/textile_presets.js');
 const {constraints}=await import('../web/textile_physics.js');
 const make=(id,x)=>authoredPiece(id,PRESETS.cotton,[V(x,1,0),V(x+.1,1,0),V(x,.8,0)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]});
 const a=make('a',-.2),b=make('b',.1),point=m=>({id:m.id,binding:{f:[0],w:[1]}}),seam={a:point(a.m),b:point(b.m),slack:.3};
 const mass=[constraints(a.m).inv.slice(),constraints(b.m).inv.slice()],metric=fittedMetric({pieces:[a,b],seams:[seam]});
 metric.set([.8,1.2,1]);
 assert.ok(Math.abs(seam.slack-.24)<1e-12);assert.ok(Math.abs(a.m.referenceP[0].x+.16)<1e-12);assert.ok(Math.abs(b.m.referenceP[0].x-.08)<1e-12);
 assert.equal(a.m.p[0].x,-.2);assert.equal(b.m.p[0].x,.1); // no contraction through a body
 assert.ok(Math.abs(a.m.referenceP[2].y-.76)<1e-12);assert.ok(Math.abs(a.m.p[2].y-.76)<1e-12);
 assert.deepEqual(constraints(a.m).inv,mass[0]);assert.deepEqual(constraints(b.m).inv,mass[1]);
});
test('owner pull supplies the measured pick origin separately from its latest target',async()=>{
 const {handContact}=await import('../web/wardrobe_textiles.js');
 const {Vector3}=await import('three'),v=(...x)=>new Vector3(...x);
 const hit={id:'material',patch:[{i:0,weight:1,offset:v(1,2,3)}]};
 const pointer={hit,cursor:v(20,30,40),viewerDisplacement:v(5,-2,8)};
 const group={id:'material',lookup:[{m:{id:'sewn-panels'},i:0}]},handles=[],seen=[];
 handContact({pointer},[group],[],handles,(h,material,origin)=>seen.push({h,material,origin}));
 assert.equal(handles.length,1);assert.equal(seen[0].h,hit);
 assert.ok(seen[0].origin.distanceTo(v(16,34,35).multiplyScalar(.0024))<1e-12);
 assert.ok(handles[0].goal.distanceTo(v(21,32,43).multiplyScalar(.0024))<1e-12);
 assert.equal(handles[0].binding.f[0],0);
});

test('initial attached section follows real seam displacement without a persistent anchor',async()=>{
 const {transportAttachedMaterial}=await import('../web/native_fitted_lower.js');
 const p=[V(0,0,0),V(1,0,0),V(0,1,0),V(1,1,0)],m={p:p.map(x=>x.clone()),prev:p.map(x=>x.clone()),referenceP:p,faces:[[0,1,2],[1,3,2]]};
 const report=transportAttachedMaterial(m,new Map([[0,V(0,0,.1)],[1,V(0,0,.1)]]));
 assert.equal(report.nodes,4);assert.equal(report.boundary,2);
 assert.ok(m.p.every(p=>Math.abs(p.z-.1)<1e-12));assert.deepEqual(m.p,m.prev);assert.ok(m.referenceP.every(p=>p.z===0));
});
