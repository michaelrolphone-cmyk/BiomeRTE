import * as T from 'three';
import {V,blend,locate} from './textile_mesh.js';
import {H,interpolateCapsules} from './room_fabric.js';
import {makeShell,beginShell,solveShell,endShell,shellEnergy} from './textile_shell.js';
import {softContacts,projectCapsules} from './textile_contact.js';
const cache=new WeakMap();
export function constraints(m){
 if(!cache.has(m))cache.set(m,makeShell(m));
 return cache.get(m);
}
export function invalidate(m){cache.delete(m);}
function compliance({m,f,w}){
 const {inv}=constraints(m);return f.reduce((s,k,i)=>s+w[i]*w[i]*inv[k],0);
}
function displace({m,f,w},delta,k){
 const {inv}=constraints(m);f.forEach((j,i)=>m.p[j].addScaledVector(delta,k*w[i]*inv[j]));
}
// Tension-only link. Reset multipliers once per physical step. A hand's
// maximum traction limits transmitted load and allows slip.
const stiffness=(h,b)=>h.stiffnessNPerM??(b?850:3000);
function elasticWork(link){
 const {a,b,h}=link;
 const dist=blend(a.m,a.f,a.w).distanceTo(b?blend(b.m,b.f,b.w):h.goal);
 const x=Math.max(0,dist-(h.slack??0)),k=stiffness(h,b);
 const elastic=Math.min(x,(h.capacityN??Infinity)/k);
 // Integral of the tensile force, including the constant slip limit.
 return k*elastic*(x-.5*elastic);
}
function connect(link,dt){
 const {a,b,h}=link;
 const d=(b?blend(b.m,b.f,b.w):h.goal.clone()).sub(blend(a.m,a.f,a.w));
 const len=d.length(),gap=len-(h.slack??0);
 if(len<1e-12)return;
 const alpha=1/(dt*dt*stiffness(h,b));
 const dl=(gap-alpha*link.lambda)/(compliance(a)+(b?compliance(b):0)+alpha);
 const next=Math.min((h.capacityN??Infinity)*dt*dt,Math.max(0,link.lambda+dl));
 const scale=(next-link.lambda)/len;
 displace(a,d,scale);if(b)displace(b,d,-scale);
 link.lambda=next;
}
function coulomb(p,old,n,depth,r,slide){
 slide.subVectors(p,old);slide.addScaledVector(n,-slide.dot(n));
 const length=slide.length();
 if(length>0)p.addScaledVector(slide,length<=r.staticFriction*depth?-1:-r.kineticFriction*depth/length);
}
export function binding(meshes,point){
 const m=meshes.find(m=>m.id===point.id);
 return m&&locate(m,point.uv,point.near&&V(...point.near));
}

