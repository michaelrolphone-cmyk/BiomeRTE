import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';

test('real enrolled model uses authored body material and no generated lace', {skip:!process.env.PORTRAIT_PACK},async()=>{
  const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
  const foundation=gltf.scene.getObjectByName('Foundation');
  assert.ok(foundation?.geometry?.attributes?.color);
  const material=foundation.material;
  const indices=Array.from(foundation.geometry.index.array);
  const body=buildBody(new Scene());
  await body.loadPortrait(gltf,physics,kit);
  assert.equal(foundation.material,material);
  assert.deepEqual(Array.from(foundation.geometry.index.array),indices);
  assert.equal(foundation.geometry.attributes.edgeSample,foundation.geometry.attributes.color);
  const overlays=[];gltf.scene.traverse(o=>{if(o.userData.system==='Lace')overlays.push(o);});
  assert.equal(overlays.length,0);
  assert.ok(foundation.geometry.attributes.position.array.every(Number.isFinite));
  assert.ok(foundation.geometry.userData.sourceTriangles.every((v,i)=>v===i));
});
