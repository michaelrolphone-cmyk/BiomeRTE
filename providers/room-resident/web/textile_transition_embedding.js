// Local construction proof: preserve source chart and its affine
// material metric. Candidate placement is an initial embedding only,
// not a permanent contact constraint, and must pass independent body
// and self-contact audits before it may enter the physical runtime.
import {Box3,Vector3} from 'three';
import {kinematicTriangleQuery} from './textile_contact.js';
import {posedSkinWinding} from './textile_kinematic_surface.js';
import {staticMaterialContactRows,signedContactPoint,staticSelfIntersections,properTriangleCrossing,exteriorCorridor} from './textile_static_contact.js';
import {refineMaterialChart} from './textile_chart_refine.js';
import {lowerExit} from './textile_sewn_embedding.js';
const V=(...a)=>new Vector3(...a);
const key=(a,b)=>Math.min(a,b)+':'+Math.max(a,b);
function surface(id,material,positions,faces){return {id,material,p:positions,prev:positions,faces,used:positions.map((_,i)=>i),gradient:()=>new Map()};}
// The transition refiner repairs the actual branching chart, not an
// arbitrary globally invalid dressing. Its domain is the incident
// source-material span of the joined branch row, independent of garment
// name, dimensions or resolution. Contacts elsewhere require a valid
// global material assembly before a local transition refinement.
export function transitionSupportDomain(faces,split,stride){
 const sites=new Set();
 for(const f of faces)if(f.some(i=>Math.floor(i/stride)===split))for(const i of f)sites.add(i);
 return {sites,containsFace:f=>f.every(i=>sites.has(i)),containsSite:i=>sites.has(i)};
}
export function qualifyTransitionEmbedding(panels,body,clearance,flagged=[],frame=null){
 const query=kinematicTriangleQuery(body),extent=new Box3().setFromPoints(body.p),identity=(_,n)=>n;
 const out=[],stats=[],tasks=[];
 const corridors=[];
 const outside=q=>{
   const w=Math.abs(posedSkinWinding(body,q));if(w<=.5)return true;
   const end=q.clone();end.y=extent.min.y-clearance;const check=exteriorCorridor(body,q,end,clearance,query);
   if(check.clear)corridors.push({w,lowerBoundM:Number.isFinite(check.distanceM)?check.distanceM:clearance});
   return check.clear;
 };
 const baseline=panels.map(panel=>{
   const {id,material,positions,faces,crotch}=panel,raw=staticMaterialContactRows([surface(id,material,positions,faces)],body,clearance,identity,{collectFaces:true}),edges=new Map(),affected=new Set();
   const seamT=new Map(crotch.ids.map((i,j)=>[i,crotch.t[j]])),seamEdges=new Set(crotch.ids.slice(1).map((i,j)=>key(i,crotch.ids[j]))),addedKnots=[];
   for(const {face} of raw.crossingFaces)for(let j=0;j<3;j++){
     const a=face[j],b=face[(j+1)%3],k=key(a,b);affected.add(a);affected.add(b);
     if(seamEdges.has(k))addedKnots.push((seamT.get(a)+seamT.get(b))*.5);else edges.set(k,[a,b]);
   }
   return {raw,edges,affected,addedKnots};
 });
 const knots=[...new Set(panels.flatMap((p,i)=>p.crotch.t.concat(baseline[i].addedKnots)))].sort((a,b)=>a-b),addresses=[];
 const snap=t=>knots.find(k=>Math.abs(k-t)<=8*Number.EPSILON)??t;
 for(let side=0;side<panels.length;side++){
   const panel=panels[side],{id,material,reference,positions,faces,uv,periodU,crotch,sewnSites=new Set()}=panel;
   const {raw,edges,affected}=baseline[side];for(const i of flagged[side]??[])affected.add(i);
   const extra=[],map=new Map();
   for(const t of knots){
     const j=crotch.t.findIndex(v=>Math.abs(v-t)<=8*Number.EPSILON);
     if(j>=0){map.set(t,{i:crotch.ids[j]});continue;}
     const k=crotch.t.findIndex(v=>v>t);if(k<=0)throw RangeError('Unbound shared material knot');
     let a=crotch.ids[k-1],b=crotch.ids[k],h=(t-crotch.t[k-1])/(crotch.t[k]-crotch.t[k-1]);if(a>b){[a,b]=[b,a];h=1-h;}
     extra.push([a,b,h]);map.set(t,{edge:[a,b],t:h});
   }
   const next=refineMaterialChart({faces,uv,reference,positions,periodU},[...edges.values(),...extra]);
   for(const [t,row] of map){
     if(row.i==null){const site=next.newSites.find(q=>q.edge[0]===row.edge[0]&&q.edge[1]===row.edge[1]&&Math.abs(q.t-row.t)<=8*Number.EPSILON);if(!site)throw RangeError('Unresolved shared refined seam address');row.i=site.i;}
     sewnSites.add(row.i);
   }
   for(const {i} of next.newSites)affected.add(i);
   addresses.push(map);
   out.push({...panel,...next,sourceFaces:faces,seamArc:{ids:knots.map(t=>map.get(t).i),t:knots.slice()},affected,sewnSites});
   stats.push({id,before:raw.intersections,added:next.newSites.length});
 }
 // Corresponding physical seam points on both charts share one actual
 // curved initial assembly path. The reference metric is unchanged on
 // either sheet and these are material stitches, not body constraints.
 const sharedMoves=[];
 for(const t of knots){
   const rows=out.map((q,i)=>q.positions[addresses[i].get(t).i]),p=rows[0].clone().add(rows[1]).multiplyScalar(.5),q=lowerExit(body,p,clearance);
   if(!p.equals(q))sharedMoves.push({t,moveM:p.distanceTo(q),outside:outside(q)});
   for(const row of rows)row.copy(q);
 }
 const known=new Set();
 function addTasks(side,affected){
   const panel=out[side],{sewnSites}=panel,next=panel;
   const adjacent=next.positions.map(()=>new Set());for(const f of next.faces)for(const i of f)for(const j of f)if(i!==j)adjacent[i].add(j);
   // Candidate set comes from actual local body and sewn chart geometry.
   // The same measured separator applies to original and new sites.
   for(const i of affected){
     if(sewnSites.has(i)||known.has(side+":"+i))continue;
     known.add(side+":"+i);
     const p=next.positions[i],near=signedContactPoint(body,p,identity,clearance,1,query,extent),normal=V();
     if(!near.axis||!Number.isFinite(near.distanceM))continue;
     for(const f of next.faces)if(f.includes(i)){const [a,b,c]=f.map(j=>next.positions[j]);normal.add(b.clone().sub(a).cross(c.clone().sub(a)));}
     const materialDirections=[...adjacent[i]].map(j=>next.positions[j].clone().sub(p)).filter(d=>d.lengthSq()).map(d=>d.normalize());
     const directions=[near.axis,near.axis.clone().negate(),normal.normalize(),normal.clone().negate(),...materialDirections];
     if(frame)directions.push(frame.axis.clone().multiplyScalar(side?1:-1));
     for(const d of directions.slice(0,4))for(const v of materialDirections){const q=d.clone().add(v);if(q.lengthSq())directions.push(q.normalize());}
     const baseDistance=near.distanceM+clearance,valid=q=>!frame||(side?1:-1)*(q.dot(frame.axis)-frame.separatorAt(q.y))>=clearance;
     const options=[{p:p.clone(),inside:!outside(p)}];
     for(const d of directions){
       if(!d.lengthSq())continue;
       const q=p.clone().addScaledVector(d,baseDistance);
       if(valid(q)&&outside(q)&&!options.some(row=>row.p.distanceToSquared(q)<=Number.EPSILON**2))options.push({p:q,inside:false});
     }
     tasks.push({side,i,options,old:p.clone(),neighbors:adjacent[i]});
   }
 }
 for(let side=0;side<out.length;side++)addTasks(side,out[side].affected);
 // Score only actual incident faces against the complete scene's
 // material: no collision pair is omitted, and each trial modifies
 // only its own material address. Monotone lexicographic descent in
 // the finite candidate graph terminates without iteration counts.
 const all=[],incident=out.map(q=>q.positions.map(()=>[]));
 for(let side=0;side<out.length;side++)for(const f of out[side].faces){
   const item={side,face:f,p:f.map(i=>out[side].positions[i]),bounds:new Box3()};item.bounds.setFromPoints(item.p);all.push(item);for(const i of f)incident[side][i].push(item);
 }
 const compare=(a,b)=>a.contacts-b.contacts||a.metric-b.metric;
 function score(task,option){
   const {side,i,neighbors}=task,panel=out[side],row=incident[side][i],set=new Set(row),point=panel.positions[i];point.copy(option.p);
   for(const item of row)item.bounds.setFromPoints(item.p);
   let n=0;
   for(const item of row)for(const other of all){
     if(item===other||!item.bounds.intersectsBox(other.bounds)||set.has(other)&&row.indexOf(other)<row.indexOf(item))continue;
     if(properTriangleCrossing(item.p,other.p))n++;
   }
   const bodyCount=staticMaterialContactRows([surface(panel.id,panel.material,panel.positions,row.map(x=>x.face))],body,clearance,identity).intersections;
   let metric=0;for(const j of neighbors){const rest=panel.reference[i].distanceTo(panel.reference[j]);if(rest>0){const stretch=point.distanceTo(panel.positions[j])/rest-1;metric+=rest*stretch*stretch;}}
   return {contacts:n+bodyCount+Number(option.inside),body:bodyCount,self:n,metric};
 }
 let improved=true,passes=0,accepted=0;
 while(improved){improved=false;passes++;
   for(const t of tasks){const point=out[t.side].positions[t.i],old=point.clone(),current=t.options.find(o=>o.p.equals(old))??{p:old,inside:!outside(old)};
     const baseline=score(t,current);let winner=current,best=baseline;
     for(const candidate of t.options){const value=score(t,candidate);if(compare(value,best)<0){winner=candidate;best=value;}}
     score(t,winner);if(compare(best,baseline)<0){accepted++;improved=true;}
   }
   // Refinement itself may expose a fold through another incident
   // triangle. Expand only to the actually intersecting material sites.
   // Their original metric and sewn boundary identity remain unchanged.
   if(!improved){
     const proof=staticSelfIntersections(out.map(p=>surface(p.id,p.material,p.positions,p.faces)));
     const prior=tasks.length,affected=out.map(()=>new Set());
     for(const {a,b,f,g} of proof.properPairs){for(const [id,face] of [[a,f],[b,g]]){const side=out.findIndex(p=>p.id===id);if(side>=0)for(const i of face)affected[side].add(i);}}
     for(let side=0;side<out.length;side++)addTasks(side,affected[side]);
     improved=tasks.length>prior;
   }
 }
 for(let side=0;side<out.length;side++){
   const q=out[side],after=staticMaterialContactRows([surface(q.id,q.material,q.positions,q.faces)],body,clearance,identity,{collectFaces:true}),nodes=new Set([...(flagged[side]??[]),...q.newSites.map(r=>r.i)]);
   Object.assign(stats[side],{after:after.intersections,inside:[...nodes].filter(i=>!outside(q.positions[i])).length,insideNodes:[...nodes].filter(i=>!outside(q.positions[i])).map(i=>({i,w:posedSkinWinding(body,q.positions[i]),edge:q.newSites.find(r=>r.i===i)?.edge,sewn:q.sewnSites?.has(i)})),faces:after.crossingFaces.map(r=>r.face),moved:tasks.filter(t=>t.side===side&&!t.old.equals(q.positions[t.i])).length});
 }
 const self=staticSelfIntersections(out.map(p=>surface(p.id,p.material,p.positions,p.faces)));
 return {panels:out,stats,self:self.proper,pairs:self.properPairs,passes,accepted,sharedMoves,knots:knots.length,corridors:corridors.length,corridorMinM:Math.min(...corridors.map(r=>r.lowerBoundM))};
}
