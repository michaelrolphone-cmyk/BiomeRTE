import {test} from 'node:test';
import assert from 'node:assert/strict';
import {BufferGeometry,BufferAttribute,Mesh} from 'three';
import {createOralContact,padResponse,weld} from '../oral_contact.js';
import {jawPose} from '../jaw_motion.js';

const vertex=i=>({i,w:1,wing:0,cheek:0,band:1});
const samples=[0,3,6].map(vertex);
const neutral=new Float32Array([-4,0,0,4,0,0,17,0,0]);
const pad=(x,z)=>({x,y:0,z,radius:2});
function contact(pads){
  const p=neutral.slice();
  const hit=padResponse(p,samples,pads);
  return {hit,p};
}

test('Pad load grows locally, excludes rear or invalid probes and follows a second digit on release',()=>{
  const a=pad(-4,1),b=pad(4,.8);
  let last=0;
  for(let k=0;k<=20;k++){
    const {p}=contact([pad(-4,2-k*.075)]);
    assert.ok(-p[2]>=last);last=-p[2];
    assert.deepEqual(p.slice(3),neutral.slice(3));
  }
  const both=contact([a,b]);
  assert.deepEqual(both,contact([b,a]));
  assert.ok(both.p[2]<0&&both.p[5]<0);
  assert.equal(contact([b]).p[5],both.p[5]);
  assert.equal(contact([b]).p[2],0);
  for(const q of [[],[pad(4,3)],[pad(-4,-1)],[pad(4,NaN)], [null]]){
    const {p,hit}=contact(q);assert.ok(!hit);assert.deepEqual(p,neutral);
  }
});

test('Edge clearance and lining continuity survive asymmetric finger pressure',()=>{
  const before=Float32Array.from([-1,0,0,0,.1,0,1,0,0,0,-.1,0]);
  const p=before.slice(),m=new Float32Array(8*before.length);
  m.set(p);p[4]=-.35;p[10]=.21;p[5]=-.88;
  weld(p,m,before,{ring:[0,3,6,9],top:[0,3,6],bottom:[0,9,6]});
  assert.ok(p[4]-p[10]>.02);
  assert.deepEqual(p,m.slice(0,p.length));
  assert.ok(m[5+12]<m[5+4*12]&&m[5+4*12]<0);
  assert.ok(m.slice(6*12).every(x=>x===0));
});

test('Tongue advancement creates clearance at the lower arch and returns to the normal hinge',()=>{
  const profile={pivot:[0,10,0],angle:.32,slide:1.6,excursion:2,yaw:.06,incisorZ:30,clearance:.9};
  const pitch=t=>jawPose(profile,{jawOpen:.42,smileL:0,smileR:0,jawLeft:0,jawRight:0,lowerLip:0,tongueOut:t}).pitch;
  assert.ok(pitch(.45)>pitch(.21)&&pitch(.21)>pitch(0));
  assert.equal(pitch(1),pitch(0));
});

// A synthetic rim and tube keep the test independent of private model data.
function actor(){
  const alpha=i=>i*Math.PI/40;
  const ring=Array.from({length:80},(_,i)=>[-8.6*Math.cos(alpha(i)),2*Math.sin(alpha(i)),12]).flat();
  function part(name,vertices){
    const mv=Float32Array.from(vertices),g=new BufferGeometry(),pos=new BufferAttribute(mv.slice(),3);
    g.setAttribute('position',pos);g.setIndex([]);
    return {m:{name,mv,ind:[]},pos,g,o:new Mesh(g)};
  }
  const q=[];
  for(let a=0;a<49;a++)for(let b=0;b<44;b++){
    const t=b*Math.PI/22;
    q.push(3*Math.cos(t),1.5*Math.sin(t),2+12*a/48);
  }
  const skin=part('Face',ring),liner=part('Mouth lining',Array(8).fill(ring).flat());
  const tongue=part('Tongue',q),upper=part('Upper teeth',[0,2.1,8,1,2.1,9]);
  const lower=part('Lower teeth',[0,-2,7,1,-2,8]);
  const face={objects:[skin,liner,tongue,upper,lower],old:{}};
  const rig=createOralContact(face);
  function evaluate(v,pads){
    rig.restore();rig.apply(v,pads);
    for(const part of face.objects)assert.ok(part.pos.array.every(Number.isFinite));
    assert.deepEqual(liner.pos.array.slice(0,ring.length),skin.pos.array);
    return [skin,liner,tongue].map(x=>x.pos.array.slice());
  }
  return evaluate;
}

test('Tip lift, lateral bend, lip transfer and finger contact survive replay and release',()=>{
  const evaluate=actor(),base=evaluate({},[]);
  const lifted=evaluate({tongueUp:.9},[]);
  assert.ok(lifted[2].at(-2)>base[2].at(-2));
  assert.deepEqual(lifted[0],base[0]);
  const pressed={tongueOut:.7,tongueRight:.65},pad=[{x:0,y:2,z:13,radius:2}];
  const tongue=evaluate(pressed,[]);
  assert.ok(tongue[2].at(-3)<base[2].at(-3));
  assert.ok(tongue[0][181]<base[0][181]);
  const both=evaluate(pressed,pad);
  assert.ok(both[0][62]<tongue[0][62]);
  for(let j=0;j<3;j++)assert.deepEqual(evaluate(pressed,pad),both);
  assert.deepEqual(evaluate(pressed,[]),tongue);
  assert.deepEqual(evaluate({},0.1),base);
});

test('A moving tongue flattens and fans at the lips without dragging the root',()=>{
  const solve=actor();
  const at=(side,up)=>solve({tongueOut:.5,tongueLeft:Math.max(0,side),
    tongueRight:Math.max(0,-side),tongueUp:up},[])[2];
  const a=at(-.5,0),b=at(.5,0),high=at(-.5,.95);
  assert.deepEqual(a.slice(0,132),b.slice(0,132));
  assert.deepEqual(a.slice(0,132),high.slice(0,132));
  const ring=48*132;
  assert.ok(b[ring]-a[ring]>4);
  assert.ok(a[ring]-a[ring+66]>high[ring]-high[ring+66]);
  assert.ok(high[ring+34]>a[ring+34]);
  assert.deepEqual(at(-.5,0),a);
});
