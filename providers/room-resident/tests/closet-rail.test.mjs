import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Box3,Scene,Vector3} from 'three';
import {buildBedroom,closetPose,portrait} from '../web/bedroom.js';
import catalog from '../web/objects.json' with {type:'json'};

test('all 29 hangers fit behind the sliding door and clear their neighbours when selected',t=>{
  const context=new Proxy({},{get:()=>()=>({addColorStop(){}})});
  const previous=globalThis.document;
  globalThis.document={createElement:()=>({getContext:()=>context})};
  t.after(()=>{globalThis.document=previous});
  const room=buildBedroom(new Scene(),{domElement:{dataset:{lite:'true'}},shadowMap:{}});
  t.after(room.dispose);
  room.usePrivateWardrobe('Portrait');
  room.update({outfit:'Pink'});
  const slots=Object.entries(catalog).filter(([,o])=>o.outfit);
  assert.equal(slots.length,29);
  const resting=new Map();
  for(const [id,{outfit,look,center,size}] of slots){
    if(look)assert.deepEqual(portrait[outfit],look.colors.map(hex=>parseInt(hex.slice(1),16)));
    const bounds=new Box3().setFromObject(room.object(id),true);
    const slot=new Box3().setFromCenterAndSize(new Vector3(...center),new Vector3(...size));
    assert.ok(slot.expandByScalar(.002).containsBox(bounds),outfit+' must fit its physical slot');
    assert.ok(bounds.min.x>1.099&&bounds.max.x<1.96&&bounds.max.z< -1.83,outfit+' behind glass');
    for(const [other,box] of resting)assert.ok(!box.intersectsBox(bounds),outfit+' overlaps '+other);
    resting.set(outfit,bounds);
  }
  room.update({outfit:'Custom~HarborTankJeans~LagoonCropSkirt'});
  assert.equal(room.root.getObjectByName('Top of HarborTankJeans').visible,false);
  assert.equal(room.root.getObjectByName('Bottom of HarborTankJeans').visible,true);
  assert.equal(room.root.getObjectByName('Top of LagoonCropSkirt').visible,true);
  assert.equal(room.root.getObjectByName('Bottom of LagoonCropSkirt').visible,false);
  for(const [, {outfit:target}] of slots){
    const garment=room.root.getObjectByName('Outfit '+target);
    const outfit=target==='Pink'?'Blush':'Pink';
    for(const progress of [.38,.45,.48,.53]){
      room.update({closetOpen:true,action:'change',outfit,target,progress});
      assert.ok(garment.visible);
      const {x,y,z}=closetPose(target,progress);
      assert.ok(garment.getWorldPosition(new Vector3()).distanceTo(new Vector3(x,y,z))<1e-6);
      const moving=new Box3().setFromObject(garment,true);
      for(const [other,box] of resting)if(other!==target){
        assert.ok(!box.intersectsBox(moving),target+' catches '+other+' at '+progress);
      }
    }
    room.update({outfit:target});
    assert.equal(garment.visible,false,target+' left on rail while worn');
    assert.equal(room.root.getObjectByName('Outfit '+outfit).visible,true);
  }
});
