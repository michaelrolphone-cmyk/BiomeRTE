import {test} from 'node:test';
import assert from 'node:assert/strict';
import {BufferAttribute,BufferGeometry,MeshStandardMaterial} from 'three';
import {bindChin,chinDrive} from '../chin.js';

const shape={version:1,lift:1,curlLift:.9,taper:.11,flatten:.3,swing:1,bounce:.48,asymmetry:.34};
const peak={tongueOut:.48,tongueUp:.45,jawOpen:.22};
function fixture(){
  const g=new BufferGeometry(),mv=new Float32Array(3*468);
  function pt(i,x,y,z){mv.set([x,y,z],3*i)}
  pt(152,0,0,20);pt(17,0,12,25);
  pt(18,0,9,23);pt(199,0,4,24);
  pt(148,-6,1,19);pt(377,6,1,19);
  pt(133,4,38,20);pt(10,0,5,0);
  const pos=new BufferAttribute(mv.slice(),3);
  g.setAttribute('position',pos);
  g.setIndex([148,152,199,152,377,199]);
  return {m:{mv},g,pos,mat:new MeshStandardMaterial()};
}

test('The chin contracts on support, then releases for neutral or ordinary jaw motion',()=>{
  const skin=fixture(),chin=bindChin(skin,shape),src=skin.m.mv,output=skin.pos.array;
  const base=src.slice();
  for(const pose of [{},{jawOpen:.6,smileL:.85,smileR:.65},{tongueUp:.8},{tongueOut:NaN}]){
    chin.restore();chin.apply(pose);assert.deepEqual(output,base);
  }
  chin.restore();chin.apply(peak);
  assert.ok(output[3*152+1]>1&&output[3*152+1]<2);
  assert.ok(output[3*148]>-6&&output[3*377]<6);
  assert.ok(output[3*199+2]<24);
  for(const i of [10,17,133])assert.deepEqual(output.slice(i*3,i*3+3),base.slice(i*3,i*3+3));
  assert.deepEqual(src,base);
  const reference=output.slice();
  for(let i=0;i<5;i++){chin.restore();chin.apply(peak);assert.deepEqual(output,reference)}
  chin.restore();chin.apply({});assert.deepEqual(output,base);
  assert.ok(skin.g.getAttribute('normal').array.every(Number.isFinite));
});

test('A moving contact sample and the jaw translation survive restore and out-of-order seeks',()=>{
  const skin=fixture(),chin=bindChin(skin,shape);
  const p=skin.pos.array;
  p[3*17+1]+=.6;p[3*148+1]-=.37;p[3*152]-=.15;
  const previous=p.slice();
  for(const v of [peak,{...peak,jawRight:.8},{...peak,jawLeft:.14},peak]){
    chin.apply(v);assert.equal(p[3*17+1],previous[3*17+1]);
    chin.restore();assert.deepEqual(p,previous);
  }
});

test('Lift varies continuously with independent lip, curl, cheek and jaw controls',()=>{
  const drive=v=>chinDrive({...peak,...v},shape);
  assert.ok(drive({lowerLip:.8}).lift<drive({}).lift);
  assert.ok(drive({tongueLeft:.7}).lift<drive({}).lift);
  assert.equal(drive({tongueLeft:.7}).lift,drive({tongueRight:.7}).lift);
  assert.ok(drive({tongueUp:.06}).lift<drive({}).lift);
  assert.ok(drive({smileR:.8,smileL:.8}).tone<drive({}).tone);
  assert.equal(drive({jawLeft:.8}).swing,-drive({jawRight:.8}).swing);
  let last=0;
  for(let k=0;k<=200;k++){
    const {tone}=drive({tongueOut:k/200});
    assert.ok(Math.abs(tone-last)<.03);last=tone;
  }
});

test('The profile is optional and validates before touching any skin geometry',()=>{
  const skin=fixture();
  assert.equal(bindChin(skin,null),null);
  for(const spec of [{...shape,lift:NaN},{...shape,taper:-1},{...shape,version:10}]){
    assert.throws(()=>bindChin(skin,spec));
  }
  assert.deepEqual(skin.pos.array,skin.m.mv);
  assert.equal(skin.g.getAttribute('chinWeights'),undefined);
});

