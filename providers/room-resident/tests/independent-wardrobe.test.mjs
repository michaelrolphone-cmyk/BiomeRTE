import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {buildBody} from '../web/body.js';
import {loadRig} from '../train_movement.mjs';
import {expandWardrobe,outfitSlots} from '../web/garments.js';

test('compose from actual separable pieces without duplicating patterns or changing presets',()=>{
  const wardrobe={Pink:['Top','Band','Trousers'],Blush:['Pullover','Lime'],Short:['Top','Band','Shorts'],Swim:['Swim']};
  expandWardrobe(wardrobe);
  assert.deepEqual(wardrobe['Custom~Pink~Blush'],['Top','Lime']);
  assert.deepEqual(wardrobe['Custom~none~Pink'],['Band','Trousers']);
  assert.deepEqual(wardrobe['Custom~Blush~none'],['Pullover']);
  assert.deepEqual(wardrobe['Custom~none~none'],[]);
  assert.deepEqual(wardrobe.Swim,['Swim']);
  assert.deepEqual(outfitSlots('Custom~Blush~Short'),{top:'Blush',bottom:'Short',custom:true});
});

test('actual Portrait independently wears every top and bottom combination', {skip:!process.env.PORTRAIT_PACK},async()=>{
  const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
  const presets=new Set(Object.values(kit.wardrobe).flat());
  const body=buildBody(new T.Scene());let clock=1;
  await body.loadPortrait(gltf,physics,kit);
  const parts=kit.parts(gltf.scene);
  const step=outfit=>body.update({outfit,action:'wait',silk:true,posture:'standing'},clock+=1/30);
  const tops=['none','Pink','Blush','Berry','Stripe','Ivory'];
  const bottoms=['none','Pink','Blush','Berry','Stripe','Ivory','Short'];
  for(const top of tops)for(const bottom of bottoms){
    const key='Custom~'+top+'~'+bottom;
    step(key);
    const worn=new Set(parts.filter(p=>p.o.visible&&presets.has(p.k)).map(p=>p.k));
    assert.deepEqual(worn,new Set(kit.wardrobe[key]),key);
    for(const part of parts.filter(p=>p.o.visible&&presets.has(p.k))){
      assert.ok(part.o.geometry.attributes.position.array.every(Number.isFinite),key+' '+part.k+' finite positions');
      if(part.o.geometry.index)assert.ok(part.o.geometry.index.count>0,key+' '+part.k+' has triangles');
    }
  }
  step('Stripe');
  assert.deepEqual(new Set(parts.filter(p=>p.o.visible&&presets.has(p.k)).map(p=>p.k)),new Set(kit.wardrobe.Stripe));
});
