import test from 'node:test';
import assert from 'node:assert/strict';
import {panel} from '../web/textile_mesh.js';
import {constraints,invalidate} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';
import {fineHistoryPacket,HEADER_BYTES} from '../web/textile_device_solver.js';

test('warm fine packets retain only the material count of the exact dense chart',()=>{
 const dense=panel({id:'fine',material:PRESETS.cotton,width:.06,length:.06,pitch:.02,center:[0,.5,0]});
 const rows=dense.p.map((p,dense)=>({dense,f:[0,1,2],weights:[1,0,0],detail:[0,0,0]}));
 const fine={dense,rows,initial:new Float64Array(dense.faces.length*3)};
 const packet=(mode)=>fineHistoryPacket(0,fine,mode,3,0,[1,2]);
 const count=p=>new DataView(p.buffer,p.byteOffset).getUint32(20,true);
 const topology=packet(1),shell=constraints(dense);
 assert.equal(count(topology),1);
 const original=shell.tris.map;
 shell.tris.map=()=>assert.fail('repeated full material table');
 try{
   const unchanged=packet(2);
   assert.equal(count(unchanged),1);
   assert.equal(unchanged.length,HEADER_BYTES+5*4);
   fine.initial[0]=-0;
   fine.initial[1]=.003;
   const changed=packet(3);
   assert.equal(count(changed),1);
   assert.deepEqual(changed.subarray(unchanged.length),new Uint8Array(fine.initial.buffer));
 }finally{shell.tris.map=original;}
 dense.faceCharts=new Map(dense.faces.map((face,i)=>[face,{
   panel:'cut',uv:face.map(k=>dense.uv[k]),material:i?PRESETS.cotton:PRESETS.jersey}]));
 invalidate(dense);
 assert.notEqual(constraints(dense),shell);
 assert.equal(count(packet(3)),2);
 assert.equal(count(packet(1)),2);
 assert.equal(count(packet(2)),2);
});