const response={...shape,version:2,draw:.15,height:.6,slope:.8,returnLight:.7,corner:.5,gather:.1,fold:.3};
const closed={pucker:.54,lipSeal:.97,press:.43,frownR:.24,jawOpen:.03,jawRight:.19};

function withLining(){
  const skin=fixture(),source=skin.m.mv;
  source.set([0,17,26],13*3);
  source.set([-10,16,21],61*3);
  source.set([10,16,21],291*3);
  const wet=Array.from({length:80},(_,j)=>3*(220+j));
  for(const [j,i] of wet.entries()){
    const u=j*Math.PI/40;
    source.set([8*Math.cos(u),16.7+.12*Math.sin(u),25-2*Math.cos(u)**2],i);
  }
  skin.pos.array.set(source);
  const mv=new Float32Array(8*wet.length*3);
  for(let r=0;r<8;r++)for(const [j,i] of wet.entries()){
    const h=3*(r*wet.length+j);
    mv.set(source.subarray(i,i+3),h);
    mv[h+2]-=r*1.6;
  }
  const pos=new BufferAttribute(mv.slice(),3),g=new BufferGeometry();
  g.setAttribute('position',pos);
  g.setIndex([0,1,80,1,81,80]);
  const lining={m:{mv},pos,g};
  return {skin,wet,lining};
}

test('A closed, pressed pucker gathers the corners and tapers the jaw without tongue extension',()=>{
  const {skin,wet,lining}=withLining();
  const p=skin.pos.array,q=lining.pos.array;
  const chin=bindChin(skin,response,lining);
  const load=v=>chinDrive({...closed,...v},response).load;
  assert.ok(load({})>.9);
  assert.ok(load({press:0})<load({press:.2}));
  assert.equal(load({jawOpen:.8}),0);
  assert.equal(load({lipPart:.8}),0);
  assert.equal(load({tongueOut:.6}),0);
  assert.equal(load({pucker:0}),0);
  assert.ok(load({pucker:0,chinRaise:.3})>0);
  assert.equal(chinDrive(closed,shape).load,0);
  const prior=p.slice(),inside=q.slice();
  chin.apply(closed);
  assert.ok(p[3*148]>prior[3*148]&&p[3*377]<prior[3*377]);
  assert.ok(p[3*152+1]>prior[3*152+1]);
  assert.ok(p[3*61]>prior[3*61]&&p[3*291]<prior[3*291]);
  assert.ok(p[3*61+1]<prior[3*61+1]);
  for(const [j,i] of wet.entries())assert.deepEqual(q.slice(j*3,j*3+3),p.slice(i,i+3));
  assert.deepEqual(q.slice(-480),inside.slice(-480));
  assert.deepEqual(p.slice(3*133,3*133+3),prior.slice(3*133,3*133+3));
  const once=p.slice();
  for(const pose of [peak,{},closed,{...closed,tongueOut:.13},closed]){
    chin.restore();
    assert.deepEqual(p,prior);
    assert.deepEqual(q,inside);
    chin.apply(pose);
    if(pose===closed)assert.deepEqual(p,once);
  }
  chin.restore();chin.apply({});
  assert.deepEqual(p,prior);assert.deepEqual(q,inside);
  assert.deepEqual(skin.m.mv,prior);
  assert.deepEqual(lining.m.mv,inside);
});

test('Pressure release updates geometry even with no added diffuse light',()=>{
  const {skin,lining}=withLining();
  const rig=bindChin(skin,{...response,returnLight:0},lining);
  rig.apply(closed);
  const ver=lining.pos.version;
  rig.restore();rig.apply({});
  assert.ok(lining.pos.version>ver);
  assert.deepEqual(skin.pos.array,skin.m.mv);
  assert.deepEqual(lining.pos.array,lining.m.mv);
  let last=0;
  for(let step=0;step<=200;step++){
    const {load}=chinDrive({...closed,pucker:step/200},response);
    assert.ok(load>=last&&load-last<.023);
    last=load;
  }
  for(const spec of [{draw:NaN},{gather:1},{corner:-.1},{slope:Infinity},{returnLight:2}]){
    assert.throws(()=>bindChin(fixture(),{...response,...spec}));
  }
});
