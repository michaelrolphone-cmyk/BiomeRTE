// Independent actual material-metric audit. No solver changes or
// redefinition of rest geometry. Attribute energy to real chart spans
// and distinguish inherited material from newly retessellated seams.
import {Vector3} from 'three';
import {responseAt} from './textile_shell.js';
const V=()=>new Vector3();
function strain(t,p){
 const U=V(),W=V();for(let i=0;i<3;i++){U.addScaledVector(p[t.face[i]],t.u[i]);W.addScaledVector(p[t.face[i]],t.v[i]);}
 const a=U.lengthSq(),b=W.lengthSq(),c=U.dot(W),d=Math.hypot(a-b,2*c);
 return {e:[Math.sqrt(a)-1,Math.sqrt(b)-1,c],stretch:[Math.sqrt(Math.max(0,(a+b+d)*.5)),Math.sqrt(Math.max(0,(a+b-d)*.5))],area:U.clone().cross(W).length()};
}
function stats(a){a.sort((x,y)=>x-y);const at=q=>a[Math.min(a.length-1,Math.floor(q*a.length))];return {min:a[0],median:at(.5),p95:at(.95),p99:at(.99),max:a.at(-1)};}
export function intrinsicMetricAudit(shell,provenance=()=>null){
 const {m,r}=shell,rows=[],groups={},eStretch=[],allRest=[];
 for(const [i,t] of shell.tris.entries()){
   const actual=strain(t,m.p),rest=strain(t,m.referenceP??m.p),energy=responseAt(r,actual.e,t.q).energy*t.A,ref=t.face.map(i=>m.referenceP[i]),edge=[ref[0].distanceTo(ref[1]),ref[1].distanceTo(ref[2]),ref[2].distanceTo(ref[0])],maxEdge=Math.max(...edge),aspect=maxEdge*maxEdge/(2*t.A);
   const uv=t.face.map(k=>m.uv[k]),row=Math.floor(Math.min(...uv.map(p=>p[1]))),classify=provenance(i,t.face)??'unknown',key=classify+':'+row,out=groups[key]??={count:0,areaM2:0,energyJ:0,maxStretch:0,maxAspect:0};
   out.count++;out.areaM2+=t.A;out.energyJ+=energy;out.maxStretch=Math.max(out.maxStretch,actual.stretch[0]);out.maxAspect=Math.max(out.maxAspect,aspect);
   rows.push({i,source:classify,row,uv,energyJ:energy,restAreaM2:t.A,aspect,stretch:actual.stretch,areaRatio:actual.area,referenceEdgesM:edge});
   eStretch.push(actual.stretch[0]);allRest.push(Math.max(...rest.e.map(Math.abs)));
 }
 rows.sort((a,b)=>b.energyJ-a.energyJ);
 const totals={};for(const row of rows){const t=totals[row.source]??={count:0,energyJ:0,areaM2:0};t.count++;t.energyJ+=row.energyJ;t.areaM2+=row.restAreaM2;}
 return {id:m.id,totalJ:rows.reduce((s,r)=>s+r.energyJ,0),stretch:stats(eStretch),restResidual:stats(allRest),totals,groups:Object.entries(groups).sort((a,b)=>b[1].energyJ-a[1].energyJ).slice(0,12),top:rows.slice(0,12)};
}
