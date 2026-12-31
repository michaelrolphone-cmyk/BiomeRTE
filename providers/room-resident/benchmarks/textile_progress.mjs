// Preload only on diagnostic runs. Preserve partial counts and timings even
// if a long, unaccepted first frame exceeds the external test window.
import {registerHooks} from 'node:module';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
const sum=(ms,key)=>ms.reduce((s,m)=>s+m[key].length,0);
const emit=data=>console.error(JSON.stringify(data));
let step=0,trials,elapsed,cpu;
function digest(ms){
 return createHash('sha256').update(JSON.stringify(ms.map(m=>[
   m.p,m.prev,m.relaxedStrain,m.tension,m.contacts,m.contactEstimate,m.stepSeconds
 ]))).digest('hex');
}
globalThis[Symbol.for('textile progress')]=(key,fn)=>function(...a){
 const ms=a[0];
 if(key==='stepCloth'){
   step++;trials=elapsed=cpu=0;
   emit({step,meshes:ms.length,vertices:sum(ms,'p'),faces:sum(ms,'faces'),initial:digest(ms)});
   const audit=globalThis[Symbol.for('textile surfaces')];
   audit?.(ms,step,'input');
   const result=fn(...a);
   audit?.(ms,step,'output');
   emit({step,trials,elapsed,cpu,accepted:result.checked&&!result.rejected,unresolvedJ:result.unresolvedJ,final:digest(ms)});
   return result;
 }
 return run();
 function* run(){
   const usage=process.cpuUsage(),start=performance.now(),result=yield* fn(...a);
   elapsed+=performance.now()-start;
   const used=process.cpuUsage(usage);
   cpu+=(used.user+used.system)/1000;
   trials++;
   if(Number.isInteger(Math.log2(trials))){
     const {profile={}}=a[3];
     emit({step,trials,elapsed,cpu,rss:process.memoryUsage().rss,profile,trialState:digest(ms)});
   }
   return result;
 }
};
registerHooks({load(url,context,next){
 if(!url.endsWith('/web/textile_physics.js'))return next(url,context);
 let source=readFileSync(new URL(url),'utf8');
 for(const key of ['stepCloth','advance']){
   if(!source.includes((key==='advance'?'function* ':'function ')+key+'('))throw Error('Missing target '+key);
   source+='\n'+key+'=globalThis[Symbol.for("textile progress")]("'+key+'",'+key+');';
 }
 return {format:'module',source,shortCircuit:true};
}});
