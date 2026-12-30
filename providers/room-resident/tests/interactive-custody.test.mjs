import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {encodePhysicalValue,decodePhysicalValue,interactivePatternAnchor,mergeInteractivePattern,encodePhysicalBinary,decodePhysicalBinary} from '../web/host_checkpoint.js';
const cycle=x=>decodePhysicalValue(JSON.parse(JSON.stringify(encodePhysicalValue(x))));
test('interactive anchor carries immutable dense and source-address identity, patch restores ordered precise samples',()=>{
 const a=interactivePatternAnchor({signature:'x',addresses:new Uint32Array([3,7]),skinOrder:null,entries:[{slot:'top',draft:{layout:'original'},adaptive:{format:'sewn-adaptive/1',binding:{id:4},fine:{mesh:{}}}}]});
 const patch={format:'wardrobe-interactive-pattern/1',signature:'x',positions:[new Vector3(-0,.2,.5),new Vector3(.8,1,2)],priorAddresses:new Uint32Array([7,3]),entries:[{physical:{values:{p:[new Vector3(.03,.04,.05)]}},adaptive:{lod:{spacing:.12}}}]};
 const r=mergeInteractivePattern(cycle(a),cycle(patch));
 assert.deepEqual([...r.prior.keys()],[7,3]);assert.ok(Object.is(r.prior.get(3).x,-0));assert.equal(r.entries[0].draft.layout,'original');assert.equal(r.entries[0].adaptive.binding.id,4);
 assert.equal(r.entries[0].physical.values.p[0].z,.05);assert.equal(r.entries[0].adaptive.lod.spacing,.12);
 assert.throws(()=>mergeInteractivePattern(a,{...patch,signature:'other'}));
 assert.throws(()=>mergeInteractivePattern(a,{...patch,priorAddresses:new Uint32Array([3,3])}));
});

test('actual fitted unbound material retains immutable topology/order with exact dynamic patch',()=>{
 const topology={id:'material',faces:[[0,1,2]],uv:[[0,0],[.1,0],[0,.1]]},order={triangles:new Uint32Array([0])};
 const a=interactivePatternAnchor({signature:'x',addresses:new Uint32Array([3]),skinOrder:null,entries:[{slot:'top',draft:{layout:'original'},adaptive:{format:'sewn-adaptive/1',binding:null,fine:null},physical:{topology,order}}]});
 const patch={format:'wardrobe-interactive-pattern/1',signature:'x',positions:[new Vector3(-0,.2,.5)],priorAddresses:new Uint32Array([3]),entries:[{physical:{values:{p:[new Vector3(.03,.04,.05)],prev:[new Vector3(.01,.02,.03)]}},adaptive:{lod:undefined}}]};
 const merged=mergeInteractivePattern(cycle(a),cycle(patch));
 assert.deepEqual(merged.entries[0].physical.topology,topology);assert.deepEqual(merged.entries[0].physical.order,order);
 assert.equal(merged.entries[0].adaptive.binding,null);assert.equal(merged.entries[0].adaptive.fine,null);
 assert.equal(Object.hasOwn(merged.entries[0].adaptive,'lod'),false);
 assert.equal(merged.entries[0].physical.values.p[0].z,.05);
 assert.throws(()=>mergeInteractivePattern(a,{...patch,entries:[{...patch.entries[0],physical:{...patch.entries[0].physical,topology:{id:'wrong'}}}]}),/Fitted material topology/);
});

test('binary representation preserves ordinary numeric Arrays and all exact Float64 bits',async()=>{
 const values=Array.from({length:4096},(_,i)=>Math.sin(i)*.00012345678901234567);values[0]=-0;values[1]=Number.MIN_VALUE;values[2]=Number.MAX_VALUE;
 const x={values,small:[1,2,-0],typed:Float64Array.from(values)};
 const blob=encodePhysicalBinary(x),bytes=new Uint8Array(await blob.arrayBuffer()),restored=decodePhysicalBinary(bytes);
 assert.ok(Array.isArray(restored.values));assert.ok(restored.values.every((v,i)=>Object.is(v,values[i])));
 assert.ok(restored.typed instanceof Float64Array);assert.ok(restored.typed.every((v,i)=>Object.is(v,values[i])));
 assert.ok(Object.is(restored.small[2],-0));assert.ok(blob.size<JSON.stringify(encodePhysicalValue(x)).length);
});
test('world-coupled topology and order retained once, dynamic arrays reconstructed exactly',()=>{
 const mesh={topology:{id:'world',faces:[[0,1,2]],charts:[[0,'panel',[[0,0],[1,0],[0,1]]]]},order:null};
 const anchor=interactivePatternAnchor({signature:'x',addresses:new Uint32Array([3]),skinOrder:null,entries:[{slot:'top',draft:{},adaptive:{format:'sewn-adaptive/1',binding:null,fine:null},physical:{topology:{id:'local'},order:null},world:{mesh}}]});
 const body={values:{p:[new Vector3(.01,.02,.03)]}},world={frame:3,mesh:{values:{p:[new Vector3(.4,.3,.2)]},inverse:[2,3]}};
 const patch={format:'wardrobe-interactive-pattern/1',signature:'x',positions:[new Vector3(1,2,3)],priorAddressOrder:'anchor',entries:[{physical:body,adaptive:{},world}]};
 const row=mergeInteractivePattern(cycle(anchor),cycle(patch));assert.deepEqual(row.entries[0].world,{...world,mesh:{...mesh,...world.mesh}});
 assert.throws(()=>mergeInteractivePattern(anchor,{...patch,entries:[{...patch.entries[0],world:{...world,mesh:{...world.mesh,topology:{id:'other'}}}}]}),/World material topology/);
 assert.throws(()=>mergeInteractivePattern(anchor,{...patch,entries:[{...patch.entries[0],world:null}]}),/Missing retained world/);
});
