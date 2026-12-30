import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {encodePhysicalValue,decodePhysicalValue,interactivePatternAnchor,mergeInteractivePattern} from '../web/host_checkpoint.js';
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
