import assert from 'node:assert/strict';
import {panel,cut,V} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {sceneSolver} from '../web/textile_view.js';
import {runScene} from '../web/textile_async.js';
import {LocalPhysicalDriver} from '../web/textile_local_trial.js';
import {constraints} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
const owner={roomRevision:'neutral-room',physicalEpoch:'neutral-epoch',actionId:'actual-neutral-step'},dt=1/45;
const events=[];
const request=(domain,q)=>fetch(process.env.LOCAL_PHYSICAL_FIXTURE,{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer '+(process.env.LOCAL_PHYSICAL_AUTH??'neutral-local-fixture')},body:JSON.stringify({...q,domain})}).then(r=>r.json());
const makeDriver=domain=>new LocalPhysicalDriver(async q=>{
 // Explicit serial fixture proves both real kernels when the actual Mac
 // cannot retain two declared envelopes. This does not alter production.
 if(process.env.LOCAL_PHYSICAL_SERIAL==='1'&&q.kind==='local-physical-propose'){
   const other=domain==='room'?crossDriver:driver,otherDomain=domain==='room'?'cross':'room';
   if(other.session){const key=other.session;other.invalidate(false);await request(otherDomain,{kind:'local-physical-close',session:key});}
 }
 return request(domain,q);
},e=>events.push({...e,domain}));
const driver=makeDriver('room'),crossDriver=makeDriver('cross');
async function run(local,reject=false){
 const make=(id,y)=>panel({id,width:.08,length:.06,center:[0,y,0],pitch:.015,material:PRESETS.cotton});
 const room=cut(make('source',.5),V(-.06,.5,0),V(.06,.5,0),V(0,1,0),.02,()=> 'child');
 const rig=[make('worn',.5003)];let commits=0,presents=0;
 const contactAlias=rig[0].contactNodes={};const contactsAlias=rig[0].contacts={};
 const pose={textileSurfaces:()=>({meshes:rig,commit:()=>{commits++;assert.equal(rig[0].contactNodes,contactAlias);assert.equal(rig[0].contacts,contactsAlias);return !reject;}})};
 for(const m of [...room,...rig]){m.stepSeconds=dt;m.contactNodes??={};constraints(m);}
 const reports=[];rig[0].worldStart=rig[0].p.map(v=>v.clone());
 for(let i=0;i<2;i++){
  const frame=await runScene(yieldCheck=>sceneSolver(pose,yieldCheck,local?{localDriver:driver,crossDriver,owner}:null)(room,[],[],[],{dt,gravity:0,preferIterations:true}),()=>{presents++;});
  assert.ok(frame.checked&&!frame.rejected);
  reports.push({accepted:frame.checked,unresolvedJ:frame.unresolvedJ,netJ:frame.netWorkResidualJ,toleranceJ:frame.workToleranceJ,substeps:frame.substeps,rigContact:frame.rigContact});
 }
 return {rows:[...room,...rig].map(m=>({p:m.p.flatMap(v=>v.toArray()),prev:m.prev.flatMap(v=>v.toArray()),history:[...(m.relaxedStrain??[])],contacts:m.contacts,nodes:Object.fromEntries(Object.entries(m.contactNodes??{}).map(([k,v])=>[k,[...v]]))})),reports,commits,presents};
}
const cpu=await run(false),metal=await run(true);
assert.equal(events.filter(e=>e.mode==='local-device').length,2,JSON.stringify(events));assert.equal(events.filter(e=>e.mode==='local').length,0,JSON.stringify(events));assert.ok(events.some(e=>e.mode==='local-device-cross-clock'),JSON.stringify(events));assert.equal(cpu.commits,metal.commits);for(const [i,r] of cpu.reports.entries())assert.ok(Math.abs(r.unresolvedJ-metal.reports[i].unresolvedJ)<=1e-25);
assert.ok(cpu.commits>0,'No actual cross-clock contact');
let error=0;for(const [i,x] of cpu.rows.entries()){assert.deepEqual(x.contacts,metal.rows[i].contacts);assert.deepEqual(x.nodes,metal.rows[i].nodes);for(const k of ['p','prev','history'])x[k].forEach((v,j)=>error=Math.max(error,Math.abs(v-metal.rows[i][k][j])));}
assert.ok(error<1e-12,error);
driver.invalidate();crossDriver.invalidate();
const cpuRejected=await run(false,true),deviceRejected=await run(true,true);
for(const [i,x] of cpuRejected.rows.entries()){const y=deviceRejected.rows[i];assert.deepEqual(x.contacts,y.contacts);assert.deepEqual(x.nodes,y.nodes);for(const k of ["p","prev","history"])x[k].forEach((v,j)=>assert.ok(Math.abs(v-y[k][j])<=1e-12));}
assert.equal(cpuRejected.commits,deviceRejected.commits);
assert.ok(deviceRejected.reports.some(x=>x.rigContact?.accepted===false));
driver.invalidate();crossDriver.invalidate();
console.log(JSON.stringify({scope:'Actual room sceneSolver cut fragments with real cross-clock rig contact; native room and contact-only candidates, original writeback, rejection and aliases',geometryError:error,commits:metal.commits,events,reports:metal.reports,presents:metal.presents,cpuReports:cpu.reports,rejectedCommits:deviceRejected.commits}));
