// Node 24+, run in a disposable provider directory. Example:
// node --import ./benchmarks/textile_measure.mjs benchmarks/textile_parity.mjs 45 3 grasp layers
// Also supports textile_strokes, sewn_band, textile_folded, unified_quilt and
// textile_enrolled. Original fixture stdout is unchanged. Use stderr JSONL
// for accepted time. Set TEXTILE_WITNESSES=1 in a separate diagnostic run.
// Do not combine these timings with uninstrumented runs or other preloads.
import {registerHooks} from 'node:module';
import {basename} from 'node:path';
import {writeSync} from 'node:fs';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';

const fixture=basename(process.argv[1]??'stdin','.mjs'),audit=process.env.TEXTILE_WITNESSES==='1';
const groups=new Map(),id=Symbol.for('textile measurement');
let name=fixture==='textile_enrolled'?process.argv[2]:fixture,active;
const hash=()=>createHash('sha256');
const encode=(_,v)=>v instanceof Set||v instanceof Map?[...v]:v;
const record=(h,fields)=>h.update(JSON.stringify(fields,encode)+'\n');
function ranks(rows){
 const t=rows.map(r=>r.ms).sort((a,b)=>a-b);
 return [.5,.95,.99].map(q=>t[Math.ceil(q*t.length)-1]??null);
}
function summary(rows){
 const sum=k=>rows.reduce((x,r)=>x+r[k],0);
 const wallMs=sum('ms'),cpuMs=sum('cpu'),acceptedS=sum('seconds');
 return {attempts:rows.length,accepted:rows.filter(r=>r.seconds>0).length,acceptedS,
   wallMs,cpuMs,acceptedSPerWallS:wallMs?1000*acceptedS/wallMs:null,p50p95p99Ms:ranks(rows)};
}
function emit(){
 for(const [name,g] of groups){
   const {rows}=g;
   const packet={fixture,name,node:process.version,audit,...summary(rows),
     first:summary(rows.slice(0,1)),warm:summary(rows.slice(1)),
     noAdvance:summary(rows.filter(r=>!r.seconds)),retries:g.retries,substeps:g.substeps,
     peakHeapBytes:g.heap,peakRssBytes:g.rss,processPeakRssKiB:process.resourceUsage().maxRSS,
     acceptedContactNodes:g.contactNodes,acceptedUnresolvedJ:g.unresolvedJ,profileTotals:g.profile,
     // Each entry is one complete attempted outer interval, regardless of
     // the number of connected components, retries or surviving substeps.
     intervals:rows.map(r=>[r.ms,r.cpu,r.seconds,r.outcome])};
   if(audit)Object.assign(packet,{stateSha256:g.state.digest('hex'),
     sweptResponses:{...g.hits,sha256:g.swept.digest('hex')},
     staticEndpoints:{...g.depth,sha256:g.fixed.digest('hex')}});
   writeSync(2,JSON.stringify(packet)+'\n');
 }
}
function response(a,b,w,n,toi,depth){
 if(!active)return;
 const g=active,x=a.owner.m,y=b.owner.m;
 const type=x.capsuleAxis||y.capsuleAxis?'capsule':x===y?'self':'interlayer';
 g.hits[type]++;
 // Ordered primitive indices + weights + normal + time, never a slot,
 // report counter or rounded position. Includes discarded trial responses.
 record(g.swept,[x.id,a.ids,y.id,b.ids,w,n,toi,depth]);
}
function measure(fn,api){
 return function(meshes,shapes,seams,grips,options={}){
   if(!groups.has(name))groups.set(name,{rows:[],heap:0,rss:0,contactNodes:0,unresolvedJ:0,
     retries:0,substeps:0,profile:{},state:hash(),swept:hash(),fixed:hash(),
     hits:{self:0,interlayer:0,capsule:0},depth:{hits:0,uncertain:0,maxDepthM:0,floorM:0,maxSeamGapM:null}});
   const g=groups.get(name),dt=options.dt??api.dt();
   let result;
   if(audit){
     active=g;
     record(g.swept,['interval',g.rows.length]);
   }
   const usage=process.cpuUsage(),at=performance.now();
   try{
     result=fn(meshes,shapes,seams,grips,options);
     return result;
   }finally{
     const ms=performance.now()-at,cpu=process.cpuUsage(usage);
     active=undefined;
     // A reconstructed component may share a report with another which
     // actually advanced. Never credit that whole contacting set with dt.
     const parts=result?[result,...result.components??[]]:[];
     const outcome=!result?'threw':parts.some(r=>r.reconstructed)?'reconstructed':
       parts.some(r=>r.rejected||r.accepted===false)?'rejected':
       parts.some(r=>!r.checked||!(r.substeps>0))?'unchecked':'accepted';
     const seconds=outcome==='accepted'?dt:0;
     g.rows.push({ms,cpu:(cpu.user+cpu.system)/1000,seconds,outcome});
     const mem=process.memoryUsage();
     g.heap=Math.max(g.heap,mem.heapUsed);g.rss=Math.max(g.rss,mem.rss);
     for(const [k,v] of Object.entries(options.profile??{}))
       if(Number.isFinite(v))g.profile[k]=(g.profile[k]??0)+v;
     if(seconds){
       g.substeps+=result.substeps;g.retries+=result.retries;g.unresolvedJ+=result.unresolvedJ;
       for(const m of meshes)for(const nodes of Object.values(m.contactNodes??{}))g.contactNodes+=nodes.size;
     }
     if(audit){
       record(g.state,[dt,outcome,result,meshes.map(m=>[m.id,m.p,m.prev,m.relaxedStrain,m.stepSeconds,
         m.refinement,m.refinementPhase,m.contactNodes,m.contactEstimate,m.tension]),seams,grips]);
       if(seconds)endpoint(g,api,meshes,shapes,seams,dt);
     }
   }
 };
}
function endpoint(g,api,meshes,shapes,seams,dt){
 // Never query a production hierarchy in a diagnostic. Freeze *both*
 // endpoints of each object. A final velocity history isn't a sweep.
 const copies=meshes.map(m=>({...m,prev:m.p,relaxedStrain:m.relaxedStrain?.slice()}));
 const frozen=shapes.filter(o=>o.segment).map(({id,segment:s})=>api.capsule(id,s.a,s.b,s.r));
 const trial={seamAdjacency:api.placementSeams(copies,seams).adjacency};
 const d=g.depth;
 function count(r){
   d.uncertain+=r.uncertain;
   for(const w of r.witnesses){
     d.hits++;d.maxDepthM=Math.max(d.maxDepthM,w.depth);
     record(g.fixed,[w.a.id,w.aIds,w.b.id,w.bIds,w.weights,w.normal,w.depth]);
   }
 }
 record(g.fixed,['interval',g.rows.length-1]);
 count(api.softContacts(copies,api.constraints,dt,undefined,trial,undefined,true));
 for(const m of copies){
   count(api.projectCapsules(m,frozen,api.constraints(m).inv,dt,undefined,true));
   for(const v of m.p)d.floorM=Math.max(d.floorM,m.material.thickness/2-v.y);
 }
 for(const {a,b} of seams){
   const x=api.binding(copies,a),y=api.binding(copies,b);
   if(x&&y)d.maxSeamGapM=Math.max(d.maxSeamGapM??0,x.p.distanceTo(y.p));
 }
}
globalThis[id]={measure,response,label:s=>{name=s;}};
registerHooks({load(url,context,next){
 const mod=next(url,context);
 const physics=url.endsWith('/web/textile_physics.js'),contact=audit&&url.endsWith('/web/textile_contact.js');
 const parity=url.endsWith('/benchmarks/textile_parity.mjs');
 if(!physics&&!contact&&!parity)return mod;
 let source=Buffer.from(mod.source).toString();
 const hook='globalThis[Symbol.for("textile measurement")]';
 function insert(anchor,extra){
   assert.equal(source.split(anchor).length,2,'Check probe anchor '+anchor);
   source=source.replace(anchor,anchor+extra);
 }
 if(parity)insert('function run(name,steps){',hook+'.label(name);');
 if(contact)insert('if(A.ids.length===1)report.vertexFace++;else report.edgeEdge++;',
   hook+'.response(A,B,w,n,toi,depth);');
 if(physics)source+='\nimport {capsule as frozenCapsule} from "./room_fabric.js";\nstepCloth='+hook+
   '.measure(stepCloth,{dt:()=>H,softContacts,projectCapsules,constraints,placementSeams,binding,capsule:frozenCapsule});';
 return {...mod,source};
}});
process.once('exit',code=>{
 if(!code&&!groups.size)throw Error('No stepCloth calls in this fixture');
 emit();
});
