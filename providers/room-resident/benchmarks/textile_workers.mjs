// Isolated scheduling experiment only. This fixture is deliberately disjoint
// throughout. Do not use this shortcut for articles that may meet or share a seam.
import {Worker,isMainThread,parentPort} from 'node:worker_threads';
import {once} from 'node:events';
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
const load=name=>import(pathToFileURL(resolve('web',name+'.js')));
const {panel,pack,unpack}=await load('textile_mesh');
const {stepCloth}=await load('textile_physics');
const {PRESETS}=await load('textile_presets');
const solve=meshes=>{
 const r=stepCloth(meshes,[],[],[]);
 if(!r.checked||r.merges)throw Error('fixture is no longer independent');
 return meshes;
};
if(!isMainThread){
 parentPort.on('message',data=>parentPort.postMessage(solve(data.map(unpack)).map(pack)));
 parentPort.postMessage('ready');
}else{
 const steps=90,ranks=xs=>[.5,.95,.99,1].map(q=>xs.sort((a,b)=>a-b)[Math.ceil(q*xs.length)-1]);
 // Include the cost of making Float32 payloads and copying return values.
 // The server, card and transport are absent. These arrays never enter physics.
 const samples=[],src=Float64Array.from({length:60000},(_,i)=>Math.sin(i));
 for(let i=0;i<110;i++){
   const start=performance.now(),out=Float32Array.from(src);
   const back=new Float64Array(out.subarray(0,30000));
   if(back[8]!==Math.fround(src[8]))throw Error('conversion');
   if(i>=10)samples.push(performance.now()-start);
 }
 console.log(JSON.stringify({packRoundTripMs:ranks(samples)}));
 let reference;
 for(const count of [0,2,4,0]){
   const workers=Array.from({length:count},()=>new Worker(new URL(import.meta.url)));
   try{
     await Promise.all(workers.map(w=>once(w,'message')));
     let cloth=Array.from({length:32},(_,i)=>panel({id:'scrap-'+i,width:.12,length:.08,pitch:.04,
       center:[i*.17,.018,0],material:[PRESETS.jersey,PRESETS.kes_twill,PRESETS.silk,PRESETS.cotton][i%4]}));
     const hash=createHash('sha256'),samples=[],cpu=process.cpuUsage();
     for(let t=0;t<steps;t++){
       const start=performance.now();
       if(!count)solve(cloth);
       else{
         const size=cloth.length/count;
         const chunks=await Promise.all(workers.map(async(w,i)=>{
           const result=once(w,'message');
           w.postMessage(cloth.slice(i*size,(i+1)*size).map(pack));
           return (await result)[0];
         }));
         cloth=chunks.flat().map(unpack);
       }
       samples.push(performance.now()-start);
       hash.update(JSON.stringify(cloth.map(m=>[m.p,m.prev,m.relaxedStrain,m.tension,m.contacts,m.contactEstimate,m.stepSeconds,m.refinement,m.refinementPhase])));
     }
     const used=process.cpuUsage(cpu),digest=hash.digest('hex');
     reference??=digest;
     if(digest!==reference)throw Error('state mismatch');
     console.log(JSON.stringify({workers:count,steps,digest,ms:ranks(samples),wallMs:samples.reduce((a,b)=>a+b),
       cpuMs:(used.system+used.user)/1000,rss:process.memoryUsage().rss}));
   }finally{await Promise.all(workers.map(w=>w.terminate()));}
 }
}
