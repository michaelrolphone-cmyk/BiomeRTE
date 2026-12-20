import test from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {preparePortraitHair} from '../web/portrait_hair.js';

test('Older kits and headless rigs keep their own setup',()=>{
  const model=new T.Group();
  const unexpected=()=>assert.fail('Unexpected hair replacement');
  assert.equal(preparePortraitHair({hairLight:unexpected},model,[],{root:new T.Group()}),undefined);
  assert.equal(preparePortraitHair({hairLight:unexpected,surfaceFibres:unexpected},model,[]),undefined);
  assert.equal(model.children.length,0);
});

test('Portrait strands follow the solved model frame and release their atlas on a cast swap',()=>{
  const scene=new T.Scene(),motion=new T.Group(),model=new T.Group(),root=new T.Group();
  const key=new T.DirectionalLight(0xffffff,2),sky=new T.HemisphereLight();
  key.name='window';key.position.set(-4,4,3);scene.add(key,sky,motion);
  model.add(root);
  const part={k:'HairCommon',o:new T.Mesh()},list=[part,{k:'Surface'}];
  const atlas=new T.DataTexture(),material=new T.ShaderMaterial({uniforms:{atlas24:{value:atlas}}});
  material.vertexShader='void main(){gl_Position=projectionMatrix*viewMatrix*vec4(position,1.);}';
  material.fragmentShader='void main(){\n#include <colorspace_fragment>\n}';
  let local,world,light,updates=0,disposed=0;
  atlas.addEventListener('dispose',()=>disposed++);
  const kit={
    hairLight(item,matrix,direction){
      assert.equal(item,part);
      assert.equal(item.col,part.o.material);
      world=matrix;light=direction;
    },
    surfaceFibres(items,container,matrix,direction){
      assert.equal(items,list);
      assert.equal(direction,light);
      local=matrix;
      container.add(new T.Mesh(new T.BufferGeometry(),material));
      return enabled=>{assert.equal(enabled,true);updates++};
    },
  };
  const refresh=preparePortraitHair(kit,model,list,{root});
  motion.add(model);
  motion.position.set(1,0,-2);motion.rotation.y=.7;
  root.position.set(.08,.15,.04);root.rotation.x=.18;
  scene.updateMatrixWorld(true);
  refresh();
  assert.ok(material.vertexShader.includes('modelViewMatrix'));
  assert.ok(world.value.equals(root.matrixWorld.clone().invert()));
  assert.ok(local.value.equals(root.matrix.clone().invert()));
  assert.ok(light.value.distanceTo(key.position.clone().transformDirection(world.value))<1e-8);
  const previous=world.value.clone(),tint=material.uniforms.roomHairTint;
  const lit=tint.value.r;
  motion.position.x+=.6;key.intensity=0;sky.intensity=.2;
  scene.updateMatrixWorld(true);
  refresh();
  assert.equal(updates,2);
  assert.ok(!world.value.equals(previous));
  assert.ok(local.value.equals(root.matrix.clone().invert()));
  assert.ok(tint.value.r<lit);
  material.dispose();
  assert.equal(disposed,1);
});
