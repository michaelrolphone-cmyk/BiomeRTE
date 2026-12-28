import {readFileSync,writeFileSync} from 'node:fs';
import * as T from 'three';
import {buildBedroom} from '../web/bedroom.js';
import {H,saveDynamics} from '../web/room_fabric.js';
const ctx=new Proxy({createLinearGradient:()=>({addColorStop(){}}),createRadialGradient:()=>({addColorStop(){}})},{get:(o,k)=>o[k]||(()=>{})});
globalThis.document={createElement:()=>({getContext:()=>ctx})};
const s=JSON.parse(readFileSync(process.argv[2]));s.fabricOperation=null;s.fabricHold=null;s.actionId='';s.action='wait';s.progress=0;s.textiles=null;s.room={};
const room=buildBedroom(new T.Scene(),{domElement:{dataset:{lite:'1'}},shadowMap:{}});
const q=room.quiltPhysics,frames=Number(process.argv[3]??16);let anchor,previous;
try{
 for(let i=0;i<=frames;i++){
   const t=performance.now();room.update(s,{wall:i*H*1.00001},null,true);
   const elapsed=performance.now()-t,cloth=q.sheet,packet=q.read(),p=cloth?.p;
   if(p&&!anchor)anchor=p.map(x=>x.clone());
   const stats=(xs)=>({peak:Math.max(...xs),rms:Math.sqrt(xs.reduce((a,v)=>a+v*v,0)/xs.length),p50:xs.slice().sort((a,b)=>a-b)[Math.floor(xs.length*.5)],p95:xs.slice().sort((a,b)=>a-b)[Math.floor(xs.length*.95)]});
   const drift=p&&stats(p.map((x,j)=>x.distanceTo(anchor[j]))),step=p&&previous&&stats(p.map((x,j)=>x.distanceTo(previous[j])));
   console.log(JSON.stringify({i,elapsed,clock:q.materialClock,awake:q.awake(),sleep:q.sleepStatus?.(),drift,step,
      mechanics:packet?.mechanics,contacts:packet?.contacts}));
   if(p)previous=p.map(x=>x.clone());
   if(packet&&process.env.SLEEP_FIXTURE_CHECKPOINT)writeFileSync(process.env.SLEEP_FIXTURE_CHECKPOINT,JSON.stringify({...s,quiltSurface:packet}));
   if(!q.awake())break;
 }
 if(!q.awake()){
   const before=JSON.stringify(saveDynamics(q.sheet.mesh)),clock=q.materialClock,t=performance.now();
   for(let i=frames+1;i<=frames+30;i++)room.update(s,{wall:i*H*1.00001},null,true);
   console.log(JSON.stringify({phase:'sleep',wallMs:performance.now()-t,clock:q.materialClock,unchanged:before===JSON.stringify(saveDynamics(q.sheet.mesh)),elapsedRequested:30*H,unchangedClock:JSON.stringify(clock)===JSON.stringify(q.materialClock)}));
   if(process.env.SLEEP_FIXTURE_WAKE==='support'){
     const o=s.objects.rug??[0,0,0,0];s.objects={...s.objects,rug:[o[0]+4,o[1],o[2],o[3]??0]};
     const begin=performance.now();room.update(s,{wall:(frames+31.01)*H*1.00001},null,true);
     const packet=q.read();
     console.log(JSON.stringify({phase:'wake-support',wallMs:performance.now()-begin,awake:q.awake(),clock:q.materialClock,
       changed:before!==JSON.stringify(saveDynamics(q.sheet.mesh)),mechanics:packet?.mechanics,contacts:packet?.contacts,sleep:q.sleepStatus()}));
   }
 }
}finally{room.dispose();}
