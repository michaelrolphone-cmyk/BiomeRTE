// Optional Node preload. Keep intrusive per-pair clocks out of production
// and out of speed measurements. Example: node --import
// ./benchmarks/contact_profile.mjs benchmarks/textile_folded.mjs 8
import {registerHooks} from 'node:module';
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
import {PerformanceObserver} from 'node:perf_hooks';
const start=performance.now(),cpu=process.cpuUsage(),memory=process.memoryUsage();
let count=0,gcMs=0;
function consume(entries){for(const entry of entries){count++;gcMs+=entry.duration;}}
const observer=new PerformanceObserver(entries=>consume(entries.getEntries()));
observer.observe({entryTypes:['gc']});
const stats={};
globalThis.__roomContactStages=stats;
registerHooks({load(url,ctx,next){
 if(!url.endsWith('/web/textile_contact.js'))return next(url,ctx);
 let source=readFileSync(new URL(url),'utf8');
 // Each layer records its own inclusive time. Subtract nested contact
 // calls in both the streamed and cached broad-phase paths.
 const names=['contact','sweep','collect','pairs','projectCapsules','softContacts',
              'kinematicSurfaceContacts','refitSurface','candidates','capsuleLists'];
 for(const name of names){
   const marker='function '+name+'(';
   if(!source.includes(marker)){assert.equal(name,'capsuleLists');continue;}
   const alias='timed_'+name;
   stats[name]={calls:0,ms:0,nestedContactMs:0};
   source=source.replace(marker,`function ${name}(...args){
     const all=globalThis.__roomContactStages,row=all.${name},before=all.contact.ms;
     const t=performance.now();
     try{return ${alias}(...args)}
     finally{
       row.nestedContactMs+=all.contact.ms-before;
       row.ms+=performance.now()-t;row.calls++;
     }
   }
   function ${alias}(`);
 }
 return {shortCircuit:true,format:'module',source};
}});
let reported=false;
process.on('beforeExit',()=>{
 if(reported)return;
 reported=true;
 consume(observer.takeRecords());observer.disconnect();
 const used=process.cpuUsage(cpu),usage=process.resourceUsage();
 console.error(JSON.stringify({instrumented:true,wallMs:performance.now()-start,
  cpuMs:(used.user+used.system)/1000,peakRssKiB:usage.maxRSS,
  heapDelta:process.memoryUsage().heapUsed-memory.heapUsed,
  gcEventsObserved:count,gcMs,voluntarySwitches:usage.voluntaryContextSwitches,
  involuntarySwitches:usage.involuntaryContextSwitches,stages:stats}));
});
