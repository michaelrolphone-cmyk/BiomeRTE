import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';import {contactAwareAssemblyProposal} from '../web/textile_initial_placement.js';
const V=(...a)=>new Vector3(...a);
test('local construction retains exact shared seam and verifies nonlinear rejection before an accepted increment',()=>{
 const a={p:[V(0,0,0)]},b={p:[V(0,0,0)]},shells=[{m:a},{m:b}],links=[{a:{m:a,f:[0],w:[1]},b:{m:b,f:[0],w:[1]},h:{boundaryJoin:true,slack:0}}];
 const metric=()=>({mass:Float64Array.from([1,1,1,1,1,1]),diag:Float64Array.from([1,1,1,1,1,1]),gradient:new Float64Array(6),terms:[]});
 let n=0;const query=nodes=>{assert.deepEqual(nodes[0].toArray(),nodes[1].toArray());n++;const depth=Math.max(0,.1-nodes[0].x),swept=nodes[0].x>.09&&nodes[0].x<.099?1:0;return {rows:depth?[{depth,gradient:new Map([[0,V(1,0,0)]])}]:[],priority:0,selfProper:0,swept,feasible:!depth&&!swept};};
 const r=contactAwareAssemblyProposal(shells,links,metric,query);assert.ok(r.accepted);assert.equal(a.p[0].x,.1);assert.equal(b.p[0].x,.1);assert.ok(n>1);
});
test('failed actual swept proposal restores original geometry instead of accepting a hidden crossing',()=>{
 const a={p:[V(0,0,0)]},shells=[{m:a}],metric=()=>({mass:Float64Array.from([1,1,1]),diag:Float64Array.from([1,1,1]),gradient:new Float64Array(3),terms:[]});
 const query=nodes=>({rows:[{depth:.1,gradient:new Map([[0,V(1,0,0)]])}],priority:0,selfProper:0,swept:nodes[0].x>0?1:0,feasible:false});
 const r=contactAwareAssemblyProposal(shells,[],metric,query);assert.equal(r.accepted,false);assert.deepEqual(a.p[0].toArray(),[0,0,0]);
});
test('distributed correction below per-coordinate tolerance still satisfies the actual contact residual',()=>{
 const a={p:[V(0,0,0),V(0,0,0)]},shells=[{m:a}],metric=()=>({mass:Float64Array.from({length:6},()=>1),diag:Float64Array.from({length:6},()=>1),gradient:new Float64Array(6),terms:[]});
 const query=nodes=>{const depth=Math.max(0,1.5e-8-nodes[0].x-nodes[1].x);return {rows:depth?[{depth,gradient:new Map([[0,V(1,0,0)],[1,V(1,0,0)]])}]:[],priority:0,selfProper:0,swept:0,feasible:depth<=1e-8};};
 const r=contactAwareAssemblyProposal(shells,[],metric,query);assert.equal(r.accepted,true);assert.ok(a.p[0].x>0&&a.p[0].x<1e-8);assert.ok(a.p[1].x>0&&a.p[1].x<1e-8);
});
