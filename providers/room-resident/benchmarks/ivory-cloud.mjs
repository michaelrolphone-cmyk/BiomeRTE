// Offline only. Use an exported resident state JSON and the enrolled pack.
// Output contains fit, chart and aggregate collision measurements only.
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {outfitKey,withOutfitPattern} from '../web/ivory-cloud.js';
import {fitDimensions,outfitIdentities} from '../web/garments.js';
const saved=JSON.parse(readFileSync(process.env.STATE_PATH,'utf8'));
if(saved.outfit!==outfitKey)throw RangeError('Saved state must contain the requested outfit');
const pack=readFileSync(process.env.PORTRAIT_PACK);
const emit=x=>console.log(JSON.stringify(x));
const key=outfitIdentities(outfitKey);
const axes=fitDimensions(saved.wardrobeFitScales??{},outfitKey,key);
const cases={
  saved:{},fine:{},original:{top:{length:1}},graded:{top:{width:1.02,depth:1.01},bottom:{width:1.015,depth:.99,length:1.02}},
  walk:{},sit:{}
};
const names=process.argv.slice(2);
emit({modelSHA256:createHash('sha256').update(pack).digest('hex'),outfit:outfitKey,axes,
  posture:saved.posture,bodyPose:Array.isArray(saved.nativeBodyPose),visualFramesPerSecond:null});
for(const name of names.length?names:['saved','original','graded','walk','sit']){
  if(!Object.hasOwn(cases,name))throw RangeError('Unknown case');
  const {gltf,physics,kit}=await loadRig(pack);
  const body=buildBody(new Scene());
  let sim;
  class Observed extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
  await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
  sim.wardrobeTextiles.observePattern=preflight=>emit({name,preflight});
  if(process.env.TRACE_FIT)sim.wardrobeTextiles.trace=trace=>emit({name,trace});
  const state=withOutfitPattern({...saved,action:'wait',silk:true,progress:0});
  const fit=state.wardrobeFitScales=structuredClone(saved.wardrobeFitScales??{});
  for(const [slot,change] of Object.entries(cases[name])){
    const map=fit[slot+'Axes']??={};
    map[key[slot]]={...map[key[slot]],...change};
  }
  const steps=name==='walk'||name==='sit'?32:name==='fine'?6:3;
  const seconds=name==='fine'?1/240:1/30;
  let accepted=0,firstValidMs=null;
  const start=performance.now();
  for(let i=0;i<steps;i++){
    const progress=Math.max(0,i-1)/30;
    if(i>1&&name==='walk')Object.assign(state,{action:'walk',moving:true,
      z:(saved.z??0)+.6*progress,distance:.6*progress,progress,walkSegment:{length:.6,travel:.6*progress}});
    if(i>1&&name==='sit')Object.assign(state,{action:'sit',progress});
    const at=performance.now();
    let failure;
    try{await body.update(state,1+i*seconds);}
    catch(e){failure={message:e.message,detail:e.detail};}
    const pattern=sim.wardrobeTextiles?.pattern,report=pattern?.report;
    if(i===0&&pattern?.measurements)emit({name,measurements:pattern.measurements});
    if(!failure&&!report?.accepted)failure={message:'No accepted pattern update'};
    if(!failure){
      const complete=pattern.articles.every(({item,m})=>item.o.visible&&
        item.o.geometry.index.count===m.faces.length*3&&item.o.geometry.attributes.position.array.every(Number.isFinite));
      if(!complete)failure={message:'Incomplete display geometry'};
    }
    if(!failure){accepted++;firstValidMs??=performance.now()-start;}
    emit({name,i,elapsedMs:performance.now()-at,firstValidMs,accepted,subsequent:Math.max(0,accepted-1),
      failure,report});
    if(failure){process.exitCode=1;break;}
  }
}
