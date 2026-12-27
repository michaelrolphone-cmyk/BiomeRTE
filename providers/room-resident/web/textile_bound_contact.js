// Actual dense contact witness -> physical shell Jacobian. A high
// resolution material point may be an interpolated point of a coarse
// shell, including its authored tangent and normal detail. Move the
// physical nodes, never the independent render vertex.
import {Vector3} from 'three';
import {faceMaterialGradient} from './textile_attachment_geometry.js';
import {constraints} from './textile_physics.js';
import {implicitContactCompliance,implicitContactMetric} from './textile_shell.js';
import {implicitContactMetricSteps} from './textile_contact_metric.js';
import {runPhysicalSync} from './textile_async.js';
import {kinematicSurfaceContacts} from './textile_contact.js';
import {transferStructuredTrim,structuredTrimBinding} from './wardrobe_textiles.js';
const V=(...a)=>new Vector3(...a);

export function boundContactGradient(recipe,chart,vertex,positions,direction){
 const side=recipe.dense.leg.findIndex(c=>vertex>=c.first&&vertex<c.first+c.count);
 if(side<0)return new Map([...structuredTrimBinding(recipe.nativePart,chart,vertex)].map(([i,w])=>[i,direction.clone().multiplyScalar(w)]));
 const ch=recipe.dense.leg[side],row=recipe.dense.bound[side].bindings.get(vertex-ch.first);
 if(!row)return new Map();
 return materialPointGradient(row,positions,direction);
}
export const materialPointGradient=faceMaterialGradient;

