import test from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import palette from '../web/hair_pigment.json' with {type:'json'};
import {pigmentLinear,pigmentFingerprint,calibratedPigment,prepareHairPigment} from '../web/portrait_hair.js';

test('Linear source palette preserves accessory and source bytes',async()=>{
  const attr=new T.Uint8BufferAttribute([87,60,29,255,10,20,30,255],4,true);
  const original=pigmentLinear(attr),before=original.slice();
  const digest=await pigmentFingerprint(original);
  const dye=calibratedPigment(original,palette.density,[[1,2]]);
  assert.deepEqual(original,before);
  assert.ok(dye[0]>original[0]&&dye[1]>original[1]&&dye[2]>original[2]);
  assert.deepEqual(dye.slice(3),original.slice(3));
  const mat=new T.MeshStandardMaterial({vertexColors:true}),g=new T.BufferGeometry();
  g.setAttribute('color',attr);const mesh=new T.Mesh(g,mat),root=new T.Group();root.add(mesh);
  // Test-enroll only this neutral source field in the shared profile.
  palette.materials[digest]={system:'HairCommon',accessories:[[1,2]]};
  try{
    await prepareHairPigment(root,[{k:'HairCommon',o:mesh}]);
    assert.deepEqual(g.attributes.color.array,attr.array);
    assert.deepEqual(g.attributes.roomHairPigment.array,dye);
    const shader={vertexShader:'#include <common>\n#include <color_vertex>',fragmentShader:''};
    mat.onBeforeCompile(shader);
    assert.match(shader.vertexShader,/attribute vec3 roomHairPigment/);
    assert.match(shader.vertexShader,/vColor.rgb=roomHairPigment/);
    const other=new T.Mesh(g.clone(),new T.MeshStandardMaterial({vertexColors:true}));
    other.geometry.deleteAttribute('roomHairPigment');
    await prepareHairPigment(new T.Group(),[{k:'HairLoose',o:other}]);
    assert.equal(other.geometry.attributes.roomHairPigment,undefined);
    await prepareHairPigment(new T.Group(),[{k:'HairCommon',o:other}],null);
    assert.equal(other.geometry.attributes.roomHairPigment,undefined,'frozen pre-v3 source remains original');
  }finally{delete palette.materials[digest]}
});
