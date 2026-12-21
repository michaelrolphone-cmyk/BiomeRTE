import {test} from 'node:test';
import assert from 'node:assert/strict';
import {BufferAttribute,BufferGeometry,MeshStandardMaterial,Color} from 'three';
import {bindNose} from '../nose.js';
import {bindSkin,bindReplaySkin} from '../skin.js';
import {bindEyes} from '../eyes.js';

function part(n){
  const g=new BufferGeometry(),pos=new BufferAttribute(new Float32Array(n*3),3);
  g.setAttribute('position',pos);
  g.setAttribute('color',new BufferAttribute(new Float32Array(n*3),3));
  g.setIndex([]);
  return {g,pos,mat:new MeshStandardMaterial(),m:{mv:pos.array.slice()}};
}

test('Local rest fit only applies once and rejects malformed data before writing',()=>{
  const s=part(13882),face={objects:[s]},v=s.m.mv;
  v.set([1,607,36,20,607,36,1,594,36,1,618,14]);
  const rest=v.slice();
  assert.throws(()=>bindNose(face,[[1,607,36,0,NaN,1]]));
  assert.deepEqual(v,rest);
  const field=[[1,607,36,.1,-.2,.3]];
  bindNose(face,field);
  assert.ok(v[2]>36.29);
  assert.deepEqual(v.slice(3),rest.slice(3));
  assert.deepEqual(s.pos.array,v);
  const version=s.pos.version;
  bindNose(face,field);
  assert.equal(s.pos.version,version);
});

test('Complexion matches the bare face, isolates shared bytes and leaves cloth and metal alone',()=>{
  const skin=part(1),head={};
  skin.m.spec=.15;skin.o={parent:head};skin.mat.roughness=.58;
  skin.mat.map={image:{width:256,height:256,getContext:()=>({
    getImageData:()=>({data:[220,180,161,255]})
  })}};
  const bytes=new Uint8Array([154,73,41]);
  const panels=['Arms|0','Arms_ArmR|0','Arms_solid|0','Top|0'].map(id=>{
    const geometry=part(1).g;
    geometry.setAttribute('color',new BufferAttribute(bytes,3,true));
    return {id,o:{geometry,material:new MeshStandardMaterial({vertexColors:true})}};
  });
  const actor={objects:[skin]};
  bindSkin(actor,null,panels);
  const rgb=i=>panels[i].o.geometry.attributes.color.array;
  const target=new Color(0xdcb4a1);
  assert.deepEqual([...rgb(0)],target.toArray().map(x=>Math.round(x*255)));
  assert.deepEqual(rgb(0),rgb(1));
  assert.notEqual(rgb(0),rgb(1));
  assert.equal(rgb(2),bytes);assert.equal(rgb(3),bytes);
  assert.deepEqual([...bytes],[154,73,41]);
  const once=rgb(0).slice();
  bindSkin(actor,null,panels);
  assert.deepEqual(rgb(0),once);
  const hand=new MeshStandardMaterial();
  assert.ok(bindReplaySkin(head,hand).equals(target));
  assert.equal(hand.roughness,skin.mat.roughness);
});

test('Lash roots and liner follow independent lid closure and recover on release',()=>{
  const objects=[part(1)];
  for(const side of ['R','L']){
    const globe=part(3),upper=part(132),lower=part(132);
    globe.m.side=side;
    for(let i=0;i<33;i++){
      upper.pos.setXYZ(i,i*.4,4,.02*i);
      lower.pos.setXYZ(i,i*.4,0,.02*i);
    }
    objects.push(globe,upper,part(132),part(64*20),lower,part(30*20));
  }
  const run=bindEyes({objects});run();
  const [, ,upper,liner,fringe]=objects;
  const open=fringe.pos.array.slice(),left=objects[10].pos.array.slice();
  function pose(h){
    for(let i=0;i<33;i++)upper.pos.setY(i,h);
    upper.pos.needsUpdate=true;run();
    for(const part of objects)assert.ok(part.pos.array.every(Number.isFinite));
    assert.deepEqual(objects[10].pos.array,left);
    assert.ok(Math.abs(fringe.pos.getY(0)-h-.092)<.001);
    assert.ok(Math.abs(liner.pos.getY(16)-h)<.4);
  }
  pose(0);assert.ok(fringe.pos.getY(16)<0);
  pose(1.8);pose(4);assert.deepEqual(fringe.pos.array,open);
});
