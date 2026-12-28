import assert from 'node:assert/strict';
import {test} from 'node:test';
import {worker} from './textile-batch-worker.mjs';
import {assemblePattern} from '../web/sewn-pattern.js';
import {RemoteTextileDriver} from '../web/textile_remote_client.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth,constraints} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
function draft(){
 const panel=(id,x,material)=>({id,material,p:[[x,.5,0],[x+.02,.5,0],[x,.5,.02],[x+.02,.5,.02]],
   uv:[[0,0],[.02,0],[0,.02],[.02,.02]],faces:[[0,1,2],[1,3,2]]});
 const m=assemblePattern({panels:[panel('a',0,'cotton'),panel('b',.02,'wardrobe')],
   seams:[{name:'side',a:['a',[1,3]],b:['b',[0,2]],foldAngle:0}]},'joined',PRESETS.cotton);
 m.p[0].y+=.0001;
 softContacts([m],constraints,1/240,null,{},null,true);
 return m;
}
test('session preserves UV charts, layer identities and crease across two batches',async()=>{
 const a=draft(),b=draft(),w=worker(),driver=new RemoteTextileDriver(w.request,()=>{});
 const owner={roomRevision:'r',physicalEpoch:'e',actionId:'a',physicalElapsed:0};
 const plan=Array.from({length:2},()=>({shapes:[],handles:[],options:{dt:1/240}}));
 try{
   for(let j=0;j<2;j++){
     const batch=await driver.proposeBatch([a],plan,[],owner,0);
     assert.ok(batch);
     for(let i=0;i<2;i++){
       const expected=stepCloth([b],[],[],[],{dt:1/240});
       assert.deepEqual(batch.apply(i),expected);
       assert.deepEqual(a.p,b.p);assert.deepEqual(a.prev,b.prev);
       assert.deepEqual(a.relaxedStrain,b.relaxedStrain);
     }
   }
   assert.equal(w.calls.filter(k=>k==='init').length,1);
   assert.equal(w.calls.filter(k=>k==='batch').length,2);
   assert.equal(w.calls.filter(k=>k==='batchCommit').length,2);
   const {rows,layers,creases}=w.payloads[0].asset.meshes[0].sewnChart;
   assert.equal(rows.length,4);assert.equal(layers.length,2);assert.equal(creases.length,1);
 }finally{driver.invalidate();w.close();}
});
