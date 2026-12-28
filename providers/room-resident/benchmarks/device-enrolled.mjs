// Actual owner model/body entry point, frozen physical-only input. No
// personal pose or image outputs; aggregate physical acceptance receipts.
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {outfitKey,withOutfitPattern} from '../web/ivory-cloud.js';
import {setVariationalDevice} from '../web/textile_physics.js';
import {variationalDevice} from '../textile_gpu.mjs';
const saved=JSON.parse(readFileSync(process.env.STATE_PATH)),pack=readFileSync(process.env.PORTRAIT_PACK);
if(saved.outfit!==outfitKey)throw Error('Input outfit is not the qualified paired garment');
const backend=process.argv.includes('--reference')?null:await variationalDevice();
if(!process.argv.includes('--reference')&&!backend)throw Error('Missing device worker');
setVariationalDevice(backend);
console.log(JSON.stringify({type:'start',modelSHA:createHash('sha256').update(pack).digest('hex'),device:backend?.stats.device}));
let sim;const {gltf,physics,kit}=await loadRig(pack),body=buildBody(new Scene());
class Measured extends kit.Mechanics{constructor(...args){super(...args);sim=this;}}
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
if(!process.argv.includes("--compact"))sim.wardrobeTextiles.observeDeviceHistory=x=>console.log(JSON.stringify({type:'fineHistory',...x}));
sim.wardrobeTextiles.observeAdaptive=x=>console.log(JSON.stringify({type:'adaptive',...x}));
sim.wardrobeTextiles.observePattern=x=>console.log(JSON.stringify({type:'prepare',stage:x.stage??x.phase??'pattern'}));
const state=withOutfitPattern({...saved,action:'wait',silk:true,progress:0}),dt=1/240;
for(let i=0;i<2;i++){
 const start=performance.now();
 try{await body.updateAsync({...state,clock:state.clock+i*dt},state.clock+i*dt);}
 catch(e){console.log(JSON.stringify({type:'failed',i,error:e.message,device:backend?.stats}));process.exitCode=1;break;}
 const pattern=sim.wardrobeTextiles.pattern,r=pattern?.report;
 console.log(JSON.stringify({type:'interval',i,accepted:r?.accepted,adaptive:r?.adaptive,resolution:r?.resolution,
   profile:r?.profile,solveMs:r?.solveMs,error:r?.error,audit:r?.audit,bodyClock:state.clock+i*dt,wallMs:performance.now()-start,
   device:backend?.stats,compact:process.argv.includes("--compact"),stateHashes:pattern?.articles?.map(a=>{const digest=v=>createHash("sha256").update(Buffer.from(new Float64Array(v).buffer)).digest("hex");return {p:digest(a.m.p.flatMap(v=>v.toArray())),prev:digest(a.m.prev.flatMap(v=>v.toArray())),coarse:digest(a.m.relaxedStrain),dense:digest(a.dense.relaxedStrain)}}),triangles:pattern?.articles?.map(a=>({physical:a.m.faces.length,dense:a.dense.faces.length,history:a.dense.relaxedStrain.length}))}));
 if(!r?.accepted){process.exitCode=1;break;}
}
setVariationalDevice(null);
