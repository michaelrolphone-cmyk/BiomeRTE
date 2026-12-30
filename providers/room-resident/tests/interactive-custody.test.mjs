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

test('exact native Float32 skin and previous endpoint reconstruction retains every authored address and negative zero',()=>{
 const unit=.0024,addresses=new Uint32Array([3,7]),B=new Float32Array(12*8),prev=new Float32Array([-0,1/3,.4,.8,1,2]);
 B[36]=-0;B[37]=.2;B[38]=.5;B[84]=.8;B[85]=1;B[86]=2;
 const anchor=interactivePatternAnchor({signature:'x',addresses,skinOrder:null,entries:[]});
 const patch={format:'wardrobe-interactive-pattern/1',signature:'x',skinNativeUnitM:unit,skinPreviousF32:prev,skinPreviousUnitM:unit,priorAddressOrder:'anchor',entries:[]};
 const r=mergeInteractivePattern(cycle(anchor),cycle(patch),{skin:{B}});
 const expected=Array.from(addresses,key=>new Vector3(B[12*key]*unit,B[12*key+1]*unit,B[12*key+2]*unit));
 assert.deepEqual(r.positions,expected);assert.deepEqual(r.previous,[new Vector3(prev[0]*unit,prev[1]*unit,prev[2]*unit),new Vector3(prev[3]*unit,prev[4]*unit,prev[5]*unit)]);
 assert.deepEqual([...r.prior.keys()],[3,7]);assert.ok(Object.is(r.prior.get(3).x,-0));assert.notEqual(r.prior.get(3),r.positions[0]);
 assert.throws(()=>mergeInteractivePattern(anchor,patch));assert.throws(()=>mergeInteractivePattern(anchor,patch,{skin:{B:new Float32Array(4)}}));
 assert.throws(()=>mergeInteractivePattern(anchor,{...patch,skinPreviousF32:new Float32Array(1)},{skin:{B}}));
});
