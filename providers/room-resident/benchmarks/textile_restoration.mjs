// Isolated inverse endpoint diagnostic. Use the same observer for both trees:
// node benchmarks/textile_restoration.mjs /path/to/provider
// The original flat reference and the folded-sheet resolution are retained.
// An imposed crossing makes this a reconstruction test, never a physical step.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {registerHooks} from 'node:module';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
const root=process.argv[2]?pathToFileURL(resolve(process.argv[2],'web')+'/'):new URL('../web/',import.meta.url);
const physics=new URL('textile_physics.js',root),source=readFileSync(physics,'utf8');
const calls=[],directions=createHash('sha256'),endpoints=createHash('sha256');
let assembled;
globalThis.__assemblyComplete=()=>{assembled=performance.now();};
globalThis.__restoreTrial=(solve,args)=>{
 const cpu=process.cpuUsage(),start=performance.now();
 const result=solve(...args),end=performance.now(),cost=process.cpuUsage(cpu);
 const [{diag},rows]=args;
 calls.push([rows.length,assembled-start,end-assembled,(cost.user+cost.system)/1000]);
 directions.update(diag).update(result);
 return result;
};
registerHooks({load(url,ctx,next){
 if(url!==physics.href)return next(url,ctx);
 const fn='function restorationDirection(',cg='let d=rhs.map(';
 assert(source.includes(fn)&&source.includes(cg));
 return {shortCircuit:true,format:'module',source:source.replace(fn,
   'function restorationDirection(...args){return globalThis.__restoreTrial(solveDirection,args)}\nfunction solveDirection(')
   .replace(cg,'globalThis.__assemblyComplete();'+cg)};
}});
const {V,panel}=await import(new URL('textile_mesh.js',root));
const {PRESETS}=await import(new URL('textile_presets.js',root));
const {stepCloth,constraints}=await import(physics);
const {shellEnergy}=await import(new URL('textile_shell.js',root));
const {staticSelfIntersections}=await import(new URL('textile_static_contact.js',root));
const pitch=1/64,material=PRESETS.kes_twill;
const m=panel({id:'fold',material,width:33*pitch,length:16*pitch,pitch,center:[0,0,0]});
for(const [i,[u,v]] of m.uv.entries()){
 const top=u>=17*pitch;
 m.p[i].set((top?33*pitch-u:u)-8*pitch,.5+(top?pitch:0),v-8*pitch);
 if(i===8*34+25)m.p[i].add(V(.001,-.06,.002));
 m.prev[i].copy(m.p[i]);
}
function snapshot(){
 const intersections=staticSelfIntersections([{id:m.id,p:m.p,prev:m.p,faces:m.faces,material}]);
 const energy=shellEnergy(constraints(m),1/45);
 endpoints.update(JSON.stringify([m.p,m.prev,m.relaxedStrain,energy,intersections]));
 return {intersections,energy};
}
const before=snapshot(),mem=process.memoryUsage(),cpu=process.cpuUsage(),start=performance.now();
const report=stepCloth([m],[],[],[],{reconstruct:true});
const wallMs=performance.now()-start,cost=process.cpuUsage(cpu),afterMem=process.memoryUsage();
const after=snapshot();
assert(before.intersections.proper>0&&after.intersections.proper===0);
assert(report.reconstructed&&report.substeps===0&&report.recovery.iterations===calls.length);
const latency=calls.map(([,assembly,solve])=>assembly+solve).sort((a,b)=>a-b);
const sum=i=>calls.reduce((s,c)=>s+c[i],0);
console.log(JSON.stringify({node:process.version,arch:process.arch,platform:process.platform,
 sourceSha256:createHash('sha256').update(source).digest('hex'),vertices:m.p.length,faces:m.faces.length,
 before,after,report,acceptedSeconds:0,wallMs,cpuMs:(cost.user+cost.system)/1000,
 heapDeltaBytes:afterMem.heapUsed-mem.heapUsed,bufferDeltaBytes:afterMem.arrayBuffers-mem.arrayBuffers,
 peakRssKiB:process.resourceUsage().maxRSS,assemblyMs:sum(1),krylovMs:sum(2),kernelCpuMs:sum(3),
 kernelLatencyMs:[.5,.95,.99].map(q=>latency[Math.ceil(q*latency.length)-1]),
 directionsSha256:directions.digest('hex'),endpointsSha256:endpoints.digest('hex'),
 fields:['rows','assemblyMs','krylovMs','cpuMs'],calls}));
