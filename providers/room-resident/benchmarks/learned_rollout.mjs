// Offline workshop qualification only. A trace contains solver snapshots, never
// a live Room command or a source of sensory evidence.
import {createReadStream} from 'node:fs';
import {createInterface} from 'node:readline';
import {isDeepStrictEqual} from 'node:util';
import {once} from 'node:events';
import {Triangle} from 'three';
import {V, panel, unpack} from '../web/textile_mesh.js';
import {makeShell, shellEnergy} from '../web/textile_shell.js';
import {stepCloth, constraints} from '../web/textile_physics.js';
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
function penetration(m){
 const nearest=V();
 let depth=0;
 for(const f of m.faces){
   new Triangle(...f.map(i=>m.p[i])).closestPointToPoint(centre,nearest);
   depth=Math.max(depth,radius+m.material.thickness/2-nearest.distanceTo(centre));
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
 if(!Object.hasOwn(PRESETS,material)||!['drop','layers','cut','sphere'].includes(scene)||
    !Number.isFinite(pitch)||pitch<=0||!Number.isSafeInteger(count)||count<1)
   throw Error('capture MATERIAL drop|layers|cut|sphere STEPS PITCH_M');
 const base=swatch(material,pitch);
 const pieces=[base],shapes=[];
 if(scene==='layers')pieces.push({...base,id:'cloth-2',center:[.025,.21,.02],angle:.23});
 if(scene==='sphere')shapes.push(capsule('sphere',centre,centre,radius));
 const w=new Workshop({epoch:'qualification',seq:0,serial:pieces.length,pieces,
   tools:[],seams:[],holds:{},events:[]});
 const experiment={scene,material,pitch,dt:H};
 for(let frame=0;frame<=count;frame++){
   const start=performance.now();
   if(scene==='cut'&&frame===1&&!w.slice(V(-.16,.17,.013),V(.16,.17,.013),.01))
     throw Error('reference cut missed');
   if(frame)w.step({},shapes,null,0,'');
   const elapsed_ms=performance.now()-start;
   const line=encode({experiment,frame,elapsed_ms,state:w.snapshot()})+'\n';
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
 for(const key of ['id','root','parent','revision','material','fit','faces','uv'])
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
 const shells=[a,b].map(m=>makeShell(unpack(m)));
 for(const [k,shell] of shells.entries()){
   const stats=k?r.candidate:r.reference,energy=shellEnergy(shell,interval(shell.m,dt));
   stats.final_kinetic_J+=energy.kineticJ;stats.final_total_J+=energy.totalJ;
   if(r.experiment.scene==='sphere'){
     stats.max_sphere_penetration_m=Math.max(stats.max_sphere_penetration_m,penetration(shell.m));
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
   r.velocity_error2+=mass*distance(...v)**2;
   for(const [j,m] of [a,b].entries()){
     const s=j?r.candidate:r.reference;
     s.max_floor_penetration_m=Math.max(s.max_floor_penetration_m,m.material.thickness/2-m.p[i][1]);
   }
 }
 for(const {a:i,b:j} of shells[0].edges.values()){
   const rest=Math.hypot(a.uv[i][0]-a.uv[j][0],a.uv[i][1]-a.uv[j][1]);
   const lengths=[a,b].map(m=>distance(m.p[i],m.p[j]));
   r.max_edge_strain_error=Math.max(r.max_edge_strain_error,Math.abs(lengths[0]-lengths[1])/rest);
 }
 if(!isDeepStrictEqual(a.contacts,b.contacts))r.contact_mismatch_piece_steps++;
 if(a.contactEstimate&&b.contactEstimate){
   const diff=Math.abs(a.contactEstimate.forceN-b.contactEstimate.forceN);
   r.max_support_force_estimate_error_N=Math.max(r.max_support_force_estimate_error_N??0,diff);
   r.force_sample_count++;
 }
}
async function compare(reference,candidate=reference){
 const stream=path=>createInterface({input:createReadStream(path),crlfDelay:Infinity});
 const a=stream(reference),b=stream(candidate),it=b[Symbol.asyncIterator]();
 const stats=()=>({step_ms_total:0,max_floor_penetration_m:0,final_kinetic_J:0,final_total_J:0,peak_energy_gain_J:0,max_step_increase_J:0});
 const r={steps:0,reference:stats(),candidate:stats(),error2:0,velocity_error2:0,mass:0,
    max_position_error_m:0,max_edge_strain_error:0,contact_mismatch_piece_steps:0,
    grip_mismatch_steps:0,force_sample_count:0,reference_json_bytes:0};
 for await(const line of a){
   const next=await it.next();
   if(next.done)throw Error('short candidate rollout');
   const x=JSON.parse(line),y=JSON.parse(next.value);
   const dt=x.experiment.dt;
   if(!Number.isFinite(dt)||dt<=0||!isDeepStrictEqual(x.experiment,y.experiment)||
      (r.experiment&&!isDeepStrictEqual(r.experiment,x.experiment))||
      x.frame!==r.steps||y.frame!==r.steps||x.state.seq!==y.state.seq||
      x.state.epoch!==y.state.epoch)throw Error('unmatched experiment or time');
   r.experiment=x.experiment;
   if(!x.frame){
     if(!isDeepStrictEqual(x.state,y.state))throw Error('unmatched initial state');
     for(const m of byID(x.state).values())identity(m,m);
     for(const s of [r.reference,r.candidate]){
       if(r.experiment.scene==='sphere')s.max_sphere_penetration_m=0;
       s.initial_total_J=[...byID(x.state).values()].reduce((sum,m)=>
         sum+shellEnergy(makeShell(unpack(m)),interval(m,dt)).totalJ,0);
     }
     r.steps++;continue;
   }
   for(const [s,row] of [[r.reference,x],[r.candidate,y]]){
     if(!Number.isFinite(row.elapsed_ms)||row.elapsed_ms<0)throw Error('invalid elapsed time');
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
 const {mass,error2,velocity_error2,...report}=r;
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
