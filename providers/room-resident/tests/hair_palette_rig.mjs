import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {pigmentLinear,pigmentFingerprint} from '../web/portrait_hair.js';
import palette from '../web/hair_pigment.json' with {type:'json'};
import assert from 'node:assert/strict';
const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
const body=buildBody(new Scene());await body.loadPortrait(gltf,physics,kit);
let covered=0;
gltf.scene.traverse(o=>{
  if(!o.geometry?.attributes.roomHairPigment)return;
  const raw=pigmentLinear(o.geometry.attributes.color),dye=o.geometry.attributes.roomHairPigment.array;
  let orig=[[],[],[]],out=[[],[],[]];
  for(let i=0;i<raw.length;i++){orig[i%3].push(raw[i]);out[i%3].push(dye[i])}
  const median=arr=>arr.map(a=>a.sort((x,y)=>x-y)[Math.floor(a.length/2)]);
  const before=median(orig),after=median(out);assert.ok(after.every((x,i)=>x>before[i]));
  console.log(JSON.stringify({mesh:o.name,before,after,vertices:o.geometry.attributes.color.count}));covered++;
});
assert.equal(covered,3,'headless actual common/loose/braid are calibrated');
let groom=0;gltf.scene.traverse(o=>{
 if(o.geometry?.attributes.pigment24){
  assert.ok(o.material.uniforms.roomHairPigmentDensity,'actual dense shader uses same palette');
  assert.match(o.material.vertexShader,/pow\(pigment24.rgb,roomHairPigmentDensity\)/);groom++;
 }
});
assert.equal(groom,0,'headless kit skips browser-only face and dense fibres');console.log('Actual enrolled rig calibrated ribbon/crown/groom counts',covered,groom);
