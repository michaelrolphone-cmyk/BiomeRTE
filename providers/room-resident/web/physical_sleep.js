// A sleeping physical island retains its accepted position, velocity,
// strain history and clocks. This is admission of a *known equilibrium*,
// never replacement geometry, a new accepted step or attention gating.
import {Box3,Vector3} from 'three';
const H=1/45;
export const DEFAULT_SLEEP_PROFILE=Object.freeze({
  quietSeconds:12*H, driftM:.00025, peakOuterSpeedMps:.010,
  rmsOuterSpeedMps:.001, bulkVelocityMps:.010, historyDrift:.001,
  peakOuterThickness:.15,rmsOuterThickness:.025,windowPeakThickness:.25,windowRmsThickness:.05
});
export function sleepProfile(overrides={}){
  const p={...DEFAULT_SLEEP_PROFILE,...overrides};
  if(Object.keys(p).some(k=>!Object.hasOwn(DEFAULT_SLEEP_PROFILE,k)||!Number.isFinite(p[k])||p[k]<=0))
    throw RangeError('Invalid physical equilibrium profile');
  return Object.freeze(p);
}
export function islandBounds(meshes,tools=[],horizon=0){
  const box=new Box3(),v=new Vector3();
  for(const m of meshes){
    const skin=m.material?.thickness/2||0;
    const b=new Box3();
    for(const row of [m.p,m.prev,m.worldStart])for(const p of row??[])b.expandByPoint(p);
    if(!b.isEmpty())box.union(b.expandByScalar(skin));
  }
  for(const t of tools){
    if(!t.p?.every(Number.isFinite)||!t.size?.every(Number.isFinite))continue;
    const p=v.fromArray(t.p),radius=Math.hypot(...t.size)/2+(Math.abs(t.bottom)||0);
    const size=new Vector3(2*radius,2*radius,2*radius);
    box.union(new Box3().setFromCenterAndSize(p,size));
    if(horizon>0){
      const predicted=p.clone().addScaledVector(new Vector3(t.vx??0,t.vy??0,t.vz??0),horizon);
      box.union(new Box3().setFromCenterAndSize(predicted,size));
      predicted.y-=9.81*horizon*horizon;box.union(new Box3().setFromCenterAndSize(predicted,size));
    }
  }
  return box;
}
// Contact graph proof: internal self-contact alone cannot support a falling
// island. A stitched panel can inherit support through the real join graph.
export function supportedIsland(meshes,tools=[],seams=[],contacts=m=>Object.keys(m.contacts??{})){
 const ids=new Set(meshes.map(m=>m.id)),edges=new Map(meshes.map(m=>[m.id,new Set()])),supported=new Set();
 const toolIds=new Set(tools.map(t=>t.id));
 if(tools.some(t=>!t.p?.every(Number.isFinite)||!t.size?.every(Number.isFinite)||!Number.isFinite(t.vy??0)||Math.abs(t.vy??0)>=.001))return false;
 for(const m of meshes){
   for(const c of contacts(m)){
     if(c===m.id||c==='self'||c==='selfContact')continue;
     if(ids.has(c)){edges.get(m.id).add(c);edges.get(c).add(m.id);}
     else if(!toolIds.has(c)||tools.some(t=>t.id===c&&Math.abs(t.vy??0)<.001))supported.add(m.id);
   }
 }
 for(const seam of seams){
   const a=seam.a?.id,b=seam.b?.id;
   if(edges.has(a)&&edges.has(b)){edges.get(a).add(b);edges.get(b).add(a);}
 }
 for(const id of supported)for(const next of edges.get(id))supported.add(next);
 return supported.size===meshes.length;
}
function snapshot(meshes,tools){
 return {meshes:meshes.map(m=>({id:m.id,revision:m.revision??0,points:m.p.map(p=>p.toArray()),
   strain:Array.from(m.relaxedStrain??[]),material:m.material?.name??null,faces:m.faces?.length??0,thickness:m.material?.thickness??0})),
   tools:tools.map(t=>({id:t.id,p:[...t.p],yaw:t.yaw??0,feedLeft:t.feedLeft??0}))};
}
function distribution(values){
 if(!values.length)return {peak:0,rms:0,p50:0,p95:0,p99:0};
 const sorted=values.slice().sort((a,b)=>a-b),at=q=>sorted[Math.min(sorted.length-1,Math.floor(q*sorted.length))];
 return {peak:sorted.at(-1),rms:Math.sqrt(values.reduce((s,v)=>s+v*v,0)/values.length),p50:at(.5),p95:at(.95),p99:at(.99)};
}
function difference(a,b){
 if(!a||!b||a.meshes.length!==b.meshes.length||a.tools.length!==b.tools.length)return null;
 const rows=[],all=[],strainValues=[];
 for(let i=0;i<a.meshes.length;i++){
   const x=a.meshes[i],y=b.meshes[i];
   if(x.id!==y.id||x.revision!==y.revision||x.faces!==y.faces||x.material!==y.material||x.thickness!==y.thickness||
      x.points.length!==y.points.length||x.strain.length!==y.strain.length)return null;
   const values=x.points.map((v,j)=>Math.hypot(...v.map((c,k)=>c-y.points[j][k])));
   if(values.some(v=>!Number.isFinite(v)))return null;
   for(const d of values)all.push(d);
   rows.push({id:x.id,thickness:x.thickness,...distribution(values)});
   for(let j=0;j<x.strain.length;j++)strainValues.push(Math.abs(x.strain[j]-y.strain[j]));
 }
 for(let i=0;i<a.tools.length;i++){
   const x=a.tools[i],y=b.tools[i];if(x.id!==y.id||x.yaw!==y.yaw||x.feedLeft!==y.feedLeft)return null;
   const d=Math.hypot(...x.p.map((v,k)=>v-y.p[k]));
   if(!Number.isFinite(d))return null;all.push(d);rows.push({id:x.id,thickness:0,peak:d,rms:d});
 }
 if(strainValues.some(v=>!Number.isFinite(v)))return null;
 const history=distribution(strainValues);return {...distribution(all),rows,strain:history.peak,history};
}
function within(d,p,dt,window=false){
 // Compare constitutive history as a rate over actual accepted time.
 if(!d||d.history.rms>p.historyDrift*dt/H)return false;
 return d.rows.every(r=>r.peak<=Math.max(window?p.driftM:p.peakOuterSpeedMps*dt,
   r.thickness*(window?p.windowPeakThickness:p.peakOuterThickness))&&
   r.rms<=Math.max(window?p.driftM:p.rmsOuterSpeedMps*dt,
   r.thickness*(window?p.windowRmsThickness:p.rmsOuterThickness)));
}
export class PhysicalIslandSleep{
 constructor(profile={}){this.profile=sleepProfile(profile);this.reset();this.previousBounds=new Map();this.key=null;}
 reset(reason='unknown'){this.elapsed=0;this.anchor=null;this.energyAnchor=null;this.sleeping=false;this.reason=reason;}
 invalidate(){this.reset('new authority');this.previousBounds.clear();this.key=null;}
 // Compare only collision closures that can physically meet this island.
 // Include the previous and current bounds so that a rigid support removed
 // from beneath it, or a moving obstacle crossing between samples, wakes.
 environment(bounds,shapes,describe,extra=null){
   const next=new Map(),rows=[],ordinals=new Map();let uncertain=false;
   for(const s of shapes){
     const ord=ordinals.get(s.id)||0;ordinals.set(s.id,ord+1);const id=JSON.stringify([s.id,ord]);
     if(!s.bounds?.isBox3){uncertain=true;continue;}
     const b=s.bounds.clone(),prior=this.previousBounds.get(id);
     if(b.isEmpty())continue;if(![...b.min.toArray(),...b.max.toArray()].every(Number.isFinite)){uncertain=true;continue;}
     next.set(id,b);
     if(!b.intersectsBox(bounds)&&!(prior&&prior.clone().union(b).intersectsBox(bounds)))continue;
     const d=describe(s);
     if(!d){uncertain=true;continue;}
     rows.push([id,d]);
   }
   this.previousBounds=next;
   const key=uncertain?null:JSON.stringify([rows,extra]);
   const changed=key===null||key!==this.key;
   if(changed)this.reset(uncertain?'unknown collision dependency':'relevant collision changed');
   this.key=key;
   return changed;
 }
 before(meshes,tools=[]){return snapshot(meshes,tools);}
 observe(before,meshes,{tools=[],dt=H,supported=true,active=false,report=null,kineticSpeed=null,energy=null}={}){
   const p=this.profile;
   // A failed candidate proves no elapsed equilibrium. Nonzero potential
   // or elastic energy by itself is not evidence of motion.
   if(this.key===null||active||!supported||report?.accepted===false||!report?.checked||
      (report?.unresolvedJ??0)>Math.max(0,report?.workToleranceJ??0)||!Number.isFinite(dt)||dt<=0){
     this.reset('active, unsupported or unaccepted');return false;
   }
   const after=snapshot(meshes,tools),step=difference(before,after);
   let speed2=0,n=0;
   for(const m of meshes){
      const h=m.stepSeconds??dt;if(!Number.isFinite(h)||h<=0){this.reset('invalid sample');return false;}
      for(let i=0;i<m.p.length;i++){const v=m.p[i].distanceToSquared(m.prev[i])/(h*h);speed2+=v;n++;}
   }
   for(const t of tools){speed2+=(t.vx??0)**2+(t.vy??0)**2+(t.vz??0)**2;n++;}
   const bulk=kineticSpeed??Math.sqrt(speed2/Math.max(1,n));
   // Raw last *inner* substep velocity may contain constraint chatter.
   // Bound outer accepted travel over the whole window, and also bulk
   // kinetic motion; an unsupported object near the apex cannot qualify.
   this.measurement={step,bulkVelocityMps:Number.isFinite(bulk)?bulk:null};
   if(!within(step,p,dt)||!Number.isFinite(bulk)||bulk>p.bulkVelocityMps){
     this.reset('measured material movement');return false;
   }
   if(!this.anchor){this.anchor=before;this.energyAnchor=energy;}
   if(energy&&this.energyAnchor){
     const drift=Math.abs(energy.storedJ-this.energyAnchor.storedJ);
     this.measurement.storedEnergyDriftJ=drift;
     const tolerance=Math.max(p.driftM,...meshes.map(m=>(m.material?.thickness??0)*p.windowRmsThickness));
     if(!Number.isFinite(drift)||drift>energy.massKg*9.81*tolerance){
       this.reset('material energy still evolving');return false;
     }
   }
   const window=difference(this.anchor,after);this.measurement.window=window;
   if(!within(window,p,this.elapsed+dt,true)){this.reset('equilibrium window drift');return false;}
   this.elapsed+=dt;this.sleeping=this.elapsed+Number.EPSILON>=p.quietSeconds;
   this.reason=this.sleeping?'accepted equilibrium':'measuring equilibrium';
   return this.sleeping;
 }
 sameProfile(value){return !!value&&Object.keys(value).length===Object.keys(this.profile).length&&Object.entries(this.profile).every(([k,v])=>value[k]===v);}
 checkpoint(){return {version:1,profile:this.profile,key:this.key,elapsed:this.elapsed,sleeping:this.sleeping,anchor:this.anchor,energyAnchor:this.energyAnchor,reason:this.reason,measurement:this.measurement??null,
   previousBounds:Array.from(this.previousBounds,([id,b])=>[id,b.min.toArray(),b.max.toArray()])};}
 restoreCheckpoint(row){
   if(!row||row.version!==1||!this.sameProfile(row.profile)||!Number.isFinite(row.elapsed)||row.elapsed<0)
     throw RangeError('Invalid physical island history');
   this.key=row.key;this.elapsed=row.elapsed;this.sleeping=row.sleeping===true&&row.elapsed>=this.profile.quietSeconds;
   this.anchor=row.anchor;this.energyAnchor=row.energyAnchor??null;this.reason=row.reason;this.measurement=row.measurement;
   this.previousBounds=new Map(row.previousBounds.map(([id,min,max])=>[id,new Box3(new Vector3(...min),new Vector3(...max))]));
 }
 certificate(){
   return this.sleeping&&this.key!==null?{version:1,environment:this.key,profile:this.profile,quietSeconds:this.elapsed}:null;
 }
 restore(proof){
   if(!proof||proof.version!==1||this.key===null||proof.environment!==this.key||
      !this.sameProfile(proof.profile)||!Number.isFinite(proof.quietSeconds)||
      proof.quietSeconds<this.profile.quietSeconds)return false;
   this.elapsed=proof.quietSeconds;this.sleeping=true;this.reason='restored accepted equilibrium';return true;
 }
}
