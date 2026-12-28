// Compare the original synchronous wardrobe route with the same article and
// integrator on the renderer route. This measures JS service, not Mac FPS.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {PRESETS} from '../web/textile_presets.js';
import {wardrobeSolver} from '../web/wardrobe_textiles.js';
import {constraints} from '../web/textile_physics.js';

export function article(width,rows){
 const buffer=new Float32Array(width*rows*3);
 for(let i=0;i<width*rows;i++){
   const t=i%width*2*Math.PI/width;
   buffer.set([.1*Math.sin(t)/.0024,(3.1-.012*Math.floor(i/width))/.0024,.1*Math.cos(t)/.0024],3*i);
 }
 const active={rest:buffer.slice(),meshes:[],constraint:[],seams:[]};
 const contact15={live:new Map(),clock:0,hands:{},holds:{},hitCount:0,reports:{},total:0};
 const weave={upper:{P:buffer,V:new Float32Array(buffer.length),step(){this.active=active;}},step(){assert.fail('Second integrator');}};
 const kit=wardrobeSolver({contact15,weave,joints:{}},{projectParticle(){}});
 const config={identity:{top:'tube'},axes:{top:[1,1,1]},material:{top:PRESETS.jersey},
   topology:()=>({width,rows}),anchored:false};
 function prepare(){
   contact15.clock++;
   weave.step({list:[{id:'tube',cloth:true,o:{visible:true}}]},1/45);
   return [config,1/45,{clock:contact15.clock/45}];
 }
 function accepted(){
   const m=kit.articles[0].m;
   assert.ok(kit.report.checked&&!kit.report.rejected);
   return {pose:m.p,previous:m.prev,strain:constraints(m).tris.map(t=>t.q),step:m.stepSeconds,
     history:m.relaxedStrain,refinement:m.refinement,phase:m.refinementPhase,
     contact:m.contactEstimate,report:kit.report,visual:buffer};
 }
 return {kit,prepare,accepted,buffer};
}

function trial(mode){
 const {kit,prepare,accepted}=article(48,16),hash=createHash('sha256');
 const gaps=[];
 let elapsed=0,ticks=0;
 async function run(){
   const args=prepare();
   const start=performance.now();let last=start;
   const sample=()=>{const now=performance.now();gaps.push(now-last);last=now;};
   const timer=setInterval(()=>{ticks++;sample();},8);
   try{
     if(mode==='synchronous')kit.step(...args);
     else await kit.stepAsync(...args,mode==='native-unavailable'?async()=>null:undefined);
   }finally{clearInterval(timer);sample();}
   elapsed+=last-start;
   hash.update(JSON.stringify(accepted()));
 }
 return {run,report(){
   gaps.sort((a,b)=>a-b);
   return {mode,elapsedMs:elapsed,callbacksDuringWork:ticks,p95GapMs:gaps[Math.ceil(.95*gaps.length)-1],
     longestGapMs:gaps.at(-1),trajectory:hash.digest('hex')};
 }};
}
if(import.meta.main){
 const n=Number(process.argv[2]??24);
 assert.ok(Number.isSafeInteger(n)&&n>0);
 // Rotate the order so JIT warmup and contention do not all accrue to one mode.
 const modes=['synchronous','js','native-unavailable'];
 for(const mode of modes)await trial(mode).run();
 const runs=modes.map(trial);
 for(let i=0;i<n;i++)for(let j=0;j<runs.length;j++){
   await new Promise(resolve=>setImmediate(resolve));
   await runs[(i+j)%runs.length].run();
 }
 const results=runs.map(r=>r.report());
 assert.equal(new Set(results.map(r=>r.trajectory)).size,1);
 console.log(JSON.stringify({platform:process.platform,architecture:process.arch,node:process.version,
   fixture:'48 by 16 freely falling jersey tube at 3.1 m',intervalsPerMode:n,timerMs:8,results},null,2));
}