export function structuredDenseSurface(recipe,chart,m,sourcePose,previous){
 const values=recipe.originalDense.slice(),write=(i,p)=>p.toArray(values,3*i);
 transferStructuredTrim(recipe.dense,recipe.nativePart,chart,m.p,sourcePose,recipe.originalDense,write);
 for(let side=0;side<2;side++){const ch=recipe.dense.leg[side];recipe.dense.bound[side].draw(m.p,(i,p)=>write(i+ch.first,p));}
 let surface=recipe.contactSurface;
 if(!surface){
   const used=[...new Set(recipe.faces)].sort((a,b)=>a-b),map=new Map(used.map((i,k)=>[i,k])),faces=[];
   for(let i=0;i<recipe.faces.length;i+=3)faces.push(recipe.faces.slice(i,i+3).map(i=>map.get(i)));
   surface=recipe.contactSurface={id:m.id+'/dense',material:m.material,p:used.map(()=>V()),prev:used.map(()=>V()),faces,used,recipe};
 }
 for(const [k,i] of surface.used.entries()){surface.p[k].fromArray(values,3*i);surface.prev[k].fromArray(previous,3*i);}
 surface.values=values;return surface;
}
export function denseContactRows(meshes,body,chart,m,dt,{collectActive=false}={}){
 const inv=new Map(meshes.map(s=>[s,{inv:s.p.map(()=>1)}]));
 const report=kinematicSurfaceContacts(meshes,s=>inv.get(s),body,dt,{collectOnly:true,collectActive});
 const rows=[];
 for(const hit of report.witnesses){
   const gradient=new Map(),sources=[];
   const add=(surface,ids,offset)=>{
     if(!surface.recipe&&!surface.gradient)return;
     for(let j=0;j<ids.length;j++){
       const w=hit.weights[offset+j];if(!w)continue;
       if(surface.it)sources.push({it:surface.it,i:surface.used[ids[j]]});
       const jac=surface.gradient?surface.gradient(surface.used[ids[j]],hit.normal):boundContactGradient(surface.recipe,chart,surface.used[ids[j]],m.p,hit.normal);
       for(const [i,v] of jac){
         if(!gradient.has(i))gradient.set(i,V());gradient.get(i).addScaledVector(v,w);
       }
     }
   };
   add(hit.a,hit.aIds,0);add(hit.b,hit.bIds,hit.aIds.length);
   if(gradient.size)rows.push({gradient,depth:hit.depth,bodyNormalTravel:hit.bodyTravel.dot(hit.normal),sources,toi:hit.toi,initialSeparation:hit.initialSeparation,target:hit.target,bodyFeatureIds:hit.a===body?hit.aIds:hit.bIds,contactId:"resident-surface",key:hit.a.id+":"+hit.aIds.join(",")+"/"+hit.b.id+":"+hit.bIds.join(",")});
 }
 return rows;
}
// Generalized hard-contact correction over the actual physical nodes.
// The material-basis trust region is the same nonlinear globalization as
// the shell itself; it limits an increment, not physical garment size.
export function solveBoundContactRows(m,rows,sweeps=6,dt=m.stepSeconds??1/45){
 return solveMaterialContactRows([m],rows,sweeps,dt);
}
// All connected physical panels keep their own metric/constitutive data.
// Contact Jacobian addresses refer to their deterministic concatenation,
// not to a display mesh, and actual inverse masses remain per panel.
export function* materialContactSteps(meshes,rows,sweeps=6,dt=meshes[0]?.stepSeconds??1/45){
 const nodes=[],incident=[];
 let offset=0;
 for(const m of meshes){
   const s=constraints(m),metric=m.integration?.implicitContact?implicitContactCompliance(s,dt):null;
   for(let i=0;i<m.p.length;i++){nodes.push({m,i,p:m.p[i],inv:s.inv[i],metric:metric?.[i]});incident.push([]);}
   for(const t of s.tris){
     const row={...t,face:t.face.map(i=>offset+i)};
     for(const i of row.face)incident[i].push(row);
   }
   offset+=m.p.length;
 }
 if(rows.length&&meshes.every(m=>m.integration?.globalContactMetric)){
   const r=yield* implicitContactMetricSteps(meshes.map(m=>implicitContactMetric(constraints(m),dt)),rows,sweeps,1e-8,meshes[0].integration?.contactMetricObserver,{batch:!!meshes[0].integration?.contactMetricBatch});
   const moves=nodes.map((_,i)=>V().fromArray(r.displacement,3*i)),touched=new Set(incident.flat());
   let step=1;
   for(const t of touched){
     const U=V(),W=V(),du=V(),dv=V();
     for(let j=0;j<3;j++){const i=t.face[j];U.addScaledVector(nodes[i].p,t.u[j]);W.addScaledVector(nodes[i].p,t.v[j]);du.addScaledVector(moves[i],t.u[j]);dv.addScaledVector(moves[i],t.v[j]);}
     const radius=.5*Math.max(1,U.length(),W.length()),size=Math.max(du.lengthSq(),dv.lengthSq());
     if(size*step*step>radius*radius)step=radius/Math.sqrt(size);
   }
   let corrected=0,remaining=0,workBoundJ=0,normalImpulseNs=0;
   for(let i=0;i<nodes.length;i++){const {m,p,i:k}=nodes[i];if(moves[i].lengthSq()){p.addScaledVector(moves[i],step);if(m.contactNodes)(m.contactNodes['resident-surface']??=new Set()).add(k);corrected++;}}
   for(const {row,impulse} of r.duals){const value=step*impulse/dt;normalImpulseNs+=value;workBoundJ+=Math.max(0,-(row.bodyNormalTravel??0)*value/dt);}
   for(const row of rows){let d=row.depth;for(const [i,v] of row.gradient)d-=step*v.dot(moves[i]);remaining=Math.max(remaining,d);}
   return {rows:rows.length,corrected,remaining,workBoundJ,normalImpulseNs,metricIterations:r.iterations};
 }
 const before=nodes.map(n=>n.p.clone());
 let corrected=0,maximum=0,workBoundJ=0,normalImpulseNs=0;
 for(let pass=0;pass<sweeps;pass++){
   let residualMax=0;
   for(const row of rows){
     let residual=row.depth,mass=0;
     for(const [i,v] of row.gradient){residual-=v.dot(V().subVectors(nodes[i].p,before[i]));mass+=nodes[i].metric?v.dot(v.clone().multiply(nodes[i].metric)):nodes[i].inv*v.lengthSq();}
     if(!(residual>1e-12&&mass>0))continue;
     residualMax=Math.max(residualMax,residual);
     const move=new Map([...row.gradient].map(([i,v])=>[i,(nodes[i].metric?v.clone().multiply(nodes[i].metric):v.clone().multiplyScalar(nodes[i].inv)).multiplyScalar(residual/mass)]));
     const touched=new Set([...row.gradient.keys()].flatMap(i=>incident[i]));
     let step=1;
     for(const t of touched){
       const U=V(),W=V(),du=V(),dv=V();
       for(let i=0;i<3;i++){
         const k=t.face[i];U.addScaledVector(nodes[k].p,t.u[i]);W.addScaledVector(nodes[k].p,t.v[i]);
         if(move.has(k)){du.addScaledVector(move.get(k),t.u[i]);dv.addScaledVector(move.get(k),t.v[i]);}
       }
       const radius=.5*Math.max(1,U.length(),W.length()),size=Math.max(du.lengthSq(),dv.lengthSq());
       if(size*step*step>radius*radius)step=radius/Math.sqrt(size);
     }
     const impulse=step*residual/(mass*dt);
     normalImpulseNs+=impulse;workBoundJ+=Math.max(0,-(row.bodyNormalTravel??0)*impulse/dt);
     for(const [i,v] of move){const n=nodes[i];n.p.addScaledVector(v,step);if(n.m.contactNodes)(n.m.contactNodes['resident-surface']??=new Set()).add(n.i);}
     corrected++;
   }
   maximum=residualMax;
   if(!residualMax)break;
 }
 return {rows:rows.length,corrected,remaining:maximum,workBoundJ,normalImpulseNs};
}

export function solveMaterialContactRows(meshes,rows,sweeps=6,dt=meshes[0]?.stepSeconds??1/45){
 return runPhysicalSync(materialContactSteps(meshes,rows,sweeps,dt),meshes[0]?.integration?.contactMetricProbe);
}
