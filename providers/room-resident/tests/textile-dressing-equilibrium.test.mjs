import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';
import {authoredPiece} from '../web/wardrobe_textiles.js';
import {constraints,invalidate} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';
import {connectedMaterialMetric,connectedMaterialPotential} from '../web/textile_global_step.js';
import {restrictedDressingMetric} from '../web/textile_dressing_equilibrium.js';
const V=(...x)=>new Vector3(...x);
test('quasistatic dressing tangent uses actual constitutive potential and no inertia or velocity gradient',()=>{
 const m=authoredPiece('panel',PRESETS.cotton,[V(0,.01,0),V(.03,.01,0),V(0,.01,.03)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 m.integration={shell:'coupled-implicit'};invalidate(m);const s=constraints(m),dt=1/45;
 m.p[1].x=.045;m.prev[1].x=-.02;
 const k=()=>3000,measure=()=>connectedMaterialPotential([s],[],dt,k),metric=connectedMaterialMetric([s],[],dt,k,{quasistatic:true});
 const eps=1e-8,old=m.p[1].x;m.p[1].x=old+eps;const plus=measure();m.p[1].x=old-eps;const minus=measure();m.p[1].x=old;
 const physicalGradient=(plus-minus)/(2*eps);assert.ok(Math.abs(metric.gradient[3]/(dt*dt)-physicalGradient)<Math.abs(physicalGradient)*1e-5);
 m.prev[1].x=.08;const changed=connectedMaterialMetric([s],[],dt,k,{quasistatic:true});assert.deepEqual(changed.gradient,metric.gradient);
 const q=restrictedDressingMetric(metric,[],new Set([1]));assert.deepEqual(q.metric.gradient,metric.gradient.slice(3,6));assert.deepEqual([...q.expand([1,2,3])],[0,0,0,1,2,3,0,0,0]);
});

import {seamArcDressingCandidates} from '../web/textile_dressing_seam.js';
test('physical fractional common seam correction preserves exact reference and all real joins, propagates to incident material fan',()=>{
 const ref=[V(0,0,0),V(.0002,0,0),V(.004,0,0),V(.001,.003,0),V(-.002,.003,0)];
 const build=()=>({p:ref.map(x=>x.clone()),referenceP:ref.map(x=>x.clone()),faces:[[0,1,3],[1,2,3],[0,3,4]]});
 const a=build(),b=build();a.p[1].y=b.p[1].y=.001;
 const pair={sewn:{panels:[{crotch:{ids:[0,1,2],t:[0,.05,1]}},{crotch:{ids:[0,1,2],t:[0,.05,1]}}]},coarse:[{sites:[0,1,2,3,4]},{sites:[0,1,2,3,4]}],pieces:[{m:a},{m:b}]};
 const original=a.referenceP.map(x=>x.toArray()),c=seamArcDressingCandidates(pair,[a,b],.0007);
 const arc=c.find(x=>!x.fanNodes),fan=c.find(x=>x.fanNodes);
 assert.ok(arc&&fan);assert.equal(arc.direction[4],-.001);assert.equal(arc.direction[19],-.001);
 assert.equal(arc.direction[10],0);assert.ok(fan.direction[10]<0);assert.equal(fan.direction[10],fan.direction[25]);
 assert.equal(fan.direction[1],0);assert.equal(fan.direction[7],0);
 assert.deepEqual(a.referenceP.map(x=>x.toArray()),original);assert.equal(a.p[1].y,.001);assert.equal(b.p[1].y,.001);
 const bonded=seamArcDressingCandidates(pair,[a,b],.0007,[{a:{m:a,f:[3]},b:{m:b,f:[3]}}]);
 assert.ok(bonded.every(c=>c.direction[10]===0&&c.direction[25]===0));
});
test('fractional source edge correction follows actual affine parent deformation, preserving both welded sides',()=>{
 const ref=[V(0,0,0),V(.0002,0,0),V(.004,0,0)],build=()=>({p:ref.map(x=>x.clone()),referenceP:ref.map(x=>x.clone()),faces:[[0,1,2]]});
 const a=build(),b=build();a.p[1].y=b.p[1].y=.001;a.p[2].y=b.p[2].y=.004;
 const pair={sewn:{panels:[{crotch:{ids:[0,1,2],t:[0,.05,1]}},{crotch:{ids:[0,1,2],t:[0,.05,1]}}]},coarse:[{sites:[0,1,2]},{sites:[0,1,2]}],pieces:[{m:a},{m:b}],charts:[{refinement:{newSites:[{i:1,edge:[0,2],t:.05}]}},{}]};
 const c=seamArcDressingCandidates(pair,[a,b],.0007).find(x=>x.parentAffine);
 assert.ok(c);assert.ok(Math.abs(c.direction[4]+.0008)<1e-12);assert.equal(c.direction[4],c.direction[13]);assert.equal(a.referenceP[1].y,0);
});
import {intrinsicTriangleCandidates} from '../web/textile_dressing_seam.js';
test('skinny triangle proposal restores true reference material altitude and shear with unchanged rest metric and real joined coordinates',()=>{
 const ref=[V(0,0,0),V(.02,0,0),V(.003,.0002,0)],build=()=>({id:'p',p:ref.map(x=>x.clone()),referenceP:ref.map(x=>x.clone()),faces:[[0,1,2]]});
 const a=build(),b=build();a.p[2].set(.012,.002,0);b.p[2].copy(a.p[2]);
 const links=[{a:{m:a,f:[2],w:[1]},b:{m:b,f:[2],w:[1]},h:{boundaryJoin:true,slack:0}}];
 const c=intrinsicTriangleCandidates([a,b],.0007,links)[0];c.direction=new Float64Array(18);for(const [i,v] of c.entries)c.direction[i]=v;
 assert.ok(c.intrinsicTriangle);assert.equal(c.referenceAltitudeM,.0002);assert.equal(c.actualAltitudeM,.002);
 assert.ok(Math.abs(a.p[2].x+c.direction[6]-.003)<1e-12);assert.ok(Math.abs(a.p[2].y+c.direction[7]-.0002)<1e-12);
 assert.deepEqual([...c.direction.slice(6,9)],[...c.direction.slice(15,18)]);
 assert.equal(a.referenceP[2].y,.0002);assert.equal(a.p[2].y,.002);
});
import {dressMaterialEquilibrium} from '../web/textile_dressing_equilibrium.js';
import {runPhysicalSync} from '../web/textile_async.js';
test('one verified material geometry proposal preserves full physical-time ownership for caller retry',()=>{
 const m=authoredPiece('panel',PRESETS.cotton,[V(0,.01,0),V(.03,.01,0),V(0,.01,.03)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 m.integration={shell:'coupled-implicit'};invalidate(m);const s=constraints(m),dt=1/30;m.p[1].x=.045;
 const d=new Float64Array(9);d[3]=-.015;
 const checks=[],query=(nodes,travel)=>{checks.push({position:nodes[1].x,swept:travel.some(Boolean)});return {feasible:true,rows:[],priority:0,selfProper:0,swept:0};};
 const result=runPhysicalSync(dressMaterialEquilibrium([s],[],dt,()=>850,query,{singleProposal:true,seamCandidates:()=>[{direction:d,moveM:.015,controls:[]}]}));
 assert.equal(result.accepted,1);assert.ok(result.final<result.initial);assert.equal(result.trials,1);
 assert.ok(checks.some(x=>x.swept));assert.ok(checks.some(x=>!x.swept&&x.position===.03));assert.equal(m.p[1].x,.03);
});
