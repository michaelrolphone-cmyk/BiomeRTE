// From the provider root: node benchmarks/textile_broadphase.mjs 100
// Isolate a complete streaming BVH scan from contact response. The reference
// is the checkout's own scan and collect, with only the leaf consumer replaced.
// Native backends consume the same refitted tree, including skip links and order.
import {registerHooks} from 'node:module';
import {mkdtempSync,rmSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
const repeats=Number(process.argv[2]??100);
if(!Number.isSafeInteger(repeats)||repeats<1)throw Error('Expected a positive repeat count');
const web=file=>pathToFileURL(resolve('web',file+'.js')).href;
const hooks=registerHooks({load(url,ctx,next){
 const r=next(url,ctx);
 if(url!==web('textile_contact'))return r;
 const source=String(r.source),start=source.indexOf('function scan('),end=source.indexOf('function pairs(',start);
 if(start<0||end<0)throw Error('Recheck streaming scan instrumentation');
 return {...r,source:source+'\nexport {topology,refitSurface};\n'+
   'export const scanOnly=(()=>{function contact(q,n,emit){emit(q,n); }\n'+source.slice(start,end)+'\nreturn (a,b,emit)=>collect(a,b,true,null,emit);})();'};
}});
const {topology,refitSurface,scanOnly}=await import(web('textile_contact'));
hooks.deregister();
const {constraints,stepCloth}=await import(web('textile_physics'));
const {Sheet,capsule}=await import(web('room_fabric'));
const {V,unpack}=await import(web('textile_mesh'));
const {authoredTube}=await import(web('textile_shell'));
const {PRESETS}=await import(web('textile_presets'));
const clock=()=>performance.now();
function measure(fn){
 const samples=[];
 for(let i=0;i<=repeats;i++){
   const t=clock();fn();samples.push(clock()-t);
 }
 const cold=samples.shift();
 samples.sort((a,b)=>a-b);
 return [cold,...[.5,.95,.99,1].map(q=>samples[Math.ceil(q*repeats)-1])];
}
function sleeve(id,radius,material){
 const xyz=[];
 for(let row=0;row<=6;row++)for(let i=0;i<24;i++){
   const a=2*Math.PI*i/24;
   xyz.push(radius*Math.sin(a),.94-.18*(row/6),radius*Math.cos(a));
 }
 const {m}=authoredTube(xyz,24,6,[1,1,1],1,material);
 m.p=m.referenceP.map(p=>p.clone());m.prev=m.p.map(p=>p.clone());
 return Object.assign(m,{id,root:id,revision:0});
}
function run(name,meshes,shapes,seams=[]){
 const step=stepCloth(meshes,shapes,seams,[]);
 if(!step.checked)throw Error('Missing energy check');
 const start=clock();
 const owners=meshes.map(m=>{
   const {inv,edges}=constraints(m),o=topology(m,inv,edges);
   refitSurface(o,true);
   return o;
 });
 const [a,b=a]=owners,buildOrRefitMs=clock()-start;
 const queries=[...a.points,...a.edges],nodes=[],idx=new Map();
 function visit(n){
   idx.set(n,nodes.length);
   nodes.push(n);
   if(n.left){visit(n.left);visit(n.right);}
 }
 visit(b.triTree);visit(b.edgeTree);
 const Q=queries.length,N=nodes.length;
 if(Q*N>=2**32)throw Error('Pair IDs exceed uint32');
 // Exact integer identities in traversal order. A pooled typed output is used
 // by all consumers. No preallocation estimate limits the number of pairs.
 queries.forEach((q,i)=>q.queryIndex=i);
 nodes.forEach((n,i)=>n.nodeIndex=i);
 let ids=new Uint32Array(Q*16),count=0,vertexFace=0;
 const admit=(q,n)=>{
   if(count===ids.length){
     const grown=new Uint32Array(2*count);grown.set(ids);ids=grown;
   }
   ids[count++]=q.queryIndex*N+n.nodeIndex;
 };
 const jsMs=measure(()=>{count=0;scanOnly(a,b,admit);});
 for(const id of ids.subarray(0,count))if(id<a.points.length*N)vertexFace++;
 const box=new Float64Array((Q+N)*6),meta=new Int32Array((Q+N)*5),all=[...queries,...nodes];
 const topologyPackStart=clock();
 for(let i=0;i<all.length;i++){
   const t=all[i],query=i<Q,edge=query&&t.ids.length===2;
   const next=query?idx.get(edge?b.edgeTree:b.triTree):idx.get(t.next)??N;
   const order=query?(edge&&a===b?t.order:-1):t.order;
   // Interlayer query vertices cannot be incident to the other surface.
   const f=query&&a!==b?[-2,-2]:t.ids;
   meta.set([next,order,f?.[0]??-1,f?.[1]??-2,f?.[2]??-3],5*i);
 }
 const topologyPackMs=clock()-topologyPackStart;
 const boundsPackMs=measure(()=>{
   for(let i=0,j=0;i<all.length;i++){
     const n=all[i];box[j++]=n.x0;box[j++]=n.x1;box[j++]=n.y0;
     box[j++]=n.y1;box[j++]=n.z0;box[j++]=n.z1;
   }
 });
 if(!box.every(v=>Number.isFinite(Math.fround(v))))throw Error('Invalid bounds for float key');
 const input=Buffer.concat([new Uint32Array([Q,N,count,repeats]),meta,box,ids.subarray(0,count)]
   .map(x=>Buffer.from(x.buffer,x.byteOffset,x.byteLength)));
 const file=resolve(dir,'input');
 const t=clock();writeFileSync(file,input);
 const writeMs=clock()-t,startNative=clock();
 const result=JSON.parse(execFileSync(bin,[file],{encoding:'utf8'}));
 return {name,substeps:step.substeps,unresolvedJ:step.unresolvedJ,queries:Q,nodes:N,vertexFace,
   edgeEdge:count-vertexFace,snapshotSha256:createHash('sha256').update(input.subarray(0,12)).update(input.subarray(16)).digest('hex'),
   bytes:input.length,buildOrRefitMs,topologyPackMs,boundsPackMs,jsMs,writeMs,
   nativeProcessAllRepeatsMs:clock()-startNative,...result};
}
const dir=mkdtempSync(resolve(tmpdir(),'room-bvh-')),bin=resolve(dir,'probe');
try{
 const mac=process.platform==='darwin',source=fileURLToPath(new URL('textile_broadphase.mm',import.meta.url));
 const t=clock();
 execFileSync(mac?'xcrun':'c++',[...(mac?['clang++','-fobjc-arc','-framework','Foundation','-framework','Metal']:['-x','c++']),
   '-O3','-std=c++17',source,'-o',bin]);
 const compileMs=clock()-t;
 const a=sleeve('under',.055,PRESETS.jersey),b=sleeve('over',.05561,PRESETS.cotton);
 const layers=run('interlayer',[a,b],[capsule('body',V(0,.68,0),V(0,.94,0),.0541)],
   [0,12].map(u=>({a:{id:a.id,uv:[u,0]},b:{id:b.id,uv:[u,0]},slack:.00061})));
 const quilt=new Sheet().workshopCandidate('cloth-1',[]);
 if(!quilt.piece)throw Error(JSON.stringify(quilt.issues));
 const drape=run('quiltSelf',[unpack(quilt.piece)],[capsule('rail',V(-2.2,.5,-.8),V(-1.55,.5,-.8),.04)]);
 console.log(JSON.stringify({node:process.version,arch:process.arch,platform:process.platform,
   timingOrder:['first','median','p95','p99','max'],warmRepeats:repeats,compileMs,cases:[layers,drape]}));
}finally{rmSync(dir,{recursive:true,force:true});}
