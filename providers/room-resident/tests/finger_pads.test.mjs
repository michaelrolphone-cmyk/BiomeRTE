import test from 'node:test';
import assert from 'node:assert/strict';
import {Bone,BufferGeometry,Float32BufferAttribute,Group,Skeleton,SkinnedMesh,
        Uint16BufferAttribute,Vector3} from 'three';
import {createFingerPads} from '../finger_pads.js';

const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-5,`${a} differs from ${b}`);
function setup(){
  const model=new Group(),root=new Group();
  model.add(root);
  root.matrixAutoUpdate=false;
  const list=[];
  for(const side of ['L','R']){
    const labels=[],xyz=[];
    for(const [i,name] of ['Palm','Finger0','Finger1','Finger2','Finger3','Thumb'].entries()){
      const x=(side==='L'?1:-1)*i;
      // Two rings. Only the distal one should enter the contact sample.
      for(const y of [0,5])xyz.push(x-.5,y,0,x+.5,y,0,x,y,-.5,x,y,.5);
      labels.push([name+'.'+side,0,8]);
    }
    const g=new BufferGeometry(),count=xyz.length/3;
    g.setAttribute('position',new Float32BufferAttribute(xyz,3));
    g.setAttribute('skinIndex',new Uint16BufferAttribute(new Uint16Array(count*4),4));
    g.setAttribute('skinWeight',new Float32BufferAttribute(
      Float32Array.from({length:count*4},(_,i)=>i%4===0?1:0),4));
    const o=new SkinnedMesh(g),wrist=new Bone();
    o.add(wrist);
    o.bind(new Skeleton([wrist]));
    model.add(o);
    list.push({id:'Surface_Hand'+side+'|0',o,labels,source:xyz,wrist});
  }
  model.updateMatrixWorld(true);
  return {model,root,list,sample:createFingerPads({root},{list})};
}

test('Every digit tracks the edited skin and the wrist independently of the room transform',()=>{
  const {model,root,list,sample}=setup();
  const rest=sample();
  assert.equal(rest.length,10);
  assert.equal(new Set(rest.map(p=>p.id)).size,10);
  assert.equal(rest.some(p=>p.id.startsWith('Palm')),false);
  const {o,wrist}=list[1];
  for(let i=8;i<12;i++)o.geometry.attributes.position.setZ(i,o.geometry.attributes.position.getZ(i)+2);
  wrist.position.set(0,3,0);
  model.position.set(40,0,-15);
  model.rotation.y=.46;
  model.updateMatrixWorld(true);
  // Sample before the next scene update, just as facial.apply does.
  root.matrix.makeRotationY(.6).scale(new Vector3(.25,.25,.25)).setPosition(1,2,3);
  const now=sample(),inv=root.matrix.clone().invert();
  for(const {id,x,y,z,radius} of now){
    const p=rest.find(v=>v.id===id);
    const expected=new Vector3(p.x,id.endsWith('.R')?3:0,id==='Finger0.R'?2:0).applyMatrix4(inv);
    near(x,expected.x);near(y,expected.y);near(z,expected.z);near(radius,2);
  }
  assert.deepEqual(sample(),now);
});

test('Hidden hands release independently, missing geometry yields no synthetic contact',()=>{
  const {list,sample}=setup();
  list[0].o.visible=false;
  assert.deepEqual(sample().map(p=>p.id),['Finger0.R','Finger1.R','Finger2.R','Finger3.R','Thumb.R']);
  list[1].o.visible=false;
  assert.deepEqual(sample(),[]);
  list[0].o.visible=true;
  assert.equal(sample().length,5);
  assert.deepEqual(createFingerPads(null,null)(),[]);
  assert.deepEqual(createFingerPads({root:new Group()},{},[])(),[]);
});
