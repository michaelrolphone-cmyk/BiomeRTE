// Bedding and Workshop have one material owner, including both position
// samples, every branch variable, cuts and held addresses. A coarser trial
// is disposable. Only a work- and contact-checked dense endpoint can commit.
import {Box3} from 'three';
import {V,mass} from './textile_mesh.js';
import {H} from './room_fabric.js';
import {binding,constraints,stepClothSteps,sweepStart,acceptedMaterialSubsteps,acceptedFineHistory} from './textile_physics.js';
import {endShell,shellEnergy} from './textile_shell.js';
import {projectCapsules,softContacts,kinematicSurfaceContacts} from './textile_contact.js';
import {bindSewnChart} from './wardrobe_textiles.js';
import {installConstitutiveHistory,projectConstitutiveHistory} from './adaptive_garment.js';
import {protectedNodes,lodPolicy} from './physical_lod.js';
import {interactiveContactReceipt} from './physical_lod.js';

const readings=new WeakMap(),grids=new WeakMap();
export const roomTextileResolution=m=>readings.get(m);
export function recordRoomFull(m,mode){
 readings.set(m,{id:m.id,mode,faces:m.faces.length,sourceFaces:m.faces.length,massErrorKg:0,impulseErrorNs:0});
}
const copy=row=>row.map(p=>p.clone());
const signed=([a,b,c],uv)=>(uv[b][0]-uv[a][0])*(uv[c][1]-uv[a][1])-(uv[c][0]-uv[a][0])*(uv[b][1]-uv[a][1]);
const chart=m=>({...m,faceCharts:new Map(m.faces.map(f=>[f,{panel:m.id,uv:f.map(i=>m.uv[i]),material:m.material}]))});
// Cache material-space eligibility only. Every pose re-evaluates the
// physical and attention tests. Cuts install new UV and face arrays.
function grid(m){
 const saved=grids.get(m.faces);
 if(saved?.uv===m.uv)return saved;
 const rings=m.p.map(()=>[]),{neighbors}=constraints(m),choices=[];
 for(const f of m.faces)for(const i of f)rings[i].push(f);
 let minSquared=Infinity;
 for(const [i,around] of rings.entries()){
   if(around.length!==6||neighbors[i].size!==6)continue;
   const ring=[...neighbors[i]],pairs=[];
   for(const a of ring)for(const b of ring){
     if(a>=b)continue;
     const x=m.uv[b][0]-m.uv[a][0],y=m.uv[b][1]-m.uv[a][1],d=x*x+y*y;
     if(!(d>0)||Math.abs(signed([a,i,b],m.uv))>64*Number.EPSILON*d)continue;
     const t=((m.uv[i][0]-m.uv[a][0])*x+(m.uv[i][1]-m.uv[a][1])*y)/d;
     if(!(t>0&&t<1))continue;
     if(around.some(f=>!f.includes(a)&&signed(f,m.uv)*signed(f.map(j=>j===i?a:j),m.uv)<=0))continue;
     pairs.push({a,b,t,d});minSquared=Math.min(minSquared,d);
   }
   if(pairs.length)choices.push({i,ring,pairs:pairs.sort((a,b)=>a.d-b.d)});
 }
 const data={choices,minSquared,uv:m.uv};grids.set(m.faces,data);return data;
}
function fixed(m,links,shapes,attention,extra,dt){
 const required=new Set(extra);
 for(const h of links)if(h.id===m.id){
   const site=binding([m],h);
   if(!site||site.samples)return null;
   for(const i of site.f)required.add(i);
 }
 const next=V(),sweep=new Box3(),rigid=shapes.filter(o=>!o.segment);
 // Preserve tension fronts even if both previous positions are stationary.
 // Projected material edges may change length due to fit. Check strain in
 // the existing shell's fitted rest frame, independent of eye direction.
 const shell=constraints(m);
 shellEnergy(shell,m.stepSeconds??dt);
 for(const t of shell.tris){
   if(t.e.some(e=>Math.abs(e)*Math.sqrt(2*t.A)>m.material.thickness/2))
     for(const i of t.face)required.add(i);
 }
 for(const [i,p] of m.p.entries()){
   next.subVectors(p,m.prev[i]).multiplyScalar(dt/(m.stepSeconds??dt)).add(p);
   next.y-=9.81*dt*dt;
   sweep.setFromPoints([p,next]).expandByScalar(m.material.thickness/2);
   if(sweep.min.y<=0||rigid.some(o=>!o.bounds||o.bounds.intersectsBox(sweep)))required.add(i);
 }
 // The blade samples, pad and shaft may sweep through a whole triangle
 // without getting close to its vertices. Include their swept broad phase.
 const bounds=shapes.filter(x=>x.segment).map(x=>x.bounds);
 for(const {kind,p} of attention.points??[])if(kind==='construction'||kind==='touch'||kind==='intent')
   bounds.push(new Box3().setFromCenterAndSize(V(...p),V().setScalar(2*m.material.thickness)));
 if(bounds.length){
   const box=new Box3();
   for(const f of m.faces){
     box.makeEmpty();for(const i of f)box.expandByPoint(m.p[i]).expandByPoint(m.prev[i]);
     if(bounds.some(b=>!b||box.intersectsBox(b)))for(const i of f)required.add(i);
   }
 }
 return protectedNodes(m,attention,[...required]);
}

