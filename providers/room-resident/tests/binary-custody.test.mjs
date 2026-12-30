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
