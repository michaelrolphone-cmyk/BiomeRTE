// NDJSON fixture; same body, room, materials, timing and physical evidence as source renderer.
import * as T from 'three';
import {openSync,writeSync} from 'node:fs';
import {createInterface} from 'node:readline';
import {buildBedroom} from '../web/bedroom.js';import {buildBody} from '../web/body.js';
import {loadRig} from '../train_movement.mjs';
const ctx=new Proxy({createLinearGradient:()=>({addColorStop(){}}),createRadialGradient:()=>({addColorStop(){}})},{get:(o,k)=>o[k]||(()=>{})});
globalThis.document={createElement:()=>({getContext:()=>ctx})};
process.on('uncaughtException',e=>{console.error('Enrolled rig:',e.name,e.message);for(const line of (e.stack||'').split('\n').slice(1,12))console.error(line.replace(/data:text\/javascript;base64,[A-Za-z0-9+/=]+/g,'<rig>'));process.exit(1)});
const scene=new T.Scene(),room=buildBedroom(scene,{domElement:{dataset:{lite:'1'}},shadowMap:{}}),body=buildBody(scene,{preview:true});
if(process.env.PORTRAIT_PACK){const roomDocument=globalThis.document;delete globalThis.document;const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);await body.loadPortrait(gltf,physics,kit);globalThis.document=roomDocument;}
room.textiles.measure=Boolean(process.env.TEXTILE_TIMING);
// Use a fresh, private directory for enrolled snapshots. Write the input
// before running the solver so even the last failing call can be replayed.
const dir=process.env.TEXTILE_TRACE;
const input=dir&&openSync(dir+'/input.ndjson','wx',0o600);
const events=dir&&openSync(dir+'/events.ndjson','wx',0o600);
let frame=0;
const trace=row=>writeSync(events,JSON.stringify({frame,seq:room.textiles.shop?.seq,...row},
 (k,v)=>typeof v==='number'&&!Number.isFinite(v)?String(v):v)+'\n');
for await(const line of createInterface({input:process.stdin})){
 frame++;
 if(dir){
   writeSync(input,line+'\n');
   room.textiles.trace=trace;
 }
 const {state,wall,sense}=JSON.parse(line);body.update(state,wall);
 // Optional instrument for isolating the workbench from the cost of
 // unrelated bedding. The source-room test is the default.
 if(process.env.TEXTILE_BENCH_ONLY==='1'){
   if(!state.textiles||state.quiltSurface?.holding)throw Error('A separate workbench fixture is required');
   room.textiles.update(state,body.fabricBody,true,wall);
 }else room.update(state,{wall},body.fabricBody,true);
 const {hands,pads,joints}=body.fabricBody();
 const tx=state.textiles?{revision:state.roomRevision,state:room.textiles.shop.snapshot()}:null;
 if(dir&&tx)trace({kind:'frame',observation:tx.state.observation,profile:room.textiles.profile});
 const timing=sense?{}:undefined,start=sense&&performance.now();
 const motion=sense?body.articulationSense(state,room.contactShapes(state),room.textileSensors,timing):undefined;
 if(sense)timing.articulationMs=performance.now()-start;
 console.log(JSON.stringify({tx,motion,timing,profile:room.textiles.profile,textileMs:room.textiles.elapsedMs,q:room.quiltPhysics.read(),hands,pads,joints:Object.fromEntries(['Pelvis','Spine','HandL','HandR','FootL'].map(k=>[k,joints[k]]))}));
}
