import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {solveImplicitContactMetric,solveImplicitContactMetricAsync} from '../web/textile_contact_metric.js';
const v=(...x)=>new Vector3(...x);
test('coupled metric transmits a unilateral point load into neighboring material without body motion',()=>{
 const m={mass:Float64Array.from([1,1,1,1,1,1]),diag:Float64Array.from([101,1,1,101,1,1]),terms:[{idx:[0,3],G:[[1],[-1]],tangent:[[100]]}]};
 const row={gradient:new Map([[0,v(1,0,0)]]),depth:.01};
 const r=solveImplicitContactMetric([m],[row],20);
 assert.ok(r.remaining<1e-8);assert.ok(Math.abs(r.displacement[0]-.01)<1e-8);
 assert.ok(Math.abs(r.displacement[3]-.01*100/101)<1e-8);
 assert.equal(r.displacement[1],0);assert.ok(r.duals[0].impulse>0);
});
test('multiple opposing unilateral rows solve simultaneously rather than each moving the same node independently',()=>{
 const m={mass:Float64Array.from([1,1,1,1,1,1]),diag:Float64Array.from([1,1,1,1,1,1]),terms:[]};
 const rows=[{gradient:new Map([[0,v(1,0,0)],[1,v(-1,0,0)]]),depth:.02},{gradient:new Map([[1,v(1,0,0)]]),depth:.01}];
 const r=solveImplicitContactMetric([m],rows,100);assert.ok(r.remaining<1e-8);
 assert.ok(r.displacement[0]-r.displacement[3]>=.02-1e-8);assert.ok(r.displacement[3]>=.01-1e-8);
});

test('asynchronous native contact solves and transport fallback use the same complementarity objective',async()=>{
 const m={mass:Float64Array.from([1,1,1]),diag:Float64Array.from([1,1,1]),terms:[]},rows=[{gradient:new Map([[0,v(1,0,0)]]),depth:.01}];
 const portable=solveImplicitContactMetric([m],rows,30),seen=[];
 const native=await solveImplicitContactMetricAsync([m],rows,30,1e-8,undefined,async(A,rhs)=>{
   seen.push(A[0].get(0));return {solution:Float64Array.from(rhs,(r,i)=>r/A[i].get(i))};
 });
 const fallback=await solveImplicitContactMetricAsync([m],rows,30,1e-8,undefined,async()=>null);
 assert.ok(seen.length>0);assert.ok(native.remaining<=1e-8&&fallback.remaining<=1e-8);
 assert.ok(Math.abs(native.displacement[0]-portable.displacement[0])<1e-10);
 assert.deepEqual([...fallback.displacement],[...portable.displacement]);
});

test('global energy force and a previously separated unilateral surface share the same constrained proposal',()=>{
 const m={mass:Float64Array.from([1,1,1]),diag:Float64Array.from([1,1,1]),gradient:Float64Array.from([.03,0,0]),terms:[]};
 const free=solveImplicitContactMetric([m],[],10);assert.ok(Math.abs(free.displacement[0]+.03)<1e-10);
 const constrained=solveImplicitContactMetric([m],[{gradient:new Map([[0,v(1,0,0)]]),depth:-.01}],40);
 assert.ok(constrained.remaining<=1e-8);
 assert.ok(Math.abs(constrained.displacement[0]+.01)<1e-8);
});
import {authoredPiece} from '../web/wardrobe_textiles.js';
import {constraints,invalidate} from '../web/textile_physics.js';
import {beginShell} from '../web/textile_shell.js';
import {PRESETS} from '../web/textile_presets.js';
import {constrainedMaterialProposal} from '../web/textile_global_step.js';
import {runPhysicalSync} from '../web/textile_async.js';
test('a feasible swept witness cannot certify unresolved fresh endpoint thickness',()=>{
 const m=authoredPiece('panel',PRESETS.cotton,[v(0,.01,0),v(.03,.01,0),v(0,.01,.03)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 m.integration={shell:'coupled-implicit'};invalidate(m);const shell=constraints(m),dt=1/30;
 m.p[1].x=.045;m.prev[1].copy(m.p[1]);beginShell(shell,dt);
 const prev=m.prev.map(p=>p.clone()),limit=.042;let rejectedEndpoint=0,sweeps=0,ends=0;
 const query=(nodes,travel,{endpoint=false,initial=false}={})=>{
   if(!endpoint){sweeps++;return {rows:[],feasible:true};}
   ends++;assert.ok(!travel.some(Boolean));
   if(initial)return {rows:[],feasible:true};
   const depth=limit-nodes[1].x;if(depth>1e-8)rejectedEndpoint++;
   return {rows:[{key:'actual-endpoint',gradient:new Map([[1,v(1,0,0)]]),depth}],feasible:depth<=1e-8};
 };
 const result=runPhysicalSync(constrainedMaterialProposal([shell],[],dt,()=>850,query,{sweeps:8}));
 assert.ok(sweeps&&ends&&rejectedEndpoint,'a real swept endpoint disagreement must be exercised');
 assert.ok(result.accepted);assert.ok(m.p[1].x>=limit-1e-8);
 assert.ok(m.prev.every((p,i)=>p.equals(prev[i])),'physical prior positions remain unchanged');
});
