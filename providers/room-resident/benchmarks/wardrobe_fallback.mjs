// Compare the original synchronous wardrobe route with the same article and
// integrator on the renderer route. This measures JS service, not Mac FPS.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {article} from './wardrobe_article.mjs';
export {article};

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
