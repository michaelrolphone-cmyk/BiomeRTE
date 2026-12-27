// Offline workshop qualification only. A trace contains solver snapshots, never
// a live Room command or a source of sensory evidence.
import {createReadStream} from 'node:fs';
import {createInterface} from 'node:readline';
import {isDeepStrictEqual} from 'node:util';
import {once} from 'node:events';
import {Triangle} from 'three';
import {V, panel, unpack} from '../web/textile_mesh.js';
import {makeShell, shellEnergy} from '../web/textile_shell.js';
import {stepCloth, constraints, binding} from '../web/textile_physics.js';
import {Workshop} from '../web/textile_shop.js';
import {PRESETS} from '../web/textile_presets.js';
import {H, capsule} from '../web/room_fabric.js';

function encode(value){
 return JSON.stringify(value,(_k,v)=>{
   if(typeof v==='number'&&!Number.isFinite(v))throw Error('unstable rollout');
   return v;
 });
}
const centre=V(0,.05,0),radius=.055;
function swatch(name,pitch){
 return {width:.30,length:.24,pitch,id:'cloth-1',material:PRESETS[name],center:[0,.17,0]};
}
function sphereAt(scene,frame){
 return scene==='sweep'?V(.045*Math.sin(2*Math.PI*frame*H),.05,0):centre;
}
function penetration(m,centrePoint=centre){
 const nearest=V();
 let depth=0;
 for(const f of m.faces){
   new Triangle(...f.map(i=>m.p[i])).closestPointToPoint(centrePoint,nearest);
   depth=Math.max(depth,radius+m.material.thickness/2-nearest.distanceTo(centrePoint));
 }
 return depth;
}

// Test the native solver before treating its trajectory as a reference target.
// Compare equal physical durations, recording energy after *every* substep.
function convergence(material='cotton'){
 if(!Object.hasOwn(PRESETS,material))throw Error('unknown material');
 const shapes=[capsule('sphere',centre,centre,radius)];
 for(const [n,passes] of [[1,6],[1,24],[2,6],[4,6],[8,6],[16,8],[32,8]]){
   const m=panel(swatch(material,.04)),shell=constraints(m),dt=H/n;
   const initial_J=shellEnergy(shell,dt).totalJ;
   let peak_J=initial_J,max_strain=0,max_depth_m=0,step_ms=0;
   for(let i=0;i<n*30;i++){
     const start=performance.now();
     stepCloth([m],shapes,[],[],{dt,passes,adaptive:false});
     step_ms+=performance.now()-start;
     peak_J=Math.max(peak_J,shellEnergy(shell,m.stepSeconds??dt).totalJ);
     max_strain=Math.max(max_strain,m.tension);
     max_depth_m=Math.max(max_depth_m,penetration(m));
   }
   console.log(encode({material,n,passes,dt,initial_J,peak_J,max_strain,max_depth_m,step_ms}));
 }
}
async function capture(material='cotton',scene='drop',steps='90',spacing='0.04'){
 const pitch=Number(spacing),count=Number(steps);
 if(!Object.hasOwn(PRESETS,material)||!['drop','layers','cut','sphere','stitched','sweep'].includes(scene)||
    !Number.isFinite(pitch)||pitch<=0||!Number.isSafeInteger(count)||count<1)
   throw Error('capture MATERIAL drop|layers|cut|sphere|stitched|sweep STEPS PITCH_M');
 const base=swatch(material,pitch);
 const pieces=[base],shapes=[];
 if(scene==='layers')pieces.push({...base,id:'cloth-2',center:[.025,.21,.02],angle:.23});
 if(scene==='stitched')pieces.push({...base,id:'cloth-2',center:[0,.172,0]});
 if(scene==='sphere')shapes.push(capsule('sphere',centre,centre,radius));
 const w=new Workshop({epoch:'qualification',seq:0,serial:pieces.length,pieces,
   tools:[],seams:[],holds:{},events:[]});
 if(scene==='stitched'&&!w.stitch({id:'needle',thread:1},V(.01,.171,0)))throw Error('missed test stitch');
 const experiment={scene,material,pitch,dt:H};
 for(let frame=0;frame<=count;frame++){
   let motion;
   if(scene==='sweep'){
     const current=sphereAt(scene,frame),previous=sphereAt(scene,Math.max(frame-1,0));
     motion={previous:previous.toArray(),current:current.toArray(),radius};
     shapes[0]=capsule('sphere',current,current,radius,previous,previous);
   }
   const start=performance.now();
   if(scene==='cut'&&frame===1&&!w.slice(V(-.16,.17,.013),V(.16,.17,.013),.01))
     throw Error('reference cut missed');
   if(frame)w.step({},shapes,null,0,'');
   const elapsed_ms=performance.now()-start;
   const line=encode({experiment,frame,motion,elapsed_ms,state:w.snapshot()})+'\n';
   if(!process.stdout.write(line))await once(process.stdout,'drain');
 }
}

