import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3,Quaternion} from 'three';
import {encodePhysicalBinary,decodePhysicalBinary,encodePhysicalValue} from '../web/host_checkpoint.js';
test('binary physical codec preserves exact arrays, maps, undefined and signed zero',async()=>{
 const source={points:[new Vector3(-0,.2,.9),new Vector3(.7,.8,.9)],bins:new Float64Array([-0,1/7]),set:new Set([4,9]),map:new Map([[2,new Quaternion(.1,.2,.3,.4)]]),u:undefined};
 const blob=encodePhysicalBinary(source),bytes=await blob.arrayBuffer();
 assert.deepEqual(encodePhysicalValue(decodePhysicalBinary(bytes)),encodePhysicalValue(source));
 const bad=new Uint8Array(bytes.slice(0));bad[0]=0;assert.throws(()=>decodePhysicalBinary(bad));
 assert.throws(()=>decodePhysicalBinary(bytes.slice(0,-1)));
});

import {createHash} from 'node:crypto';
import {encodePhysicalDelta,physicalDeltaBase} from '../web/host_checkpoint.js';
test('independent sparse delta preserves unchanged, sparse, raw and changed-shape arrays and nested map data',async()=>{
 const stable=new Float64Array(2048),changed=new Uint8Array(4096),raw=new Uint8Array(512);
 stable[15]=-0;changed[99]=155;raw.fill(2);
 const a={stable,changed,raw,shape:new Uint8Array(7),map:new Map([['signed',new Int16Array([1,-2,3])]])};
 const first=await encodePhysicalBinary(a).arrayBuffer(),digest=createHash('sha256').update(new Uint8Array(first)).digest('hex'),base=physicalDeltaBase(digest,first);
 const b={...a,changed:changed.slice(),raw:new Uint8Array(512).fill(9),shape:new Uint8Array(9)};
 b.changed[21]=200;b.changed[4095]=1;
 const out=encodePhysicalDelta(b,base);assert.ok(out.delta);assert.ok(out.blob.size<encodePhysicalBinary(b).size/2);
 const bytes=await out.blob.arrayBuffer();assert.deepEqual(decodePhysicalBinary(bytes,base),b);
 const c={...b,changed:b.changed.slice()};c.changed[500]=88;
 assert.deepEqual(decodePhysicalBinary(await encodePhysicalDelta(c,base).blob.arrayBuffer(),base),c);
 assert.throws(()=>decodePhysicalBinary(bytes));assert.throws(()=>decodePhysicalBinary(bytes,{...base,digest:'0'.repeat(64)}));
 assert.throws(()=>decodePhysicalBinary(new Uint8Array(bytes).subarray(0,bytes.byteLength-1),base));
});
