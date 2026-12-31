import * as T from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {buildBedroom} from '../web/bedroom.js';
import readline from 'node:readline';
const ctx=new Proxy({createLinearGradient:()=>({addColorStop(){}}),createRadialGradient:()=>({addColorStop(){}})},
 {get:(o,k)=>o[k]||(()=>{})});
globalThis.document={createElement:()=>({getContext:()=>ctx})};
const scene=new T.Scene(),room=buildBedroom(scene,{domElement:{dataset:{lite:'1'}},shadowMap:{}});
const doc=globalThis.document;delete globalThis.document;
const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
let sim;class Measured extends kit.Mechanics{constructor(...a){super(...a);sim=this}}
const body=buildBody(scene);await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
globalThis.document=doc;
for await(const line of readline.createInterface({input:process.stdin,crlfDelay:Infinity})){
  const state=JSON.parse(line),started=performance.now();
  body.update(state,state.clock);room.update(state,{wall:state.clock},body.fabricBody,true);
  const beforeSense=performance.now(),report=body.articulationSense(state,room.contactShapes(state));
  const phone=body.phone.getWorldPosition(new T.Vector3()).toArray();
  const phoneRotation=body.phone.getWorldQuaternion(new T.Quaternion()).toArray();
  console.log(JSON.stringify({report,phone,phoneRotation,updateMs:beforeSense-started,senseMs:performance.now()-beforeSense,
    anchors:sim.n,tissue:!!sim.dermis,cloth:!!sim.fabric}));
}