function advance(meshes,shapes,seams,handles,{dt=H,passes=6,gravity=9.81}={}){
 if(!(dt>0&&Number.isFinite(dt)&&Number.isInteger(passes)&&passes>0))throw RangeError('Invalid cloth step');
 let workBoundJ=0;
 const delta=V(),before=V(),normal=V(),nearby=new Map(),links=[];
 for(const m of meshes){
   const shell=constraints(m),drag=Math.exp(-shell.r.drag*dt);
   if(m.stepSeconds!=null&&!(m.stepSeconds>0&&Number.isFinite(m.stepSeconds)))throw RangeError('Invalid velocity interval');
   m.contacts={};m.tension=0;
   m.contactEstimate={forceN:0,model:'summed support normal impulse / dt',uncertainty:'unmeasured, depends on step and convergence'};
   const swept=new T.Box3().setFromPoints(m.p);
   for(let i=0;i<m.p.length;i++){
     const p=m.p[i],old=m.prev[i];
     delta.subVectors(p,old).multiplyScalar(drag*dt/(m.stepSeconds??dt));
     old.copy(p);p.add(delta);p.y-=gravity*dt*dt;swept.expandByPoint(p);
   }
   m.stepSeconds=dt;beginShell(shell,dt);
   for(const h of handles)if(h.id===m.id)swept.expandByPoint(h.goal);
   swept.expandByScalar(.10);
   nearby.set(m,shapes.filter(o=>!o.bounds||o.bounds.intersectsBox(swept)));
 }
 for(const h of handles){const a=binding(meshes,h);if(a)links.push({a,h,lambda:0});}
 for(const h of seams){
   const a=binding(meshes,h.a),b=binding(meshes,h.b);
   if(a&&b)links.push({a,b,h,lambda:0});
 }
 // A support correction moves a lower layer into the upper one.
 // Refit on every sweep for stacks, slits and seams. Leaving that
 // overlap until the final projection can create very high strain.
 const layered=meshes.length>1||seams.length||meshes.some(m=>m.revision>0);
 for(let pass=0;pass<passes;pass++){
   for(const m of meshes)solveShell(constraints(m),dt);
   for(const link of links)connect(link,dt);
   const check=layered||pass===Math.floor((passes-1)/2)||pass===passes-1;
   if(check)softContacts(meshes,constraints,dt);
   for(const m of meshes){
     const {r,inv}=constraints(m),local=nearby.get(m);
     const projection=projectCapsules(m,local,inv,dt);
     m.contactEstimate.forceN+=projection.normalImpulseNs/dt;
     workBoundJ+=projection.workBoundJ;
     for(let i=0;i<m.p.length;i++){
       const p=m.p[i],old=m.prev[i];
       for(const o of local){
         if(o.segment)continue;
         if(o.bounds&&(Math.max(p.x,old.x)<o.bounds.min.x||Math.min(p.x,old.x)>o.bounds.max.x||
           Math.max(p.y,old.y)<o.bounds.min.y||Math.min(p.y,old.y)>o.bounds.max.y||
           Math.max(p.z,old.z)<o.bounds.min.z||Math.min(p.z,old.z)>o.bounds.max.z))continue;
         before.copy(p);if(!o.project(p,old))continue;
         m.contacts[o.id]=true;normal.subVectors(p,before);
         const depth=normal.length();if(depth<1e-12)continue;
         m.contactEstimate.forceN+=depth/(inv[i]*dt*dt);
         coulomb(p,old,normal.multiplyScalar(1/depth),depth,r,delta);
       }
       const depth=m.material.thickness*.5-p.y;
       if(depth>0){
         p.y+=depth;m.contacts.floor=true;m.contactEstimate.forceN+=depth/(inv[i]*dt*dt);
         coulomb(p,old,normal.set(0,1,0),depth,r,delta);
       }
     }
   }
 }
 for(const m of meshes)endShell(constraints(m),dt);
 for(const {a,b,h,lambda} of links){
   const length=blend(a.m,a.f,a.w).distanceTo(b?blend(b.m,b.f,b.w):h.goal);
   h.forceEstimateN=lambda/(dt*dt);
   if(b)h.strain=Math.max(0,length-h.slack);
   else h.slipM=length;
 }
 return workBoundJ;
}

