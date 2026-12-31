import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {reduceDraft,denseBinding,installConstitutiveHistory} from '../web/adaptive_garment.js';
import {constraints,stepCloth,acceptedMaterialSubsteps,acceptedFineHistory,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240;
function panel(id,offset){
 const n=8,p=[],uv=[],faces=[];
 for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){p.push([offset+x*.01,.5+y*.01,0]);uv.push([x*.01,y*.01]);}
 for(let y=0;y<n;y++)for(let x=0;x<n;x++){const a=y*(n+1)+x,b=a+1,c=a+n+1,d=c+1;faces.push([a,b,d],[a,d,c]);}
 return {id,p,uv,faces,material:'cotton'};
}
const draft={panels:[panel('a',0),panel('b',.08)],seams:[{name:'seam',a:['a',Array.from({length:9},(_,i)=>8+9*i)],b:['b',Array.from({length:9},(_,i)=>9*i)]}]};
const reduced=reduceDraft(draft,PRESETS.cotton,.5),mesh=assemblePattern(reduced.draft,'sample',PRESETS.cotton),bound=denseBinding(draft,reduced,mesh,PRESETS.cotton);
const full=assemblePattern(draft,'sample',PRESETS.cotton);
constraints(full);const initial=full.relaxedStrain.map((_,i)=>.0001*Math.sin(i));installConstitutiveHistory(full,initial);
mesh.stepSeconds=dt;mesh.refinement=1;mesh.refinementPhase=1;
softContacts([mesh],constraints,dt,null,{},null,true);
const backend=process.argv.includes('--reference')?null:await variationalDevice();if(!process.argv.includes('--reference'))assert.ok(backend);
setVariationalDevice(backend);
const captureMaterialSubsteps=new Set([mesh.id]),deviceFineHistory=new Map([[mesh.id,bound.deviceHistoryDescriptor(full)]]);
const report=stepCloth([mesh],[],mesh.links,[],{dt,gravity:0,captureMaterialSubsteps,deviceFineHistory});
const receipts=report[acceptedMaterialSubsteps];
assert.ok(receipts.length>=2);
const exact=bound.advanceHistory(full,receipts.map(r=>({seconds:r.seconds,p:r.rows[0].p}))),native=report[acceptedFineHistory]?.get(mesh.id);
assert.deepEqual(full.relaxedStrain,initial);
let error=0;if(backend){
 assert.ok(native,JSON.stringify(backend.stats));assert.equal(native.length,exact.length);
 for(let i=0;i<native.length;i++)error=Math.max(error,Math.abs(native[i]-exact[i]));
 assert.ok(error<1e-12,error);assert.equal(backend.stats.fineReadbacks,1);
}
const held=full.relaxedStrain.slice(),p=mesh.p.map(v=>v.clone()),history=mesh.relaxedStrain.slice();
assert.throws(()=>stepCloth([mesh],[],mesh.links,[],{dt,gravity:0,captureMaterialSubsteps,deviceFineHistory,validateEndpoint(){throw RangeError('intentional postcondition rejection');}}),/intentional postcondition rejection/);
assert.deepEqual(full.relaxedStrain,held);assert.deepEqual(mesh.relaxedStrain,history);
for(let i=0;i<p.length;i++)assert.ok(mesh.p[i].equals(p[i]));
if(backend)assert.equal(backend.stats.faults,0,JSON.stringify(backend.stats));
// Compare the compact native transaction against independent original
// dense-history replay at the same physical accepted boundaries.
function compactRun(device,coupled,compact){
 setVariationalDevice(device);
 const articles=Array.from({length:coupled?2:1},(_,i)=>{
   const d=JSON.parse(JSON.stringify(draft));for(const panel of d.panels)for(const p of panel.p)p[2]+=.01*i;
   const reduced=reduceDraft(d,PRESETS.cotton,.5),coarse=assemblePattern(reduced.draft,'compact-'+i,PRESETS.cotton),binding=denseBinding(d,reduced,coarse,PRESETS.cotton),dense=assemblePattern(d,coarse.id,PRESETS.cotton);
   constraints(dense);const initial=dense.relaxedStrain.map((_,j)=>.0001*Math.sin(j+i));installConstitutiveHistory(dense,initial);
   coarse.stepSeconds=dt;coarse.refinement=2;coarse.refinementPhase=1;
   return {coarse,binding,dense,initial};
 });
 const meshes=articles.map(a=>a.coarse);softContacts(meshes,constraints,dt,null,{},null,true);
 const seam=coupled?[{a:{id:meshes[0].id,binding:{f:[0],w:[1]}},b:{id:meshes[1].id,binding:{f:[0],w:[1]}},slack:.011,stiffnessNPerM:80,boundaryJoin:true}]:[];
 const handles=[];
 const captureMaterialSubsteps=new Set(meshes.map(m=>m.id)),deviceFineHistory=new Map(articles.map(a=>[a.coarse.id,a.binding.deviceHistoryDescriptor(a.dense)]));
 const prior={...device?.stats},opts={dt,gravity:0,captureMaterialSubsteps,deviceFineHistory,compactDeviceFineHistory:compact};
 const r=stepCloth(meshes,[],[...meshes.flatMap(m=>m.links),...seam],handles,opts);
 const rows=(r.components??[r]).flatMap(c=>c[acceptedMaterialSubsteps]??[]);
 const dense=articles.map(a=>{
   const native=(r.components??[r]).map(c=>c[acceptedFineHistory]?.get(a.coarse.id)).find(Boolean);
   const samples=rows.flatMap(row=>row.rows.filter(m=>m.id===a.coarse.id).map(m=>({seconds:row.seconds,p:m.p})));
   assert.ok(samples.length>=4);assert.deepEqual(a.dense.relaxedStrain,a.initial);
   if(compact){assert.ok(native&&samples.every(x=>x.p===null),JSON.stringify({msg:"No compact genuine fine proof",coupled,r,hasNative:!!native,compactRows:samples.filter(x=>x.p===null).length,stats:device?.stats}));return native;}
   return a.binding.advanceHistory(a.dense,samples);
 });
 const p=meshes.map(m=>m.p.flatMap(v=>v.toArray())),history=meshes.map(m=>[...m.relaxedStrain]);
 const accepted=meshes.map(m=>({p:m.p.map(v=>v.clone()),prev:m.prev.map(v=>v.clone()),q:[...m.relaxedStrain]}));
 const dispatch=device&&{proposals:(device.stats.nativeOuterProposals??0)-(prior.nativeOuterProposals??0),
    coupled:(device.stats.coupledOuterProposals??0)-(prior.coupledOuterProposals??0),bytes:device.stats.replyBytes-prior.replyBytes,readbacks:device.stats.fineReadbacks-prior.fineReadbacks};
 if(compact){
   assert.throws(()=>stepCloth(meshes,[],[...meshes.flatMap(m=>m.links),...seam],handles,{...opts,validateEndpoint(){throw RangeError('compact endpoint rejected');}}),/compact endpoint rejected/);
   meshes.forEach((m,i)=>{assert.deepEqual(m.relaxedStrain,accepted[i].q);m.p.forEach((v,j)=>assert.ok(v.equals(accepted[i].p[j])));m.prev.forEach((v,j)=>assert.ok(v.equals(accepted[i].prev[j])));});
   articles.forEach(a=>assert.deepEqual(a.dense.relaxedStrain,a.initial));
 }
 return {p,history,dense,r,dispatch};
}
const compact=[];
if(backend)for(const coupled of [false,true]){
 const cpu=compactRun(null,coupled,false),native=compactRun(backend,coupled,true);
 let maxError=0;for(const key of ['p','history','dense'])cpu[key].forEach((v,i)=>v.forEach((x,j)=>maxError=Math.max(maxError,Math.abs(x-native[key][i][j]))));
 assert.ok(maxError<=1e-12,JSON.stringify({coupled,maxError}));assert.equal(native.dispatch.proposals,1);
 if(coupled)assert.equal(native.dispatch.coupled,1);
 compact.push({coupled,maxError,dispatch:native.dispatch,substeps:native.r.substeps});
}
setVariationalDevice(null);console.log(JSON.stringify({scope:'Physical reduced sewn chart with actual dense fine constitutive law and postcondition rollback',coarseFaces:mesh.faces.length,denseFaces:full.faces.length,substeps:receipts.length,unresolved:report.unresolvedJ,error,compact,device:backend?.stats}));
