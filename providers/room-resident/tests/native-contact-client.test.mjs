import {test} from 'node:test';
import assert from 'node:assert/strict';
import {contactPacket,contactReceipt,nativeContactSolver} from '../web/native_contact_client.js';
test('native contact packet is exact canonical lower-triangle and numeric receipt is validated',async()=>{
 const A=[new Map([[1,-1],[0,2]]),new Map([[1,2],[0,-1]])],rhs=[1,0],packet=new DataView(contactPacket(A,rhs));
 assert.equal(packet.getUint32(0,true),2);assert.equal(packet.getUint32(4,true),3);
 assert.deepEqual([packet.getInt32(8,true),packet.getInt32(12,true),packet.getFloat64(16,true)],[0,0,2]);
 assert.deepEqual([packet.getInt32(24,true),packet.getInt32(28,true),packet.getFloat64(32,true)],[1,0,-1]);
 const response=new ArrayBuffer(64),data=new DataView(response);data.setUint32(0,2,true);data.setFloat64(48,2/3,true);data.setFloat64(56,1/3,true);
 assert.deepEqual([...contactReceipt(response,2).solution],[2/3,1/3]);
 const evidence=[];const solver=nativeContactSolver(async()=>new Response(response),e=>evidence.push(e));assert.deepEqual([...(await solver(A,rhs)).solution],[2/3,1/3]);
 assert.equal(evidence[0].bytes,72);assert.ok(evidence[0].totalMs>=evidence[0].packingMs);
 assert.equal(await nativeContactSolver(async()=>new Response('',{status:503}))(A,rhs),null);
 const failed=new ArrayBuffer(48),bad=new DataView(failed);bad.setUint32(0,2,true);bad.setInt32(4,-1,true);
 await assert.rejects(nativeContactSolver(async()=>new Response(failed))(A,rhs),/factorization failed/);
});

test('one matrix carries several exact RHS columns and validates every returned coordinate',async()=>{
 const A=[new Map([[0,2]]),new Map([[0,-1],[1,2]])],rhs={columns:[[1,0],[0,1]]},packet=new DataView(contactPacket(A,rhs));
 assert.equal(packet.getUint32(0,true),0x80000002);assert.equal(packet.getUint32(8,true),2);
 assert.equal(packet.byteLength,12+16*3+8*4);
 const response=new ArrayBuffer(48+32),data=new DataView(response);data.setUint32(0,2,true);data.setUint32(12,2,true);
 [2/3,1/3,1/3,2/3].forEach((v,i)=>data.setFloat64(48+8*i,v,true));
 const result=await nativeContactSolver(async()=>new Response(response))(A,rhs);
 assert.deepEqual(result.columns.map(x=>[...x]),[[2/3,1/3],[1/3,2/3]]);
 assert.throws(()=>contactReceipt(response,2),/Invalid/);
});
