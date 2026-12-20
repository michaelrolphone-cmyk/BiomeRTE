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
