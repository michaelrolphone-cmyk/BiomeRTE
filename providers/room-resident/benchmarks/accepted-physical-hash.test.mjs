import test from 'node:test';import assert from 'node:assert/strict';
import {Vector3,Quaternion} from 'three';
import {encodePhysicalValue,decodePhysicalValue} from '../web/host_checkpoint.js';
import {hashPhysical} from './accepted-physical-hash.mjs';
test('exact checkpoint roundtrip, distinct order and float bits',()=>{
 const v={a:new Float64Array([0,-0,.1]),p:[new Vector3(1,2,3)],q:new Quaternion(),m:new Map([['z',1]]),s:new Set([1,2]),u:undefined};
 assert.equal(hashPhysical(v),hashPhysical(decodePhysicalValue(encodePhysicalValue(v))));
 assert.notEqual(hashPhysical(v.a),hashPhysical(new Float64Array([0,0,.1])));
 assert.notEqual(hashPhysical(v),hashPhysical({...v,s:new Set([2,1])}));
 assert.notEqual(hashPhysical({a:1,b:2}),hashPhysical({b:2,a:1}));
 assert.throws(()=>hashPhysical(new Float64Array([NaN])),/nonfinite typed array/);
});
test('large binary record digest avoids whole JSON stringify',()=>{
 const a=new Float64Array(2**23);a[123]=1.25;const v={a,pose:Array.from({length:20000},(_,i)=>new Vector3(i,2,3))};
 const h=hashPhysical(v);assert.equal(h,hashPhysical({...v}));a[123]=1.5;assert.notEqual(h,hashPhysical(v));
});
