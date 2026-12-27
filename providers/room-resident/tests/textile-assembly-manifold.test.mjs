import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';
import {assemblyManifold} from '../web/textile_assembly_manifold.js';
const V=(...a)=>new Vector3(...a);
test('exact matched material seam shares assembly displacement with unchanged quadratic objective',()=>{
 const a={p:[V(0,0,0)]},b={p:[V(0,0,0)]},shells=[{m:a},{m:b}],links=[{a:{m:a,f:[0],w:[1]},b:{m:b,f:[0],w:[1]},h:{boundaryJoin:true,slack:0}}],
 metric={mass:Float64Array.from([1,2,3,4,5,6]),diag:Float64Array.from([2,3,4,5,6,7]),gradient:Float64Array.from([1,2,3,4,5,6]),terms:[{idx:[0,3],G:[[1],[-1]],tangent:[[10]]},{idx:[1,4],G:[[2],[3]],tangent:[[2]]}]},rows=[{depth:.2,gradient:new Map([[0,V(1,2,3)],[1,V(-1,4,5)]])}];
 const q=assemblyManifold(shells,links,metric,rows);assert.equal(q.joins,1);assert.deepEqual(Array.from(q.metric.mass),[5,7,9]);assert.deepEqual(Array.from(q.expand([.2,.3,.4])),[.2,.3,.4,.2,.3,.4]);assert.deepEqual(q.rows[0].gradient.get(0).toArray(),[0,6,8]);assert.deepEqual(q.metric.terms[0].G,[[0]]);assert.deepEqual(q.metric.terms[1].G,[[5]]);assert.deepEqual(Array.from(q.metric.diag),[5,57,9]);
 links[0].h.boundaryJoin=false;assert.equal(assemblyManifold(shells,links,metric,rows).joins,0);
});
