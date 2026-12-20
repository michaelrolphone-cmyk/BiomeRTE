// Use PORTRAIT_PACK only for a private bundle whose executable code you trust.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {gunzipSync} from 'node:zlib';

async function load(){
  if(!process.env.PORTRAIT_PACK)return;
  const data=gunzipSync(await readFile(process.env.PORTRAIT_PACK));
  const start=12+data.readUInt32LE(0)+data.readUInt32LE(4);
  assert.equal(start+data.readUInt32LE(8),data.length);
  const source=data.toString('utf8',start).replaceAll('"three"',JSON.stringify(import.meta.resolve('three')));
  const kit=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));
  return kit.sampleRoomFace;
}
const sample=await load();
const whenSilk={skip:!sample};

test('Silk maps preset strength and sparse channel overrides to the independent facial controls',whenSilk,()=>{
  const before=sample({expression:'Joy'}).values;
  assert.equal(Object.keys(before).length,42);
  const settings={expression:'Joy',expressionStrength:.4,
    faceChannels:{smileL:.73,gazeX:-.81,offsetLY:-.4,smileR:-2,jawOpen:4}};
  const after=sample(settings).values;
  assert.equal(after.smileL,.73);
  assert.equal(after.smileR,0);
  assert.equal(after.jawOpen,1);
  assert.equal(after.gazeX,-.81);
  assert.equal(after.offsetLY,-.4);
  assert.ok(before.cheekRaiseL>0);
  assert.equal(after.cheekRaiseL,before.cheekRaiseL*.4);
  assert.deepEqual(sample({expression:'Joy'}).values,before);
  assert.ok(Object.values(sample({expression:'Rest'}).values).every(v=>v===0));
});

test('Silk compositing and expression transitions follow action progress, including replay and reset',whenSilk,()=>{
  const cue={expression:'Rest',action:'express',expressionTarget:'Wink',faceChannelsTarget:{gazeY:-.3}};
  const start=sample({...cue,progress:0}).values,mid=sample({...cue,progress:.5}).values;
  const end=sample({...cue,progress:1}).values;
  assert.equal(start.blinkR,0);
  assert.equal(mid.blinkR,.5);
  assert.equal(end.blinkR,1);
  assert.equal(end.gazeY,-.3);
  assert.deepEqual(mid,sample({...cue,progress:.5}).values);

  const names=['lips','blush','shadow','liner','brows','highlight'];
  const painted=names.map((_,i)=>({color:'#4680a'+i,amount:.18+.09*i}));
  const target=Object.fromEntries(names.map((key,i)=>[key,painted[i]]));
  const apply={action:'apply',makeupLayersTarget:target};
  assert.ok(sample({...apply,progress:.25}).layers.every(l=>l.amount===0));
  assert.deepEqual(sample({...apply,progress:.53}).layers,painted.map(l=>({...l,amount:l.amount*.5})));
  assert.deepEqual(sample({...apply,progress:.94}).layers,painted);
  assert.deepEqual(sample({makeupLayers:target}).layers,painted);
  assert.ok(sample({action:'remove',progress:1,makeupLayers:target}).layers.every(l=>l.amount===0));
  assert.ok(sample({makeup:'coral'}).layers[0].amount>0);
});