function validPoints(p,n){
 return p?.length===n&&p.every(x=>Array.isArray(x)&&x.length===3&&x.every(Number.isFinite));
}
function distance(x,y){return Math.hypot(x[0]-y[0],x[1]-y[1],x[2]-y[2]);}
function byID(state){
 const pieces=new Map(state.pieces.map(m=>[m.id,m]));
 if(!pieces.size||pieces.size!==state.pieces.length)throw Error('empty or duplicate piece IDs');
 return pieces;
}
function identity(a,b){
 for(const key of ['id','root','parent','revision','material','fit','anchor','article','faces','uv','mass','referenceP','periodU'])
   if(!isDeepStrictEqual(a[key],b[key]))throw Error('unmatched '+key+' on '+a.id);
 for(const m of [a,b]){
   if(!validPoints(m.p,a.uv.length)||!validPoints(m.prev,a.uv.length))
     throw Error('invalid coordinates on '+a.id);
 }
}
function interval(m,dt){
 const h=m.stepSeconds??dt;
 if(!(Number.isFinite(h)&&h>0))throw Error('invalid velocity interval');
 return h;
}
function assess(a,b,dt,r){
 identity(a,b);
 if(a.relaxedStrain||b.relaxedStrain){
   for(const m of [a,b])if(!Array.isArray(m.relaxedStrain)||m.relaxedStrain.length!==3*m.faces.length||
      !m.relaxedStrain.every(Number.isFinite))throw Error('invalid strain history on '+m.id);
   a.relaxedStrain.forEach((v,i)=>r.max_history_error=Math.max(r.max_history_error??0,Math.abs(v-b.relaxedStrain[i])));
 }
 const shells=[a,b].map(m=>makeShell(unpack(m)));
 for(const [k,shell] of shells.entries()){
   const stats=k?r.candidate:r.reference,energy=shellEnergy(shell,interval(shell.m,dt));
   stats.final_kinetic_J+=energy.kineticJ;stats.final_total_J+=energy.totalJ;
   if(['sphere','sweep'].includes(r.experiment.scene)){
     stats.max_sphere_penetration_m=Math.max(stats.max_sphere_penetration_m,penetration(shell.m,sphereAt(r.experiment.scene,r.steps)));
   }
 }
 for(const [i,inverse] of shells[0].inv.entries()){
   if(!(inverse>0&&Number.isFinite(inverse)))throw Error('invalid rest mass');
   const mass=1/inverse;
   const error=distance(a.p[i],b.p[i]);
   r.error2+=mass*error**2;
   r.mass+=mass;
   r.max_position_error_m=Math.max(r.max_position_error_m,error);
   const v=[a,b].map(m=>m.p[i].map((x,k)=>(x-m.prev[i][k])/interval(m,dt)));
   const velocityError=distance(...v);
   r.velocity_error2+=mass*velocityError**2;
   r.max_velocity_error_m_s=Math.max(r.max_velocity_error_m_s,velocityError);
   for(const [j,m] of [a,b].entries()){
     const s=j?r.candidate:r.reference;
     s.max_floor_penetration_m=Math.max(s.max_floor_penetration_m,m.material.thickness/2-m.p[i][1]);
   }
 }
 // The distance between UVs is not the fitted rest length on authored
 // curved cloth. Each local chart has |grad N_k| = opposite length / (2A).
 for(const {face,A,u,v} of shells[0].tris)for(let k=0;k<3;k++){
   const i=face[(k+1)%3],j=face[(k+2)%3],rest=2*A*Math.hypot(u[k],v[k]);
   const lengths=[a,b].map(m=>distance(m.p[i],m.p[j]));
   r.max_edge_strain_error=Math.max(r.max_edge_strain_error,Math.abs(lengths[0]-lengths[1])/rest);
 }
 if(!isDeepStrictEqual(a.contacts,b.contacts))r.contact_mismatch_piece_steps++;
 if(a.contactEstimate||b.contactEstimate){
   const diff=Math.abs(nonnegative(a.contactEstimate?.forceN)-nonnegative(b.contactEstimate?.forceN));
   r.max_support_force_estimate_error_N=Math.max(r.max_support_force_estimate_error_N??0,diff);
   r.force_sample_count++;
 }
}
// Physical inputs are compared separately from solved values. Never infer
// seam extension from the candidate's claimed reaction or a stale receipt.
function seamMetrics(state){
 const meshes=state.seams.length?state.pieces.map(unpack):[];
 const result=new Map();
 for(const link of state.seams){
   const {a,b,forceEstimateN,strain,...properties}=link;
   const A=binding(meshes,a),B=binding(meshes,b);
   if(!A||!B||!link.id||result.has(link.id))throw Error('invalid seam binding');
   const extension=Math.max(0,A.p.distanceTo(B.p)-link.slack);
   const energy=.5*(link.stiffnessNPerM??850)*extension**2;
   const attachment=({id,uv})=>({id,uv});
   result.set(link.id,{identity:{...properties,a:attachment(a),b:attachment(b)},
     extension,energy,forceEstimateN});
 }
 return result;
}
function assessSeams(a,b,r){
 const left=seamMetrics(a),right=seamMetrics(b);
 if(left.size!==right.size)throw Error('unmatched seam count');
 for(const [id,x] of left){
   const y=right.get(id);
   if(!y||!isDeepStrictEqual(x.identity,y.identity))throw Error('unmatched seam '+id);
   for(const [stats,link] of [[r.reference,x],[r.candidate,y]]){
     stats.final_total_J+=link.energy;
     stats.max_seam_extension_m=Math.max(stats.max_seam_extension_m??0,link.extension);
     stats.max_seam_force_estimate_N=Math.max(stats.max_seam_force_estimate_N??0,nonnegative(link.forceEstimateN));
   }
   r.max_seam_extension_error_m=Math.max(r.max_seam_extension_error_m??0,Math.abs(x.extension-y.extension));
   r.max_seam_force_estimate_error_N=Math.max(r.max_seam_force_estimate_error_N??0,
     Math.abs(nonnegative(x.forceEstimateN)-nonnegative(y.forceEstimateN)));
   r.seam_sample_count++;
 }
}
function nonnegative(x){
 if(!Number.isFinite(x)||x<0)throw Error('invalid or missing measurement');
 return x;
}
function distribution(values){
 values.sort((a,b)=>a-b);
 const at=q=>values[Math.ceil(values.length*q)-1];
 return {median:at(.50),p95:at(.95),p99:at(.99),max:at(1),
         mean:values.reduce((a,b)=>a+b,0)/values.length};
}
const stages=['graph','transfer','inference','correction','fallback','native','render'];
function sample(s,row){
 const {elapsed_ms,profile,state:{observation:{integration}}}=row;
 if(!Number.isFinite(elapsed_ms)||elapsed_ms<0)throw Error('invalid elapsed time');
 s.samples.push(elapsed_ms);
 if(integration){
   if(integration.checked)s.work_checked_steps++;
   s.positive_residual_J+=nonnegative(integration.unresolvedJ);
   s.work_bound_J+=nonnegative(integration.workBoundJ);
   s.substeps+=nonnegative(integration.substeps);
   s.retries+=nonnegative(integration.retries);
   s.iteration_retries+=nonnegative(integration.iterationRetries);
 }else s.missing_integration_steps++;
 // Optional disjoint wall-time spans. Rendering is outside elapsed_ms.
 if(profile===undefined)return;
 if(typeof profile.fell_back!=='boolean')throw Error('missing fallback decision');
 let total=0;
 for(const name of stages){
   const ms=nonnegative(profile[name]);
   (s.stageSamples[name]??=[]).push(ms);
   if(name!=='render')total+=ms;
 }
 if(total>elapsed_ms+1e-9||(!profile.fell_back&&profile.fallback>0))
   throw Error('inconsistent stage timings');
 (s.stageSamples.end_to_end??=[]).push(elapsed_ms+profile.render);
 s.fallbacks+=Number(profile.fell_back);
}
function finish(s,steps,dt){
 const {samples,stageSamples,fallbacks,...result}=s;
 result.step_ms=distribution(samples);
 result.simulated_s=steps*dt;
 result.wall_s=s.step_ms_total/1000;
 result.simulation_to_wall=result.wall_s?result.simulated_s/result.wall_s:null;
 result.stages_ms=null;result.fallback_rate=null;
 if(stageSamples.end_to_end){
   if(stageSamples.end_to_end.length!==steps)throw Error('incomplete stage timings');
   result.stages_ms=Object.fromEntries(Object.entries(stageSamples).map(([k,v])=>[k,distribution(v)]));
   result.fallback_rate=fallbacks/steps;
 }
 return result;
}
async function compare(reference,candidate=reference){
 const stream=path=>createInterface({input:createReadStream(path),crlfDelay:Infinity});
 const a=stream(reference),b=stream(candidate),it=b[Symbol.asyncIterator]();
 const stats=()=>({samples:[],stageSamples:{},fallbacks:0,work_checked_steps:0,missing_integration_steps:0,
    positive_residual_J:0,work_bound_J:0,substeps:0,retries:0,iteration_retries:0,
    step_ms_total:0,max_floor_penetration_m:0,final_kinetic_J:0,final_total_J:0,
    peak_energy_gain_J:0,max_step_increase_J:0});
 const r={steps:0,reference:stats(),candidate:stats(),error2:0,velocity_error2:0,mass:0,
    max_position_error_m:0,max_velocity_error_m_s:0,max_total_energy_error_J:0,
    max_edge_strain_error:0,contact_mismatch_piece_steps:0,
    grip_mismatch_steps:0,touch_mismatch_steps:0,seam_sample_count:0,force_sample_count:0,reference_json_bytes:0};
 for await(const line of a){
   const next=await it.next();
   if(next.done)throw Error('short candidate rollout');
   const x=JSON.parse(line),y=JSON.parse(next.value);
   const dt=x.experiment.dt;
   if(!Number.isSafeInteger(x.state.seq)||!Number.isFinite(dt)||dt<=0||!isDeepStrictEqual(x.experiment,y.experiment)||
      (r.experiment&&!isDeepStrictEqual(r.experiment,x.experiment))||
      x.frame!==r.steps||y.frame!==r.steps||x.state.seq!==y.state.seq||
      x.state.epoch!==y.state.epoch||!isDeepStrictEqual(x.motion,y.motion)||
      !isDeepStrictEqual(x.state.tools,y.state.tools))throw Error('unmatched experiment or time');
   r.experiment=x.experiment;
   if(x.experiment.scene==='sweep'){
     const expected={previous:sphereAt('sweep',Math.max(0,x.frame-1)).toArray(),
                     current:sphereAt('sweep',x.frame).toArray(),radius};
     if(dt!==H||!isDeepStrictEqual(x.motion,expected))throw Error('invalid sphere motion');
   }
   if(!x.frame){r.epoch=x.state.epoch;r.seq=x.state.seq;}
   if(x.state.epoch!==r.epoch||x.state.seq!==r.seq+x.frame)throw Error('discontinuous sequence');
   if(!x.frame){
     if(!isDeepStrictEqual(x.state,y.state))throw Error('unmatched initial state');
     for(const m of byID(x.state).values())identity(m,m);
     for(const s of [r.reference,r.candidate]){
       if(['sphere','sweep'].includes(r.experiment.scene))s.max_sphere_penetration_m=0;
       s.initial_total_J=[...byID(x.state).values()].reduce((sum,m)=>
         sum+shellEnergy(makeShell(unpack(m)),interval(m,dt)).totalJ,0);
       for(const link of seamMetrics(x.state).values())s.initial_total_J+=link.energy;
     }
     r.steps++;continue;
   }
   for(const [s,row] of [[r.reference,x],[r.candidate,y]]){
     sample(s,row);
     s.prior_J=x.frame===1?s.initial_total_J:s.final_total_J;
     s.step_ms_total+=row.elapsed_ms;s.final_kinetic_J=s.final_total_J=0;
   }
   r.reference_json_bytes+=Buffer.byteLength(line)+1;
   const left=byID(x.state),right=byID(y.state);
   if(left.size!==right.size)throw Error('different piece counts');
   for(const [id,m] of left){
     if(!right.has(id))throw Error('missing piece '+id);
     assess(m,right.get(id),dt,r);
   }
   assessSeams(x.state,y.state,r);
   r.max_total_energy_error_J=Math.max(r.max_total_energy_error_J,
      Math.abs(r.reference.final_total_J-r.candidate.final_total_J));
   if(!isDeepStrictEqual(x.state.observation.touches,y.state.observation.touches))r.touch_mismatch_steps++;
   for(const s of [r.reference,r.candidate]){
     s.max_step_increase_J=Math.max(s.max_step_increase_J,s.final_total_J-s.prior_J);
     delete s.prior_J;
     s.peak_energy_gain_J=Math.max(s.peak_energy_gain_J,s.final_total_J-s.initial_total_J);
   }
   if(!isDeepStrictEqual(x.state.holds,y.state.holds))r.grip_mismatch_steps++;
   r.steps++;
 }
 if(!(await it.next()).done)throw Error('long candidate rollout');
 if(--r.steps<=0||!(r.mass>0))throw Error('empty rollout');
 r.reference=finish(r.reference,r.steps,r.experiment.dt);
 r.candidate=finish(r.candidate,r.steps,r.experiment.dt);
 const {mass,error2,velocity_error2,epoch,seq,...report}=r;
 report.end_to_end_saving_ms_per_step=null;
 if(r.reference.stages_ms&&r.candidate.stages_ms&&
    !r.reference.missing_integration_steps&&!r.candidate.missing_integration_steps)
   report.end_to_end_saving_ms_per_step=r.reference.stages_ms.end_to_end.mean-r.candidate.stages_ms.end_to_end.mean;
 report.mass_weighted_rms_position_m=Math.sqrt(error2/mass);
 report.mass_weighted_rms_velocity_m_s=Math.sqrt(velocity_error2/mass);
 const output=reference===candidate?
   {experiment:r.experiment,steps:r.steps,...r.reference,json_bytes:r.reference_json_bytes}:report;
 console.log(encode(output));
}

const [action,...args]=process.argv.slice(2);
if(action==='convergence')convergence(...args);
else if(action==='capture')await capture(...args);
else if(action==='summary'&&args.length===1)await compare(...args);
else if(action==='compare'&&args.length===2)await compare(...args);
else throw Error('convergence MATERIAL | capture MATERIAL SCENE STEPS PITCH_M | summary TRACE.jsonl | compare REFERENCE.jsonl CANDIDATE.jsonl');