// A last contact projection can store more strain energy than impact can
// supply. Retry that interval from its actual start, including branch memory.
// Never erase velocity, pin a node, or damp the result to hide an error.
function checkpoint(s,level){
 const {m}=s;
 const saved=(s.checkpoints??=[])[level]??=new Float64Array(m.p.length*6+s.tris.length*3);
 let at=0;
 for(let i=0;i<m.p.length;i++){
   m.p[i].toArray(saved,at);m.prev[i].toArray(saved,at+3);at+=6;
 }
 if(m.relaxedStrain)saved.set(m.relaxedStrain,at);
 saved.step=m.stepSeconds;
}
function restore(s,level){
 const {m}=s,saved=s.checkpoints[level];
 let at=0;
 for(let i=0;i<m.p.length;i++){
   m.p[i].fromArray(saved,at);m.prev[i].fromArray(saved,at+3);at+=6;
 }
 if(m.relaxedStrain){
   let n=0;
   for(const t of s.tris)for(let j=0;j<3;j++)m.relaxedStrain[n++]=t.q[j]=saved[at++];
 }
 m.stepSeconds=saved.step;
}
export function stepCloth(meshes,shapes,seams,handles,{dt=H,passes=6,gravity=9.81,adaptive=true}={}){
 const shells=meshes.map(constraints);
 // At a fixed target include spring potential. Swept colliders can also
 // supply external work, bounded from their motion and solved impulses.
 // A grasp can begin with existing pad overlap, a nonzero external
 // impulse whose magnitude cannot be recovered from a static spring.
 const checkWork=adaptive&&!handles.some(h=>h.side);
 const elastic=[];
 if(checkWork){
   for(const h of handles){const a=binding(meshes,h);if(a)elastic.push({a,h});}
   for(const h of seams){
     const a=binding(meshes,h.a),b=binding(meshes,h.b);
     if(a&&b)elastic.push({a,b,h});
   }
 }
 function total(){
   let sum=0;
   for(const s of shells){
     const e=shellEnergy(s,s.m.stepSeconds??dt);
     sum+=e.membraneJ+e.bendingJ+e.kineticJ+e.gravityJ*gravity/9.81;
   }
   for(const link of elastic)sum+=elasticWork(link);
   return sum;
 }
 const report={substeps:0,iterationRetries:0,retries:0,unresolvedJ:0,checked:!!checkWork,workBoundJ:0};
 // Reuse the previous accepted temporal resolution as a starting guess.
 // Test coarser intervals periodically and refine immediately on failure.
 const initial=checkWork?shells.reduce((level,s)=>Math.max(level,s.m.refinement??0),0):0;
 const depth=initial&&!shells[0].m.refinementPhase?initial-1:initial;
 function interval(from,to,level){
   const h=(to-from)*dt;
   for(const shell of shells)checkpoint(shell,level);
   const start=checkWork?total():0;
   const trialShapes=interpolateCapsules(shapes,from,to);
   const work=advance(meshes,trialShapes,seams,handles,{dt:h,passes,gravity});
   const gain=checkWork?total()-start-work:
     (shells.every(s=>Number.isFinite(s.m.tension+s.m.contactEstimate.forceN))?0:NaN);
   if((!Number.isFinite(gain)||gain>1e-8*(to-from))&&level<7){
     for(const shell of shells)restore(shell,level);
     report.retries++;
     const middle=(from+to)/2;
     const {substeps,workBoundJ,unresolvedJ}=report;
     interval(from,middle,level+1);interval(middle,to,level+1);
     // Resolving an existing overlap in a shorter time can *increase*
     // kinetic energy as 1/h². If that happened, return to the coarser
     // interval and converge the constraints further before accepting
     // the lower-residual solution. Keep identical swept endpoints.
     if(Number.isFinite(gain)&&report.unresolvedJ-unresolvedJ>gain){
       let best=gain,bestPasses=passes,last=passes,extraWork;
       for(const n of [2*passes,4*passes]){
         for(const shell of shells)restore(shell,level);
         report.iterationRetries++;
         extraWork=advance(meshes,trialShapes,seams,handles,{dt:h,passes:n,gravity});
         const error=total()-start-extraWork;
         last=n;
         if(Number.isFinite(error)&&error<best){best=error;bestPasses=n;}
         if(best<=1e-8*(to-from))break;
       }
       if(last!==bestPasses){
         for(const shell of shells)restore(shell,level);
         extraWork=advance(meshes,trialShapes,seams,handles,{dt:h,passes:bestPasses,gravity});
       }
       report.workBoundJ=workBoundJ+extraWork;
       report.unresolvedJ=unresolvedJ+Math.max(0,best);
       report.substeps=substeps+1;
     }
   }else{
     if(!Number.isFinite(gain)){
       for(const shell of shells)restore(shell,level);
       throw RangeError('Nonfinite cloth state');
     }
     report.workBoundJ+=work;
     report.unresolvedJ+=Math.max(0,gain);report.substeps++;
   }
 }
 const count=2**depth;
 for(let i=0;i<count;i++)interval(i/count,(i+1)/count,depth);
 for(const s of shells){
   s.m.refinementPhase=((s.m.refinementPhase??0)+1)%4;
   s.m.refinement=checkWork?Math.floor(Math.log2(report.substeps)):0;
 }
 return report;
}
