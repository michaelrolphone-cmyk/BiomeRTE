import {test} from 'node:test';
import assert from 'node:assert/strict';
import {BufferAttribute,BufferGeometry,Group} from 'three';
import {bindDermis,headGravity} from '../dermis.js';

function mesh(){
  const mv=new Float32Array(468*3);
  const set=(i,x,y,z)=>mv.set([x,y,z],3*i);
  set(152,0,0,29);set(17,0,12,34);set(13,0,17,35);
  set(61,-10,16,30);set(291,10,16,30);set(33,-18,41,25);set(263,18,41,25);
  set(1,0,27,41);set(145,-12,39,27);set(10,0,60,31);
  set(205,-16,26,30);set(425,16,26,30);
  set(214,-18,15,26);set(434,18,15,26);
  set(172,-22,11,14);set(397,22,11,14);
  const g=new BufferGeometry(),pos=new BufferAttribute(mv.slice(),3);
  g.setAttribute('position',pos);
  g.setIndex([61,214,205,291,425,434,214,172,205,434,425,397]);
  return {m:{mv},g,pos};
}
const back={headGravity:[0,0,-1]};
const near=(x,y,margin=1e-5)=>assert.ok(Math.abs(x-y)<margin,`${x} vs ${y}`);

test('Use the current head rotation, independent of yaw, translation, scale and stale world pose',()=>{
  const root=new Group();
  root.position.set(1,2,3);
  root.rotation.set(-Math.PI/2,.78,0,'YXZ');
  root.scale.set(.0024,.0024,.0024);
  root.updateMatrix();
  const g=headGravity(root);
  near(g[0],0);near(g[1],0);near(g[2],-1);
  const override=headGravity(root,[0,-9.81,0]);
  assert.deepEqual(override,[0,-1,0]);
  root.rotation.set(0,.72,-Math.PI/2,'YXZ');
  root.updateMatrix();
  near(headGravity(root)[0],1);
  for(const invalid of [[0,0,0],[0,NaN,0],[1,2,Infinity],['1',0,0]]){
    assert.deepEqual(headGravity(root,invalid),[0,-1,0]);
  }
});

test('Supine tissue releases at the jaw and slides toward support while seams and features stay fixed',()=>{
  const skin=mesh(),rig=bindDermis(skin),p=skin.pos.array,v=skin.m.mv;
  rig.apply(back);
  for(const i of [205,425,214,434,172,397]){
    const j=3*i;
    assert.ok(p[j+1]>v[j+1]&&p[j+2]<v[j+2]);
    assert.ok(Math.hypot(...p.slice(j,j+3).map((x,k)=>x-v[j+k]))<1.5);
  }
  near(p[3*205],-p[3*425]);
  for(const i of [1,10,13,17,33,61,145,152,263,291]){
    assert.deepEqual(p.slice(3*i,3*i+3),v.slice(3*i,3*i+3));
  }
  assert.ok(skin.g.attributes.normal.array.every(Number.isFinite));
  const previous=skin.pos.version;
  rig.restore();rig.apply({});
  assert.deepEqual(p,v);
  assert.ok(skin.pos.version>previous);
  assert.equal(skin.g.boundingBox,null);
  assert.equal(skin.g.boundingSphere,null);
});

test('Live and replay paths are reversible after expression edits and arbitrary camera seeks',()=>{
  const skin=mesh(),root=new Group(),rig=bindDermis(skin,root);
  const p=skin.pos.array,i=205*3;
  p[i]+=.6;p[i+1]-=.7;p[214*3+1]-=1.1;
  const source=p.slice();
  rig.apply({});assert.deepEqual(p,source);
  root.rotation.x=-Math.PI/2;root.updateMatrix();rig.apply({});
  const live=p.slice();
  assert.notDeepEqual(live,source);
  for(const frame of [{headGravity:[1,0,0]},back,{headGravity:[-1,0,0]},back]){
    rig.restore();assert.deepEqual(p,source);rig.apply(frame);
    if(frame===back)assert.deepEqual(p,live);
    else assert.ok((p[i]-source[i])*frame.headGravity[0]>0);
  }
  rig.restore();rig.apply({...back,dermisStrength:.5});
  near(p[i],(live[i]+source[i])*.5);
  for(const state of [{...back,dermisStrength:-1},{...back,dermisStrength:0},{headGravity:[0,-1,.02]}]){
    rig.restore();rig.apply(state);assert.deepEqual(p,source);
  }
});

test('Tilt response is continuous and bounded across a full turn',()=>{
  const skin=mesh(),rig=bindDermis(skin),p=skin.pos.array;
  const k=3*214;
  let previous=p.slice(k,k+3);
  for(let step=0;step<=360;step++){
    const angle=step*Math.PI/180;
    rig.restore();rig.apply({headGravity:[0,-Math.cos(angle),-Math.sin(angle)],dermisStrength:15});
    for(let j=0;j<3;j++)assert.ok(Math.abs(p[k+j]-previous[j])<.08);
    previous=p.slice(k,k+3);
  }
  assert.deepEqual(p,skin.m.mv);
});
