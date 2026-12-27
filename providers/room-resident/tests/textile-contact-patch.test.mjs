import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';import {contactPatchDirections} from '../web/textile_contact_patch.js';
const V=(...a)=>new Vector3(...a);
test('overlapping contact patches share exact local tangent while isolated coordinates are unchanged',()=>{
 const metric={mass:Float64Array.from({length:12},()=>1),diag:Float64Array.from({length:12},()=>1),gradient:new Float64Array(12),terms:[]},
 rows=[{depth:.1,gradient:new Map([[0,V(1,0,0)],[1,V(-1,0,0)]])},{depth:.1,gradient:new Map([[1,V(1,0,0)],[2,V(-1,0,0)]])}];
 const out=contactPatchDirections(metric,rows,{sweeps:40});assert.equal(out.length,1);assert.equal(out[0].nodes,3);assert.equal(out[0].rows,2);assert.ok(out[0].remaining<1e-8);assert.ok(out[0].direction[0]-out[0].direction[3]>=.1-1e-8);assert.ok(out[0].direction[3]-out[0].direction[6]>=.1-1e-8);assert.equal(out[0].direction[9],0);
});
test('actual nonpositive active witness restricts a local patch before contact is violated',()=>{
 const metric={mass:Float64Array.from({length:6},()=>1),diag:Float64Array.from({length:6},()=>1),gradient:new Float64Array(6),terms:[]};
 const rows=[{depth:.1,gradient:new Map([[0,V(1,0,0)],[1,V(1,0,0)]])},{depth:-.02,gradient:new Map([[0,V(-1,0,0)]])}];
 const out=contactPatchDirections(metric,rows,{sweeps:40})[0];assert.equal(out.rows,2);assert.equal(out.positive,1);assert.ok(out.remaining<1e-8);assert.ok(out.direction[0]<=.02+1e-8);assert.ok(out.direction[0]+out.direction[3]>=.1-1e-8);
});
import {contactPatchDirectionSteps} from '../web/textile_contact_patch.js';
import {runPhysicalAsync} from '../web/textile_async.js';
test('construction can await the identical native local metric and retains actual contact displacement',async()=>{
 const metric={mass:Float64Array.from([1,1,1]),diag:Float64Array.from([1,1,1]),terms:[],gradient:new Float64Array(3)};
 const rows=[{gradient:new Map([[0,new Vector3(1,0,0)]]),depth:.01}];
 const sync=contactPatchDirections(metric,rows),calls=[];
 const native=await runPhysicalAsync(contactPatchDirectionSteps(metric,rows,{batch:true}),async(matrix,rhs)=>{
  calls.push(rhs.columns?.length??1);
  const solve=col=>Float64Array.from(col,(v,i)=>v/matrix[i].get(i));
  if(rhs.columns)return {columns:rhs.columns.map(solve)};
  return {solution:solve(rhs)};
 });
 assert.ok(calls.some(x=>x>1));assert.ok(Math.abs(sync[0].direction[0]-native[0].direction[0])<1e-8);
 assert.ok(native[0].remaining<=1e-8);
});
