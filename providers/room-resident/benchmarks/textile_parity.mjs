// Run from either Room checkout with the same script, Node and three version.
// node benchmarks/textile_parity.mjs 45 8 [--profile] [grasp skirt ...]
// First count is trajectory length, second is for skirt, layers and quilt.
// Timings include cold steps. Do not pool instrumented and plain samples.
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
import {createHash} from 'node:crypto';
import {createRequire} from 'node:module';
const fromWeb=file=>import(pathToFileURL(resolve('web',file+'.js')));
const {stepCloth,constraints}=await fromWeb('textile_physics');
const {shellEnergy,authoredTube}=await fromWeb('textile_shell');
const {V,panel,mass,unpack}=await fromWeb('textile_mesh');
const {PRESETS}=await fromWeb('textile_presets');
const {H,capsule,Sheet}=await fromWeb('room_fabric');
const {measureTactile}=await fromWeb('body_tactile');
const T=await import(pathToFileURL(createRequire(resolve('package.json')).resolve('three').replace(/three\.cjs$/,'three.module.js')));
const args=process.argv.slice(2),profiled=args.includes('--profile');
const [count='45',heavy='8',...names]=args.filter(x=>x!=='--profile');
for(const n of [count,heavy])if(!Number.isSafeInteger(+n)||+n<1)throw Error('Expected two positive counts');
const ranks=a=>{
 const b=[...a].sort((x,y)=>x-y);
 return [.5,.95,.99,1].map(q=>b[Math.ceil(q*b.length)-1]);
};
function tube(id,n,k,material,radius,length,pleated){
 const xyz=[];
 for(let row=0;row<=k;row++)for(let col=0;col<n;col++){
   const t=row/k,angle=2*Math.PI*col/n;
   // Catalogue fold frequency and flare around a circular test waist.
   const r=pleated?radius*(1.045+t*(.17+.05*(1+Math.cos(angle*18)))):radius;
   xyz.push(r*Math.sin(angle),.94-length*t,r*Math.cos(angle));
 }
 const {m}=authoredTube(xyz,n,k,[1,1,1],1,material);
 m.p=m.referenceP.map(p=>p.clone());m.prev=m.p.map(p=>p.clone());
 return Object.assign(m,{id,root:id,revision:0,stepSeconds:H});
}
function limb(i,length,radius,amplitude){
 const x=t=>amplitude*Math.sin(.4*t);
 const a=t=>V(x(t),.94-length,0),b=t=>V(x(t),.94,0);
 return capsule('body',a(i+1),b(i+1),radius,a(i),b(i));
}
const swatch=(id,x,y,material=PRESETS.jersey)=>panel({id,material,width:.12,length:.08,pitch:.04,center:[x,y,0]});
const scenarios={
 skirt(){
   const m=tube('pleats',72,12,PRESETS.jersey,.14,.25,true);
   const grips=Array.from({length:12},(_,i)=>({id:m.id,uv:m.uv[i*6],goal:m.p[i*6].clone(),stiffnessNPerM:10000}));
   return {meshes:[m],input:i=>({shapes:[limb(i,.32,.1459,.00035)],grips})};
 },
 layers(){
   const a=tube('under',24,6,PRESETS.jersey,.055,.18,false);
   const b=tube('over',24,6,PRESETS.cotton,.05561,.18,false);
   const seams=[0,12].map(u=>({a:{id:a.id,uv:[u,0]},b:{id:b.id,uv:[u,0]},slack:.00061}));
   return {meshes:[a,b],seams,input:i=>({shapes:[limb(i,.26,.0541,.0008)]})};
 },
 quilt(){
   // Preserve the authored, non-planar reference, including folded fringe.
   const check=new Sheet().workshopCandidate('cloth-1',[]);
   if(!check.piece)throw Error(JSON.stringify(check.issues));
   const rail=capsule('rail',V(-2.2,.5,-.8),V(-1.55,.5,-.8),.04);
   return {meshes:[unpack(check.piece)],input:()=>({shapes:[rail]})};
 },
 grasp(){
   const m=swatch('held',0,.2);
   const grips=[-1,1].map(sign=>({id:m.id,side:sign<0?'left':'right',uv:[.06+sign*.04,.04],
     goal:V(sign*.04,.2,0),capacityN:1,sign}));
   const release=Math.ceil(+count*2/3);
   return {meshes:[m],pads:grips,input:i=>{
     for(const h of grips)h.goal.x=h.sign*(.04+.003*Math.min(1,(i+1)/9));
     return {grips:i<release?grips:[]};
   }};
 },
 slide(){
   const m=swatch('slide',0,PRESETS.jersey.thickness/2);
   for(const p of m.prev)p.x-=.35*H;
   return {meshes:[m]};
 },
 scraps(){
   return {meshes:Array.from({length:32},(_,i)=>swatch('scrap-'+i,.17*i,.018,
     [PRESETS.jersey,PRESETS.kes_twill,PRESETS.silk,PRESETS.cotton][i%4]))};
 }
};
// Synthetic prescribed pad probes on the actual measured triangle path.
// These do not certify rig motion or the force on a living hand.
function tactile(m,pads){
 const parent=new T.Group(),root=new T.Group(),g=new T.BufferGeometry();
 const pos=new T.BufferAttribute(new Float32Array(m.p.length*3),3);
 g.setAttribute('position',pos);g.setIndex(m.faces.flat());
 const o=new T.Mesh(g);o.name=m.id;root.add(o);parent.add(root);
 const hands={L:{probes:[]},R:{probes:[]}},sim={root,list:[{o,cloth:true}],contact15:{hands}};
 for(const h of pads)for(const sign of [-1,1])
   hands[h.side==='left'?'L':'R'].probes.push({name:sign===1?'index':'thumb',tip:true,p:V(),r:.008/.0024,sign,h});
 return {
   sync(){
     m.p.forEach((p,i)=>pos.setXYZ(i,p.x,p.y,p.z));pos.needsUpdate=true;g.computeVertexNormals();
     for(const hand of Object.values(hands))for(const p of hand.probes){
       p.p.copy(p.h.goal);p.p.y+=p.sign*.0078;p.p.divideScalar(.0024);
     }
   },
   sense(){return measureTactile(sim);}
 };
}
function run(name,steps){
 const {meshes,seams=[],input=()=>({}),pads}=scenarios[name]();
 const probe=pads&&tactile(meshes[0],pads),history=createHash('sha256');
 const save=x=>history.update(JSON.stringify(x,(_,v)=>{
   if(typeof v==='number'&&!Number.isFinite(v))throw Error('Nonfinite physical value');
   if(v instanceof Set)return [...v];
   return v;
 }));
 const stats={},add=(k,v)=>(stats[k]??=[]).push(v);
 const vertices=meshes.reduce((n,m)=>n+m.p.length,0),kg=meshes.reduce((n,m)=>n+mass(m),0);
 const energy=()=>meshes.map(m=>shellEnergy(constraints(m),m.stepSeconds??H));
 let initialJ=0,peakJ=0,finalJ=0,peakBendingJ=0,peakStrain=0,peakDepthM=0,peakSlipM=0,peakGripN=0;
 let peakSeamExtensionM=0,peakSupportN=0,positiveJ=0,substeps=0,retries=0,overlaps=0,heldSteps=0;
 let wallMs=0,cpuMs=0,peakHeap=0,peakRss=0,contactSteps=0;
 const first=meshes[0],x0=first.p[0].x;
 for(const e of energy())initialJ+=e.totalJ;
 peakJ=initialJ;
 save([meshes,seams]);
 const started=performance.now();
 for(let i=0;i<steps;i++){
   const {shapes=[],grips=[]}=input(i);
   save([shapes.map(s=>s.segment),grips]);
   const profile=profiled?{detail:true}:undefined;
   const cpu=process.cpuUsage(),before=performance.now();
   const r=stepCloth(meshes,shapes,seams,grips,{profile});
   const elapsed=performance.now()-before,used=process.cpuUsage(cpu);
   wallMs+=elapsed;cpuMs+=(used.user+used.system)/1000;add('stepMs',elapsed);
   if(profile)for(const [k,v] of Object.entries(profile))if(typeof v==='number')add(k,v);
   if(!r.checked)throw Error('Skipped work check');
   positiveJ+=r.unresolvedJ;substeps+=r.substeps;retries+=r.retries;
   const e=energy();
   finalJ=e.reduce((sum,x)=>sum+x.totalJ,0);
   peakJ=Math.max(peakJ,finalJ);peakBendingJ=Math.max(peakBendingJ,e.reduce((sum,x)=>sum+x.bendingJ,0));
   if(grips.length)heldSteps++;
   for(const g of grips){peakGripN=Math.max(peakGripN,g.forceEstimateN);peakSlipM=Math.max(peakSlipM,g.slipM);}
   for(const s of seams)peakSeamExtensionM=Math.max(peakSeamExtensionM,s.strain);
   if(meshes.some(m=>Object.keys(m.contacts).length||m.contactEstimate.forceN>0))contactSteps++;
   for(const m of meshes){
     peakStrain=Math.max(peakStrain,m.tension);peakSupportN=Math.max(peakSupportN,m.contactEstimate.forceN);
     const skin=m.material.thickness*.5;
     for(const p of m.p)peakDepthM=Math.max(peakDepthM,skin-p.y);
     for(const {segment:{a,b,r}} of shapes){
       const axis=new T.Line3(a,b),q=V();
       for(const p of m.p)peakDepthM=Math.max(peakDepthM,skin+r-p.distanceTo(axis.closestPointToPoint(p,true,q)));
     }
   }
   let touch;
   if(probe){
     const start=performance.now();probe.sync();const ready=performance.now();
     touch=probe.sense();add('meshMs',ready-start);add('tactileMs',performance.now()-ready);
     if(touch.status!=='measured')throw Error('No probe results');
     overlaps+=touch.contacts.length;
   }
   save([meshes,seams,grips,r,e,touch]);
   const mem=process.memoryUsage();peakHeap=Math.max(peakHeap,mem.heapUsed);peakRss=Math.max(peakRss,mem.rss);
 }
 const speed=Math.sqrt(meshes.reduce((sum,m)=>sum+m.p.reduce((s,p,i)=>s+p.distanceToSquared(m.prev[i])/m.stepSeconds**2,0),0)/vertices);
 const ys=first.p.map(p=>p.y);
 return {name,steps,vertices,kg,profiled,node:process.version,sha256:history.digest('hex'),simulatedS:steps*H,
   coldMs:stats.stepMs[0],warmMs:ranks(stats.stepMs.slice(1)),wallMs,cpuMs,withDiagnosticsMs:performance.now()-started,peakHeap,peakRss,substeps,retries,
   order:'median p95 p99 max',stats:Object.fromEntries(Object.entries(stats).map(([k,v])=>[k,ranks(v)])),
   physics:{initialJ,peakJ,finalJ,positiveJ,peakBendingJ,peakStrain,finalStrain:Math.max(...meshes.map(m=>m.tension)),
     peakVertexDepthM:peakDepthM,finalRmsSpeedMPerS:speed,firstVertexDxM:first.p[0].x-x0,
     firstArticleHeightM:Math.max(...ys)-Math.min(...ys),peakSeamExtensionM,peakGripN,peakSlipM,peakSupportN,
     contactSteps,heldSteps,probeOverlaps:probe?overlaps:null}};
}
for(const name of names.length?names:['slide','scraps','grasp','quilt','layers','skirt']){
 if(!Object.hasOwn(scenarios,name))throw Error('Unknown scenario '+name);
 const steps=+(['layers','quilt','skirt'].includes(name)?heavy:count);
 try{console.log(JSON.stringify(run(name,steps)));}
 catch(error){console.error(JSON.stringify({name,steps,failed:error.message,detail:error.detail}));process.exitCode=1;}
}
