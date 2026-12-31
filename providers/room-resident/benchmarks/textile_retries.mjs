// Diagnostic only. From the Room checkout, run
// node --import ./benchmarks/textile_retries.mjs benchmarks/textile_parity.mjs 90 3 grasp skirt
// Parity JSON on stdout, diagnostic JSON on stderr. Never pool hook timings
// with plain runs. This probe targets single-mesh, synchronous fixtures.
import {registerHooks} from 'node:module';
import assert from 'node:assert/strict';

const groups=new Map(),previous=new WeakMap();
const add=(o,k,n=1)=>o[k]=(o[k]??0)+n;
const tally=(o,t)=>{
 add(o,'trials');add(o,'sweeps',t.n);add(o,'trialMs',t.ms);
 if(!t.feasible)add(o,'infeasible');
 else if(!Number.isFinite(t.gain))add(o,'nonfinite');
 else if(t.gain>t.tolerance)add(o,'overWorkBudget');
};
globalThis[Symbol.for('textile retries')]=(meshes,handles,depth,passes,restart)=>{
 assert.equal(meshes.length,1);
 const m=meshes[0],key=m.id+(handles.length?'/held':'/free');
 if(!groups.has(key))groups.set(key,{seedDepth:{},acceptedDepth:{},predictor:{},
   accepted:{},discarded:{},wholeRestarts:{},rolledBackChildren:{},winnerReplays:{}});
 const g=groups.get(key),prior=previous.get(m)??new Set(),trials=[],path=[];
 add(g.seedDepth,depth);add(g,'seedIntervals',2**depth);
 if(!restart)add(g,'steps');
 return {
   trial(from,level,n,gain,tolerance,feasible,ms){
     const id=level+'/'+from;
     const t={id,from,level,n,gain,tolerance,feasible,ms};
     trials.push(t);
     return t;
   },
   // A coarser fallback can erase already completed descendants. Mirror
   // report.substeps, including truncation, before counting final winners.
   keep(index,t){
     assert.ok(index<=path.length);
     path.length=index;path.push(t);t.provisional=true;
   },
   finish(report,abandoned=false){
     add(g,'splits',report.retries);
     add(g,'iterationRetries',report.iterationRetries);
     if(!abandoned){
       assert.equal(report.substeps,path.length);
       assert.equal(report.unresolvedJ,path.reduce((s,t)=>s+Math.max(0,t.gain),0));
       add(g,'positiveResidualJ',report.unresolvedJ);
       const divided=new Set();
       for(const t of path){
         t.accepted=true;add(g.acceptedDepth,t.level);
         for(let l=0;l<t.level;l++)divided.add(l+'/'+(Math.floor(t.from*2**l)/2**l));
       }
       previous.set(m,divided);
     }else add(g,'restarts');
     const seen=new Set(),attempted=new Set();
     for(const t of trials){
       tally(t.accepted?g.accepted:g.discarded,t);
       if(abandoned)tally(g.wholeRestarts,t);
       else if(t.provisional&&!t.accepted)tally(g.rolledBackChildren,t);
       if(t.accepted&&attempted.has(t.id+'/'+t.n))tally(g.winnerReplays,t);
       attempted.add(t.id+'/'+t.n);
       // Shadow only. Would skipping a first trial when the previous step
       // used finer accepted leaves have skipped a winning first trial?
       // Even a discard may be essential to the comparison with its children.
       if(!seen.has(t.id)){
         assert.equal(t.n,passes);seen.add(t.id);
         const predicted=prior.has(t.id);
         add(g.predictor,(predicted?'skip':'run')+(t.accepted?'Winner':'Discard'));
       }
     }
   }
 };
};
registerHooks({load(url,context,next){
 const mod=next(url,context);
 if(!url.endsWith('/web/textile_physics.js'))return mod;
 let source=Buffer.from(mod.source).toString();
 function insert(anchor,extra){
   assert.equal(source.split(anchor).length,2,'Check probe anchor '+anchor);
   source=source.replace(anchor,anchor+extra);
 }
 insert('const initialEnergy=energy;', 'const meter=globalThis[Symbol.for("textile retries")](meshes,handles,depth,passes,restart);');
 insert('function* trial(n){','const trialStart=performance.now();');
 insert('const gain=finite?end-start-work:Infinity;',
   'const sample=meter.trial(from,level,n,gain,tolerance,result.contactFeasible,performance.now()-trialStart);');
 insert('return {gain,end,work,n',',sample');
 insert('report.substeps=substeps+1;','meter.keep(substeps,best.sample);');
 insert('const prior={depth,gain,retries:report.retries,substeps:report.substeps};','meter.finish(report,true);');
 insert('s.m.refinement=checkWork?Math.min(initialDepthLimit,Math.floor(Math.log2(report.substeps))):0;\n }','meter.finish(report);');
 return {...mod,source};
}});
process.once('beforeExit',()=>{
 assert.ok(groups.size,'No cloth samples');
 console.error(JSON.stringify(Object.fromEntries(groups)));
});
