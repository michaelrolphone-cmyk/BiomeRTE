import test from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {preparePortraitHair,measureHair} from '../web/portrait_hair.js';

test('Drape follows the visible solved lengths relative to the turning shoulders',()=>{
  const Chest=new T.Group(),UpperArmL=new T.Bone(),UpperArmR=new T.Bone();
  UpperArmL.position.set(.12,.2,0);UpperArmR.position.set(-.12,.2,0);
  Chest.add(UpperArmL,UpperArmR);
  const joints={Chest,UpperArmL,UpperArmR};
  const make=(k,xyz)=>{
    const o=new T.Mesh(new T.BufferGeometry());
    o.geometry.setAttribute('position',new T.Float32BufferAttribute(xyz,3));
    Chest.add(o);
    return {k,o};
  };
  const braid=make('HairBraid',[.08,.1,.07,.09,.09,.08,-.10,.39,-.13]);
  const loose=make('HairLoose',[.1,.1,.1,-.09,.13,.07,.06,.12,-.1,-.04,.05,-.11]);
  const read=style=>measureHair([braid,loose],joints,style);
  loose.o.visible=false;
  Chest.position.set(1.2,1,-.8);Chest.rotation.set(.5,2.9,-.18);
  Chest.updateMatrixWorld(true);
  assert.deepEqual(read('HairBraid'),{style:'HairBraid',leftFront:100,rightFront:0,leftBack:0,rightBack:0});
  assert.equal(read('HairLoose'),null);
  braid.o.geometry.attributes.position.setXYZ(1,-.06,.1,-.1);
  assert.deepEqual(read('HairBraid'),{style:'HairBraid',leftFront:50,rightFront:0,leftBack:0,rightBack:50});
  braid.o.visible=false;loose.o.visible=true;
  assert.deepEqual(read('HairLoose'),{style:'HairLoose',leftFront:25,rightFront:25,leftBack:25,rightBack:25});
  loose.o.geometry.attributes.position.setY(1,.42);
  const {style,...distribution}=read('HairLoose');
  assert.equal(Object.values(distribution).reduce((a,b)=>a+b,0),100);
  assert.equal(distribution.rightFront,0);
  UpperArmR.matrixWorld.elements[13]=NaN;
  assert.equal(read('HairLoose'),null);
  loose.o.position.y=.8;
  Chest.updateMatrixWorld(true);
  assert.equal(read('HairLoose'),null);
  assert.equal(measureHair([loose],{},'HairLoose'),null);
});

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
