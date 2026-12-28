import {readFileSync,writeFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {outfitKey,withOutfitPattern} from '../web/ivory-cloud.js';
const saved=JSON.parse(readFileSync(process.env.STATE_PATH,'utf8')),pack=readFileSync(process.env.PORTRAIT_PACK);
const ratio=Number(process.argv[2]??1),seconds=1/240,reachInterval=1/30,reachDuration=2.5,frames=Number(process.argv[3]??35);
const emit=x=>console.log(JSON.stringify(x));
emit({type:'configuration',ratio,frames,seconds,reachInterval,reachDuration,modelSHA256:createHash('sha256').update(pack).digest('hex'),outfit:saved.outfit,posture:saved.posture});
let sim;const {gltf,physics,kit}=await loadRig(pack),body=buildBody(new Scene());
class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
sim.wardrobeTextiles.coarseBenchmarkRatio=ratio;
sim.wardrobeTextiles.observePattern=preflight=>emit({type:'initial',prepareMs:preflight.prepareMs,initial:preflight.initial,clearance:preflight.clearance,readings:preflight.initialReadings});
const state=withOutfitPattern({...saved,action:'wait',silk:true,progress:0});
for(let i=0;i<frames;i++){
 const at=performance.now();let failure;
 const reach=i>=2,progress=reach?(i-2)*reachInterval/reachDuration:0;
 const clock=state.clock+(reach?2*seconds+(i-2)*reachInterval:i*seconds);
 const fitMotion=reach?{id:'offline-native-strap-comparison',target:'left_strap',fitHand:'R',fitDelta:[6,-8],progress}:null;
 try{await body.updateAsync({...state,clock,fitMotion},clock);}
 catch(e){failure={message:e.message};}
 const p=sim.wardrobeTextiles?.pattern,r=p?.report;
 emit({type:'frame',i,progress,wallMs:performance.now()-at,failure,accepted:r?.accepted,dt:r?.dt,prepareMs:r?.prepareMs,solveMs:r?.solveMs,elapsedMs:r?.elapsedMs,
   audit:r?.audit,readings:r?.readings,result:r?.result&&{checked:r.result.checked,unresolvedJ:r.result.unresolvedJ},
   denseAudit:r?.benchmarkDenseAudit,denseThickness:r?.benchmarkDenseThickness,denseReadings:r?.benchmarkDenseReadings,
   reduction:r?.benchmarkReduction,extraDenseAuditMs:r?.benchmarkDenseMs,handNodes:sim.contact15.hitCount,nativeHolds:Object.fromEntries(Object.entries(sim.contact15.holds??{}).map(([k,h])=>[k,h?.id??null])),fitReport:body.clothingFit?.()?.motorReport??null,visualFaces:p?.articles.map(a=>a.item.o.geometry.index.count/3)});
 if(!failure&&r?.accepted&&process.env.DENSE_OUTPUT){
  const dense=p.articles.map(a=>({id:a.m.id,p:(a.binding?.dense??a.m).p.map(v=>v.toArray())}));
  writeFileSync(process.env.DENSE_OUTPUT+'-'+i+'.json',JSON.stringify(dense));
 }
 if(failure||!r?.accepted){process.exitCode=1;break;}
}
