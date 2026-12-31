// Opt-in Node diagnostics. Use with --import, never in the app or timing runs.
// Wrap the same named functions in both trees, without changing their bodies.
// The clocks include instrumentation overhead. Report nested costs separately.
// TEXTILE_SETUP=1 additionally splits enrolled pre-solve setup by interval.
import {registerHooks} from 'node:module';
import {readFileSync} from 'node:fs';
import {PerformanceObserver} from 'node:perf_hooks';
import {Session} from 'node:inspector';
const stats={},counts={},gc=[],cpu=process.cpuUsage(),start=performance.now();
const session=new Session();
const heap=!!process.env.TEXTILE_HEAP;
const setup=process.env.TEXTILE_SETUP==='1'?['buildGroup','fitPiece','projectSkin','settlePlacement']:[];
const preSolve=[];
let placement;
if(heap)session.connect();
const post=(method,args={})=>new Promise((resolve,reject)=>session.post(method,args,(err,r)=>err?reject(err):resolve(r)));
if(heap)await post('HeapProfiler.startSampling',{samplingInterval:16384,includeObjectsCollectedByMajorGC:true,includeObjectsCollectedByMinorGC:true});
const observe=new PerformanceObserver(list=>gc.push(...list.getEntries().map(e=>e.duration)));
observe.observe({entryTypes:['gc']});
// The synchronous harness drains the generator before returning. Time
// the body, including yields, rather than creation of the iterator.
function timed(key,fn){
 if(setup.includes(key))return function(...args){
   const step=counts.stepCloth??0,prior=placement;
   const row=preSolve[step]??={beforeStep:step+1};
   placement=row[key]??={calls:0,wallMs:0,cpuMs:0,projectionCalls:0,projectionMs:0};
   const usage=process.cpuUsage(),t=performance.now();
   try{return fn(...args);}
   finally{
     placement.wallMs+=performance.now()-t;
     const used=process.cpuUsage(usage);
     placement.cpuMs+=(used.user+used.system)/1000;
     placement.calls++;
     placement=prior;
   }
 };
 if(fn.constructor.name==='GeneratorFunction')return function*(...args){
   const t=performance.now();
   try{return yield* fn(...args);}
   finally{
     stats[key]=(stats[key]||0)+performance.now()-t;
     counts[key]=(counts[key]||0)+1;
   }
 };
 return function(...args){
   if(!active&&key!=='stepCloth'){
     if(!placement||key!=='skinProjection')return fn(...args);
     const t=performance.now();
     try{return fn(...args);}
     finally{placement.projectionMs+=performance.now()-t;placement.projectionCalls++;}
   }
   if(key==='stepCloth')active=true;
   if(key==='contact')keyForPair(args[0],args[1]);
   const t=performance.now();
   try{return fn(...args);}
   finally{
     const ms=performance.now()-t;
     if(key==='stepCloth')active=false;
     stats[key]=(stats[key]||0)+ms;
     counts[key]=(counts[key]||0)+1;
     if(key==='contact')stats[pair]=(stats[pair]||0)+ms;
   }
 };
}
let pair,active=false;
function keyForPair(a,b){
 pair=a.owner===b.owner?'selfNarrow':!a.owner.m.faces?'capsuleNarrow':
   a.owner.m.kinematicSurface||b.owner.m.kinematicSurface?'bodyNarrow':'interlayerNarrow';
}
const wrap={
 wardrobe_textiles:['project',...setup],
 textile_contact:['softContacts','projectCapsules','contact','sweep','refitSurface','kinematicSurfaceContacts'],
 textile_shell:['solveShell','shellEnergy','responseAt','beginShell','endShell','membrane','bend'],
 textile_physics:['stepCloth','advance','connect','checkpoint','restore']
};
const id=Symbol('cloth profile');
globalThis[Symbol.for(id.description)]=timed;
registerHooks({load(url,context,next){
 const names=wrap[url.match(/\/web\/(textile_\w+|wardrobe_textiles)\.js$/)?.[1]];
 if(!names)return next(url,context);
 let source=readFileSync(new URL(url),'utf8');
 for(const name of names){
   if(name==='project'){
     const marker='return {id:"resident",project,projectTrial';
     if(!source.includes(marker))throw Error('Missing skin projector');
     source=source.replace(marker,'project=globalThis[Symbol.for("cloth profile")]("skinProjection",project);'+marker);
     continue;
   }
   if(!source.includes('function '+name+'(')&&!source.includes('function* '+name+'('))throw Error('Missing profile target '+name);
   source+='\n'+name+'=globalThis[Symbol.for("cloth profile")]("'+name+'",'+name+');';
 }
 return {format:'module',source,shortCircuit:true};
}});
process.once('beforeExit',async()=>{
 const used=process.cpuUsage(cpu),wallMs=performance.now()-start;
 observe.disconnect();
 const {profile}=heap?await post('HeapProfiler.stopSampling'):{};
 if(heap)session.disconnect();
 let bytes=0;
 const byFunction={};
 function visit(n){
   bytes+=n.selfSize;
   const name=n.callFrame.functionName||'(anonymous)';
   byFunction[name]=(byFunction[name]||0)+n.selfSize;
   n.children.forEach(visit);
 }
 if(heap)visit(profile.head);
 if(!counts.stepCloth)throw Error('No measured steps');
 const sum=(...keys)=>keys.reduce((s,k)=>s+(stats[k]||0),0);
 stats.broadAndDispatch=sum('softContacts','projectCapsules','kinematicSurfaceContacts')-sum('contact');
 stats.responseAndProjection=sum('contact')-sum('sweep');
 // Skin projection may nest in solveShell. Its clock is inclusive.
 stats.integrationAndSupport=sum('advance')-sum('solveShell','connect','softContacts','projectCapsules','beginShell','endShell');
 stats.adaptiveAndSetup=sum('stepCloth')-sum('advance','shellEnergy','checkpoint','restore');
 const summary={node:process.version,wallMs,cpuMs:(used.user+used.system)/1000,maxRSSKiB:process.resourceUsage().maxRSS,
   ...(setup.length?{preSolve}:{}),
   gcEvents:gc.length,gcMs:gc.reduce((a,b)=>a+b,0),sampledAllocationBytes:heap?bytes:null,
   allocationSites:Object.entries(byFunction).sort((a,b)=>b[1]-a[1]).slice(0,12),counts,inclusiveMs:stats};
 console.error(JSON.stringify(summary));
});
