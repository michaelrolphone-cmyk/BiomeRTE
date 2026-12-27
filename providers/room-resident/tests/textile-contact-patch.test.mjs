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
