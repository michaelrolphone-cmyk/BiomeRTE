import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Box3,Scene,Vector3} from 'three';
import {buildBedroom} from '../web/bedroom.js';
import catalog from '../web/objects.json' with {type:'json'};
const fixture=(t,inventory,lite)=>{
 const previous=globalThis.document;
 const ctx=new Proxy({},{get:()=>()=>({addColorStop(){}})});
 globalThis.document={createElement:()=>({getContext:()=>ctx})};
 try{
  const room=buildBedroom(new Scene(),{domElement:{dataset:{lite:String(lite)}},shadowMap:{}},{inventory});
  t.after(room.dispose);return room;
 }finally{globalThis.document=previous}
};
const ids=Object.keys(catalog).filter(k=>catalog[k].inventoryVersion==='college-v1');
for(const lite of [true,false])test('all new props are independently rendered only in the new frozen scene ('+lite+')',t=>{
 const current=fixture(t,true,lite),prior=fixture(t,false,lite);
 assert.equal(ids.length,21);
 for(const id of ids){
  const mesh=current.object(id);
  assert.ok(mesh,id);
  assert.equal(mesh.userData.roomObject,id);
  assert.ok(!new Box3().setFromObject(mesh,true).isEmpty(),id);
  assert.ok(mesh.getWorldPosition(new Vector3()).distanceTo(new Vector3(...catalog[id].center))<1e-6,id);
  assert.ok(!prior.object(id),id+' must not appear in old capture');
 }
 assert.ok(current.object('brush'));
 assert.ok(prior.object('brush'));
});