// Remove only independent *interior* sites on a regular material grid.
// This keeps every original edge on the outside of the patch, including
// the two separate lips of a slit at the same UV. A directed convex fan
// has no hanging nodes and cannot change which material component is held.
export function roomReduction(m,links,shapes,attention,extra=[],dt=H){
 const {spacingM,mode}=lodPolicy(attention,m);
 if(mode!=='adaptive'||m.faceCharts||m.creases||m.periodU||m.requireClearance||m.worldStart||m.faces.length<6)return;
 const {choices,minSquared}=grid(m);
 if(spacingM*spacingM<minSquared)return;
 const locked=fixed(m,links,shapes,attention,extra,dt);
 if(!locked||locked.size===m.p.length)return;
 const redirect=new Map(),blocked=new Set(),half=m.material.thickness/2,delta=V();
 for(const {i,ring,pairs} of choices){
   if(blocked.has(i)||locked.has(i)||ring.some(v=>locked.has(v)))continue;
   for(const {a,b,t,d} of pairs){
     if(d>spacingM*spacingM)break;
     const error=row=>delta.copy(row[a]).lerp(row[b],t).distanceTo(row[i]);
     if(error(m.p)>half||error(m.prev)>half||m.referenceP&&error(m.referenceP)>half)continue;
     redirect.set(i,a);
     for(const j of ring)blocked.add(j);
     break;
   }
 }
 if(!redirect.size)return;
 const sites=[],index=[];
 for(let i=0;i<m.p.length;i++)if(!redirect.has(i)){index[i]=sites.length;sites.push(i);}
 const faces=[];
 for(const f of m.faces){
   const g=f.map(i=>index[redirect.get(i)??i]);
   if(g[0]!==g[1]&&g[1]!==g[2]&&g[2]!==g[0])faces.push(g);
 }
 const trial={...m,faces,uv:sites.map(i=>m.uv[i]),p:sites.map(i=>m.p[i].clone()),prev:sites.map(i=>m.prev[i].clone()),
   referenceP:m.referenceP&&sites.map(i=>m.referenceP[i]),relaxedStrain:undefined,inactiveStrain:undefined,contactNodes:{}};
 const massErrorKg=Math.abs(mass(trial)-mass(m));
 // A curved rest chart can lose area when replaced by chords. Reject
 // more material error than one thickness-square. The retained mass
 // and all energy and momentum checks use the original rest surface.
 if(massErrorKg>m.material.density*m.material.thickness**2+128*Number.EPSILON*mass(m))return;
 if(m.relaxedStrain?.some(x=>x!==0)){
   const target=chart(trial);
   projectConstitutiveHistory(chart(m),target);
   trial.relaxedStrain=target.relaxedStrain;
 }
 const bound=bindSewnChart({pattern:m,used:redirect.keys()},m.p,{...trial,sites});
 const rows=Array(m.p.length);
 for(const f of faces)for(const [j,k] of f.entries()){
   const i=sites[k];
   rows[i]??={dense:i,f,weights:f.map((_,a)=>Number(a===j)),detail:[0,0,0]};
 }
 for(const [i,r] of bound.bindings)rows[i]={dense:i,...r};
 const draw=(field,out)=>{
   for(const [k,i] of sites.entries())out[i].copy(field[k]);
   bound.draw(field,(i,p)=>out[i].copy(p));
 };
 const previous=copy(m.prev);
 draw(trial.prev,previous);
 const residual=new Map();
 for(const i of redirect.keys()){
   const v=previous[i].sub(m.prev[i]).divideScalar(m.stepSeconds??H);
   if(v.length()*dt>half)return;
   residual.set(i,v);
 }
 const dense={...m,p:copy(m.p),prev:copy(m.prev),relaxedStrain:m.relaxedStrain?.slice()};
 return {m,trial,dense,sites,index,rows,draw,residual,massErrorKg,start:copy(m.p)};
}
function momentum(m,dt){
 const {inv}=constraints(m),value=V(),v=V();
 for(let i=0;i<inv.length;i++)if(inv[i])value.addScaledVector(v.subVectors(m.p[i],m.prev[i]),1/(inv[i]*(m.stepSeconds??dt)));
 return value;
}
function energy(m,dt){
 return shellEnergy(constraints(m),m.stepSeconds??dt).totalJ;
}
function refine(message,m,indices){
 const error=new RangeError(message);error.resolution={m,indices};throw error;
}
function transfer(plan,component,dt){
 const {trial,dense,m,draw,residual}=plan,s=constraints(dense);
 const native=component[acceptedFineHistory]?.get(m.id);
 if(native)installConstitutiveHistory(dense,native);
 else if(m.relaxedStrain){
   let t=0;
   for(const step of component[acceptedMaterialSubsteps]??[]){
     const sample=step.rows.find(r=>r.id===m.id);
     if(step.from!==t||!sample?.p)refine('incomplete-history',m);
     draw(sample.p,dense.p);endShell(s,step.seconds);t=step.to;
   }
   if(t!==1)refine('incomplete-history',m);
 }
 draw(trial.p,dense.p);draw(trial.prev,dense.prev);dense.stepSeconds=trial.stepSeconds;
 // Restore the unrepresented velocity component in the accepted interval's
 // units. Transfer the actual impulse, compensating only on reduced sites.
 let kilograms=0;
 for(const [i,v] of residual){
   dense.prev[i].addScaledVector(v,-dense.stepSeconds);kilograms+=1/s.inv[i];
 }
 const expected=momentum(trial,dt).add(plan.offset);
 const correction=expected.clone().sub(momentum(dense,dt)).divideScalar(kilograms);
 if(!(correction.length()*dt<=m.material.thickness/2))refine('impulse',m);
 for(const i of residual.keys())dense.prev[i].addScaledVector(correction,-dense.stepSeconds);
 plan.impulseErrorNs=expected.distanceTo(momentum(dense,dt));
 const change=energy(dense,dt)-energy(trial,dt)-plan.energyOffset;
 if(!Number.isFinite(change+plan.impulseErrorNs))refine('nonfinite-transfer',m);
 dense.tension=s.tris.reduce((x,t)=>Math.max(x,t.e[0],t.e[1]),0);
 return change;
}
function audit(plans,meshes,shapes,dt){
 const probes=meshes.map(m=>{
   const a=plans.get(m);
   return {...(a?.dense??m),prev:a?.start??m.p.map((_,i)=>sweepStart(m,i,V()))};
 });
 const check=r=>{
   if(r.uncertain)refine('uncertain-contact');
   for(const w of r.witnesses)for(const [owner,ids] of [[w.a,w.aIds],[w.b,w.bIds]]){
     const m=meshes[probes.indexOf(owner)],a=plans.get(m);
     if(a&&ids.some(i=>a.residual.has(i)))refine('swept-contact',m,ids);
   }
 };
 check(softContacts(probes,constraints,dt,null,{},null,true,true));
 const q=V(),box=new Box3();
 for(const [j,m] of meshes.entries()){
   const a=plans.get(m);if(!a)continue;
   const probe=probes[j];
   // Every untouched primitive was already swept in the solver. Audit
   // the original faces and all their edges where a DOF was omitted.
   // This also attributes an uncertain hit to the actual changed region.
   const patch={...probe,faces:m.faces.filter(f=>f.some(i=>a.residual.has(i)))};
   const caps=projectCapsules(patch,shapes,constraints(probe).inv,dt,null,true,true);
   if(caps.uncertain)refine('uncertain-capsule',m);
   if(caps.witnesses.length)refine('capsule',m,caps.witnesses.flatMap(w=>w.a===patch?w.aIds:w.bIds));
   const support=[];
   for(const i of a.residual.keys()){
     const from=a.start[i],to=probe.p[i];box.setFromPoints([from,to]);
     if(to.y<=m.material.thickness/2||shapes.some(o=>!o.segment&&(!o.bounds||o.bounds.intersectsBox(box))&&o.project(q.copy(to),from)))
       support.push(i);
   }
   if(support.length)refine('support',m,support);
 }
}
function publish(a){
 const {m,trial,dense,sites}=a;
 for(const [j,p] of m.p.entries()){p.copy(dense.p[j]);m.prev[j].copy(dense.prev[j]);}
 installConstitutiveHistory(m,dense.relaxedStrain);
 m.tension=dense.tension;
 for(const k of ['stepSeconds','refinement','refinementPhase','contacts','contactEstimate'])m[k]=trial[k];
 if(m.contactNodes)m.contactNodes=Object.fromEntries(Object.entries(trial.contactNodes).map(([id,set])=>[id,new Set([...set].map(i=>sites[i]))]));
}
function remap(h,byId){
 const plan=byId.get(h.id);
 return plan&&h.binding?{...h,binding:{...h.binding,f:h.binding.f.map(i=>plan.index[i])}}:h;
}
export function* roomTextileSteps(meshes,shapes,seams,handles,options={},attention={},starts=new Map()){
 const policy=lodPolicy(attention),dt=options.dt??H;
 const meta={mode:policy.mode,spacingM:policy.spacingM,prepareMs:0,validationMs:0,discardedMs:0,retries:[]};
 if(policy.mode==='interactive'&&meshes.every(m=>lodPolicy(attention,m).mode==='interactive'&&m.form==='bedding'&&m.revision===0)&&!seams.length&&!options.validateEndpoint&&!options.reconstruct&&!options.physicalContact&&options.adaptive!==false){
   const report=yield* stepClothSteps(meshes,shapes,seams,handles,{...options,passes:policy.passes,interactive:true,adaptive:false,
     interactiveEndpoint:()=>interactiveContactReceipt(meshes,null,shapes,dt,{constraints,kinematicSurfaceContacts,softContacts,projectCapsules},policy.skinSpacingM)});
   for(const m of meshes)recordRoomFull(m,'interactive');
   return report;
 }
 const active=policy.mode==='adaptive'&&!options.validateEndpoint&&!options.reconstruct&&
   !options.physicalContact&&options.adaptive!==false&&(options.gravity??9.81)===9.81;
 const skip=new Set(),extra=new Map(),links=[...seams.flatMap(s=>[s.a,s.b]),...handles];
 for(;;){
   const start=performance.now(),plans=new Map(),byId=new Map();
   if(active)for(const m of meshes)if(!skip.has(m)){
     let a;
     try{a=roomReduction(m,links,shapes,attention,extra.get(m),dt);}
     catch(e){if(!(e instanceof RangeError))throw e;meta.retries.push(e.message);}
     if(!a)continue;
     a.offset=momentum(m,dt).sub(momentum(a.trial,dt));
     a.energyOffset=energy(m,dt)-energy(a.trial,dt);
     plans.set(m,a);byId.set(m.id,a);
   }
   const dynamic=meshes.map(m=>plans.get(m)?.trial??m);
   const inputs=handles.map(h=>remap(h,byId));
   const joins=seams.map(h=>({...h,a:remap(h.a,byId),b:remap(h.b,byId)}));
   const fine=new Map();
   for(const {m,rows,dense} of plans.values())if(m.relaxedStrain)
     fine.set(m.id,{identity:rows,dense,rows,initial:m.relaxedStrain});
   meta.prepareMs+=performance.now()-start;
   let result;
   try{
     if(!plans.size)result=yield* stepClothSteps(meshes,shapes,seams,handles,options);
     else result=yield* stepClothSteps(dynamic,shapes,joins,inputs,{...options,
       captureMaterialSubsteps:new Set(fine.keys()),deviceFineHistory:fine,compactDeviceFineHistory:true,
       validateEndpoint(report){
         const begin=performance.now();
         try{
           for(const component of report.components??[report]){
             const members=component.ids?.map(id=>byId.get(id)).filter(Boolean)??[...plans.values()];
             let difference=0;
             for(const a of members)difference+=transfer(a,component,dt);
             if(members.length){
               const residual=component.netWorkResidualJ+difference;
               if(!(residual<=component.workToleranceJ))refine('dense-work',members[0].m);
               component.netWorkResidualJ=residual;
             }
           }
           audit(plans,meshes,shapes,dt);
         }finally{meta.validationMs+=performance.now()-begin;}
       }});
   }catch(e){
     if(!plans.size||!e.resolution&&!(e instanceof RangeError&&e.detail))throw e;
     const {m,indices}=e.resolution??{};
     meta.retries.push(e.message);meta.discardedMs+=performance.now()-start;
     if(m&&indices&&!extra.has(m))extra.set(m,indices);
     else if(m)skip.add(m);
     else for(const mesh of plans.keys())skip.add(mesh);
     continue;
   }
   for(const a of plans.values()){publish(a);starts.set(a.m,a.start);}
   if(plans.size){
     for(const component of result.components??[result]){delete component[acceptedMaterialSubsteps];delete component[acceptedFineHistory];}
     for(const [rows,old] of [[inputs,handles],[joins,seams]])rows.forEach((h,j)=>{
       for(const key of ['forceEstimateN','slipM','strain'])if(h[key]!==undefined)old[j][key]=h[key];
     });
   }
   meta.meshes=meshes.map(m=>{
     const a=plans.get(m),r={id:m.id,mode:lodPolicy(attention,m).mode,faces:a?.trial.faces.length??m.faces.length,sourceFaces:m.faces.length,
       massErrorKg:a?.massErrorKg??0,impulseErrorNs:a?.impulseErrorNs??0};
     readings.set(m,r);return r;
   });
   if(active)Object.defineProperty(result,'physicalLOD',{value:meta});
   return result;
 }
}
