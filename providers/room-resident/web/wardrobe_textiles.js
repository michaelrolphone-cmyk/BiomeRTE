import {sampledSkinObstacle} from "./textile_occupancy.js";
import {materialSample} from './textile_attachment_geometry.js';
// Material adapters for the enrolled garment patterns. Keep the exact
// particle count, sewing indices and dense render bindings. Metres are
// used everywhere except when reading or writing the private rig buffers.
import {Vector3,Box3,Matrix4,Quaternion,Triangle} from 'three';
import {placementSeams,constraints,invalidate,stepClothSteps,sweepStart} from './textile_physics.js';
import {runPhysicalSync} from './textile_async.js';
import {edgesOf,edge} from './textile_mesh.js';
import {beginShell,solveShell,shellEnergy} from './textile_shell.js';
import {softContacts} from './textile_contact.js';
import {immediate} from './textile_async.js';
import {capsule,poseStamp,sweepBreak,pinchDepth} from './room_fabric.js';

export class FitGeometryError extends RangeError{constructor(message,detail){super(message);this.name='FitGeometryError';if(detail)this.detail=detail;}}
const V=(...xyz)=>new Vector3(...xyz);
const unit=.0024;
const point=(m,i)=>({id:m.id,binding:{f:[i],w:[1]}});
const equalAxes=(a,b)=>a&&a.every((v,i)=>v===b[i]);

// A periodic material coordinate is unwrapped locally by makeShell. Both
// faces at a seam reference the same dynamic nodes, including when resized.
export function ringPattern(columns,rows){
 const faces=[],uv=[];
 for(let r=0;r<rows;r++)for(let c=0;c<columns;c++){
   const i=r*columns+c,next=r*columns+(c+1)%columns;
   uv.push([c,r]);
   if(r)faces.push([i-columns,next-columns,i],[i,next-columns,next]);
 }
 return {uv,faces,periodU:columns};
}

// Build the physical pair-of-pants chart from the rig's actual sewing
// relation, not two complete overlapping cylinders. The first continuous
// sewn medial arc is the branching row. Beneath it each leg is a closed
// ring; above it only the exterior arcs remain and meet at the sewn front
// and back boundaries. Each removed site belongs exclusively to the
// redundant internal chart. The source correspondence is explicit.
export function sewnBranchPattern(columns,rows,seams){
 const one=columns*rows,total=2*one,pairs=new Map();
 for(const [a,b] of seams){
   const i=Math.min(a,b),j=Math.max(a,b);
   if(!Number.isInteger(i)||!Number.isInteger(j)||i<0||i>=one||j!==i+one)continue;
   const r=Math.floor(i/columns),c=i%columns;
   if(!pairs.has(r))pairs.set(r,new Set());
   pairs.get(r).add(c);
 }
 // Locate the single continuous medial arc that is sewn on every
 // subsequent row to the waistband. No anatomical coordinate threshold
 // or preset identity chooses where a true branch exists.
 let branch=null;
 for(let r=0;r<rows;r++){
   const row=[...(pairs.get(r)??[])].sort((a,b)=>a-b);
   if(row.length<3||row.at(-1)-row[0]+1!==row.length)continue;
   const lo=row[0],hi=row.at(-1);
   if(hi-lo>=columns-1)continue;
   if(Array.from({length:rows-r},(_,i)=>pairs.get(r+i)).every(p=>p&&row.every(c=>p.has(c)))){
     branch={r,lo,hi};break;
   }
 }
 if(!branch)return null;
 const {r:split,lo,hi}=branch,removed=new Set(),representative=new Int32Array(total);
 for(let i=0;i<total;i++)representative[i]=i;
 // Both copies of a sewn boundary are one physical point. At the crotch
 // the complete medial arcs are stitched; above it only their endpoints
 // survive as the common waist seam. Preserve both leg holes.
 for(let r=split;r<rows;r++)for(let c=lo;c<=hi;c++){
   const i=r*columns+c,j=i+one;
   if(r===split||c===lo||c===hi)representative[j]=i;
   else{removed.add(i);removed.add(j);}
 }
 const sourceFaces=[],faces=[];
 for(let side=0;side<2;side++)for(let r=1;r<rows;r++)for(let c=0;c<columns;c++){
   if(r>split&&c>=lo&&c<hi)continue;
   const i=side*one+r*columns+c,next=side*one+r*columns+(c+1)%columns;
   for(let f of [[i-columns,next-columns,i],[i,next-columns,next]]){
     // Right tube's mirrored physical surface needs opposing winding so
     // the two sewn edges are oriented in opposite directions.
     if(side)f=f.slice().reverse();
     if(f.some(v=>removed.has(v)))throw RangeError('Invalid sewn branch face');
     sourceFaces.push(f);faces.push(f.map(v=>representative[v]));
   }
 }
 const used=[...new Set(faces.flat())].sort((a,b)=>a-b),compact=new Map(used.map((v,i)=>[v,i]));
 const map=Array.from(representative,(v,i)=>removed.has(i)?null:compact.get(v));
 if(map.some((x,i)=>x===undefined&&!removed.has(i)))throw RangeError('Unbound sewn site');
 const uv=used.map(i=>[i%columns,Math.floor((i%one)/columns)]);
 const classes=used.map(()=>[]);
 map.forEach((i,k)=>{if(i!=null)classes[i].push(k);});
 return {faces:faces.map(f=>f.map(v=>compact.get(v))),uv,periodU:columns,
   map,classes,sourceFaces,removed:[...removed],branch,sourceCount:total};
}

// The joined upper branch has one waist opening, not two independent
// leg cylinders. Its actual exterior perimeter can use the same unilateral
// posed-surface support as any other closed material ring. The shared
// medial seam at the branching row is not part of the waist boundary and
// neither free leg opening is constrained by this operation.
export function sewnWaistRings(chart){
 const columns=chart.periodU,one=chart.sourceCount/2,rows=one/columns;
 const {r:split,lo,hi}=chart.branch,arc=[];
 for(let c=hi;;c=(c+1)%columns){arc.push(c);if(c===lo)break;}
 for(let c=(lo+columns-1)%columns;c!==hi;c=(c+columns-1)%columns)arc.push(one+c);
 const rings=Array.from({length:rows-split},(_,r)=>arc.map(i=>chart.map[(i>=one?one:0)+(split+r)*columns+(i%columns)]));
 if(rings.some(row=>row.some(i=>!Number.isInteger(i))||new Set(row).size!==row.length))throw RangeError('Invalid sewn waist perimeter');
 return rings;
}
export function supportSewnWaist(m,chart,sim,supportRing,{items=[],gap=m.material.thickness/unit,dt=m.stepSeconds??1/45}={}){
 const rings=sewnWaistRings(chart);
 if(!rings.length)return;
 const p=new Float64Array(m.p.length*3),rest=new Float64Array(p.length),velocity=new Float64Array(p.length);
 for(let i=0;i<m.p.length;i++)for(let j=0;j<3;j++){
   const k=3*i+j; p[k]=m.p[i].getComponent(j)/unit;rest[k]=m.referenceP[i].getComponent(j)/unit;
   velocity[k]=(m.p[i].getComponent(j)-m.prev[i].getComponent(j))/(unit*dt);
 }
 // A garment is not its own contact obstacle. Other actual material
 // layers and the enrolled posed body remain available to supportRing.
 const own=new Set(items),world={...sim,list:sim.list.filter(it=>!own.has(it))};
 supportRing(world,p,velocity,rest,(r,c)=>3*rings[r][c],rings.length,rings[0].length,0,gap,true);
 for(const i of new Set(rings.flat()))for(let j=0;j<3;j++){
   const k=3*i+j;m.p[i].setComponent(j,p[k]*unit);m.prev[i].setComponent(j,(p[k]-velocity[k]*dt)*unit);
 }
 return {rows:rings.length,perimeter:rings[0].length};
}

// Each material opening below a true sewn branch remains an independent
// ring around the actual corresponding limb. Determine that association
// from the measured posed leg surfaces when laying out the physical
// garment, then retain it across crossed-leg poses and later fit changes.
export function sewnLegRings(chart){
 const width=chart.periodU,one=chart.sourceCount/2,split=chart.branch.r;
 return [0,1].map(side=>Array.from({length:split},(_,r)=>Array.from({length:width},(_,c)=>chart.map[side*one+r*width+c])));
}
export function associateSewnLegs(m,chart,sim){
 const rings=sewnLegRings(chart),surface=[[],[]],B=sim.fabric.B;
 let offset=0;
 for(const [it,n] of sim.fabric.base){
   let start=0;
   for(const [label,,count] of it.labels??[]){
     const match=/^(?:Skin|Covered|Pelvic foundation|Foot contour)\.([LR])(?: upper)?$/.exec(label);
     if(match)for(let i=start;i<start+count;i++){
       const k=12*(offset+i);surface[match[1]==='L'?0:1].push([B[k],B[k+1],B[k+2]]);
     }
     start+=count;
   }
   offset+=n;
 }
 if(surface.some(s=>!s.length))return null;
 const score=rings.map(rows=>surface.map(points=>{
   let total=0,n=0;
   for(const row of rows){
     const q=row.reduce((v,i)=>v.add(m.p[i]),V()).divideScalar(row.length*unit);
     let y=Infinity,best=Infinity;
     // Compare the actual limb cross-section at the material row, not
     // a fixed left/right coordinate origin.
     for(const p of points){
       const d=Math.abs(p[1]-q.y),horizontal=(p[0]-q.x)**2+(p[2]-q.z)**2;
       if(d<y){y=d;best=horizontal;}else if(d===y)best=Math.min(best,horizontal);
     }
     total+=best;n++;
   }
   return total/n;
 }));
 return score[0][0]+score[1][1]<=score[0][1]+score[1][0]?[1,2]:[2,1];
}
export function supportSewnLegs(m,chart,sim,supportRing,{items=[],gap=m.material.thickness/unit,dt=m.stepSeconds??1/45,association,positionOnly=false}={}){
 const rings=sewnLegRings(chart),sides=association??associateSewnLegs(m,chart,sim);
 if(!sides)return null;
 const p=new Float64Array(m.p.length*3),rest=new Float64Array(p.length),velocity=new Float64Array(p.length);
 for(let i=0;i<m.p.length;i++)for(let j=0;j<3;j++){
   const k=3*i+j;p[k]=m.p[i].getComponent(j)/unit;rest[k]=m.referenceP[i].getComponent(j)/unit;
   velocity[k]=(m.p[i].getComponent(j)-m.prev[i].getComponent(j))/(unit*dt);
 }
 const own=new Set(items),world={...sim,list:sim.list.filter(it=>!own.has(it))};
 for(let side=0;side<2;side++){
   const rows=rings[side];if(!rows.length)continue;
   supportRing(world,p,velocity,rest,(r,c)=>3*rows[r][c],rows.length,rows[0].length,0,gap,true,sides[side]);
   for(const i of new Set(rows.flat()))for(let j=0;j<3;j++){
     const k=3*i+j;m.p[i].setComponent(j,p[k]*unit);if(!positionOnly)m.prev[i].setComponent(j,(p[k]-velocity[k]*dt)*unit);
   }
 }
 return {association:sides,rows:rings.map(r=>r.length)};
}

// Dense paired chart with a varying sewn front/back boundary per row.
// Keep the original chart UVs and actual source vertices. A nonmatching
// number of edge samples is sewn by material arclength, not rescaled
// against a fixed anatomical position.
export function sewnPanelPatterns(charts,joins){
 if(charts.length!==2||charts[0].rows!==charts[1].rows)return null;
 const rows=charts[0].rows,rowPairs=Array.from({length:rows},()=>[]);
 for(const [i,j] of joins){
   const a=charts[0],b=charts[1],r=Math.floor(i/a.stride),s=Math.floor(j/b.stride);
   if(r!==s||r<0||r>=rows)continue;
   const u=i%a.stride,v=j%b.stride;
   if(u>=a.columns||v>=b.columns)continue;
   rowPairs[r].push([u,v]);
 }
 // Both real seam curves must be present continuously up to the opening.
 // Duplicate neighboring stitch samples use the pair closest in reference
 // position; no unstated chart length or garment label is needed.
 const curves=rowPairs.map((pairs,r)=>{
   if(pairs.length<2)return null;
   let best;
   for(let j=0;j<pairs.length;j++)for(let k=j+1;k<pairs.length;k++){
     const a=pairs[j],b=pairs[k];if(a[0]===b[0]||a[1]===b[1])continue;
     const u=charts[0].p[r*charts[0].stride+a[0]],v=charts[0].p[r*charts[0].stride+b[0]];
     const distance=u.distanceToSquared(v);
     if(!best||distance>best.distance)best={distance,pairs:[a,b]};
   }
   return best?.pairs??null;
 });
 let split=rows-1;
 while(split>=0&&curves[split])split--;
 split++;
 if(split>=rows-1)return null;
 const ordered=(a,b,n)=>{
   const result=[a];for(let c=a;c!==b;){c=(c+1)%n;result.push(c);}
   return result;
 };
 const center=chart=>chart.p.reduce((q,v)=>q.add(v),V()).divideScalar(chart.p.length);
 const centers=charts.map(center),panels=[];
 for(let side=0;side<2;side++){
   const chart=charts[side],{stride,columns}=chart,other=centers[1-side].clone().sub(centers[side]).normalize();
   const exterior=[],medial=[];
   for(let r=split;r<rows;r++){
     const [a,b]=curves[r].map(pair=>pair[side]);
     const forward=ordered(a,b,columns),back=ordered(b,a,columns);
     const near=seq=>seq.slice(1,-1).reduce((sum,c)=>sum+chart.p[r*stride+c].dot(other),0)/Math.max(1,seq.length-2);
     if(near(forward)>near(back)){medial[r]=forward;exterior[r]=back;}
     else {medial[r]=back;exterior[r]=forward;}
   }
   const pattern={faces:[],uv:chart.p.map((_,i)=>[i%stride,Math.floor(i/stride)]),periodU:columns};
   const id=(r,c)=>r*stride+c;
   // Preserve the authored periodic chart below and including the
   // branching row; the newly sewn crotch is its upper medial boundary.
   for(let r=1;r<=split;r++)for(let c=0;c<columns;c++){
     const n=(c+1)%columns;pattern.faces.push([id(r-1,c),id(r-1,n),id(r,c)],[id(r,c),id(r-1,n),id(r,n)]);
   }
   // Join the actual varying exterior boundary rows. Advance whichever
   // normalized arclength comes next, preserving both endpoints and all
   // original exterior samples. The source metric uses their actual 3D
   // reference points.
   const arc=(r,seq)=>{
     const ids=seq.map(c=>id(r,c)),s=[0];
     for(let i=1;i<ids.length;i++)s.push(s.at(-1)+chart.p[ids[i]].distanceTo(chart.p[ids[i-1]]));
     const n=s.at(-1);if(!(n>0))throw RangeError('Collapsed sewn chart arc');
     return{ids,t:s.map(x=>x/n)};
   };
   for(let r=split+1;r<rows;r++){
     const a=arc(r-1,exterior[r-1]),b=arc(r,exterior[r]);
     let i=0,j=0;
     while(i<a.ids.length-1||j<b.ids.length-1){
       const u=a.t[i+1]??Infinity,v=b.t[j+1]??Infinity;
       if(u<=v){pattern.faces.push([a.ids[i],a.ids[i+1],b.ids[j]]);i++;}
       else {pattern.faces.push([a.ids[i],b.ids[j+1],b.ids[j]]);j++;}
     }
   }
   const crotch=arc(split,medial[split]);
   const used=new Set(pattern.faces.flat());
   panels.push({pattern,used,crotch,exterior,medial});
 }
 // Correspond the two actual medial branch edges by matching their
 // front/back sewn endpoint identities, then their reference arclength.
 const a=panels[0].crotch,b=panels[1].crotch;
 if(!curves[split].some(([i,j])=>a.ids[0]%charts[0].stride===i&&b.ids[0]%charts[1].stride===j)){
   b.ids.reverse();b.t=b.t.map(x=>1-x).reverse();
 }
 const seam=[];
 const bindArc=(u,t)=>{
   const i=u.t.findIndex(x=>x>=t);
   if(i<=0)return {f:[u.ids[0]],w:[1]};
   const h=(t-u.t[i-1])/(u.t[i]-u.t[i-1]||1);
   return {f:[u.ids[i-1],u.ids[i]],w:[1-h,h]};
 };
 for(const t of [...new Set([...a.t,...b.t])].sort((x,y)=>x-y))seam.push([bindArc(a,t),bindArc(b,t)]);
 for(let r=split+1;r<rows;r++)for(const [u,v] of curves[r]){
   seam.push([{f:[r*charts[0].stride+u],w:[1]},{f:[r*charts[1].stride+v],w:[1]}]);
 }
 return {split,panels,seam};
}

// Topology-preserving material coarsening. The target comes from the
// existing enrolled solver's site count; all actual sewn/open boundaries
// remain explicit. Edge contraction requires the manifold link condition
// and preserves reference face orientation. The source map is only
// provenance: dense display must use the original chart's barycentric
// interpolation, not nearest-site collapse.
function chartDelta(x,origin,period){
 let d=x-origin;if(period)d-=period*Math.round(d/period);return d;
}
function chartTriangle(uv,face,period){
 const a=uv[face[0]],b=uv[face[1]],c=uv[face[2]];
 const x=chartDelta(b[0],a[0],period),y=b[1]-a[1],u=chartDelta(c[0],a[0],period),v=c[1]-a[1];
 return {a,x,y,u,v,det:x*v-y*u};
}
export function fullSewnChart(panel){
 const sites=[...panel.used].sort((a,b)=>a-b),map=new Map(sites.map((v,i)=>[v,i])),edges=new Map();
 const faces=panel.pattern.faces.map(f=>f.map(v=>map.get(v)));
 for(const f of faces)for(let j=0;j<3;j++){const a=f[j],b=f[(j+1)%3],key=Math.min(a,b)+":"+Math.max(a,b);const row=edges.get(key)??{a,b,n:0};row.n++;edges.set(key,row);}
 const protectedSites=[...new Set([...edges.values()].filter(e=>e.n===1).flatMap(e=>[e.a,e.b]))];
 return {faces,uv:sites.map(i=>panel.pattern.uv[i]),periodU:panel.pattern.periodU,sites,sourceMap:Array.from({length:panel.pattern.uv.length},(_,i)=>map.get(i)??null),protectedSites,target:sites.length,achieved:sites.length};
}
export function coarsenSewnChart(panel,reference,target,thickness=0,{assembled=null,protectedSource=[],spacingM=Infinity,boundarySpacingM=thickness}={}){
 const source=panel.pattern.faces,faces=source.map(f=>f.slice()),n=reference.length;
 const incident=Array.from({length:n},()=>new Set()),used=new Set(),parent=Int32Array.from({length:n},(_,i)=>i),version=new Uint32Array(n);
 for(let i=0;i<faces.length;i++)for(const v of faces[i]){incident[v].add(i);used.add(v);}
 const edgeFaces=(a,b)=>[...incident[a]].filter(i=>faces[i]?.includes(b));
 const rings=new Array(n);
 const neighbors=a=>{
   if(rings[a])return rings[a];
   const out=new Set();
   for(const i of incident[a])for(const b of faces[i])if(b!==a)out.add(b);
   return rings[a]=out;
 };
 // A required contact or paired stitch sample names an exact material DOF.
 // Full precision retains every seam address; an interactive paired plan
 // can condense only its redundant, straight material boundary samples.
 const required=new Set(protectedSource);
 for(const i of required)if(!used.has(i))throw RangeError('Invalid protected material address');
 const protectedSites=new Set(required);
 for(const a of used)for(const b of neighbors(a))if(edgeFaces(a,b).length===1){protectedSites.add(a);protectedSites.add(b);}
 // A boundary edge below the current physical support resolution can
 // be condensed only when the authored material boundary is unchanged
 // in its own chart. Preserve the dense point as an interpolated
 // address; no visible material or distinct corner is discarded.
 function redundantBoundary(a,b){
   if(required.has(b)||assembled||!(thickness>0)||!protectedSites.has(a)||!protectedSites.has(b)||reference[a].distanceTo(reference[b])>=boundarySpacingM||edgeFaces(a,b).length!==1)return false;
   const other=[...neighbors(b)].find(v=>v!==a&&edgeFaces(b,v).length===1);
   if(other==null)return false;
   const uv=panel.pattern.uv,period=panel.pattern.periodU,u=uv[a],v=uv[b],w=uv[other];
   const x=chartDelta(w[0],u[0],period),y=w[1]-u[1],p=chartDelta(v[0],u[0],period),q=v[1]-u[1];
   const d=x*x+y*y,t=p*x+q*y;
   return d>0&&t>=0&&t<=d&&Math.abs(x*q-y*p)<=32*Number.EPSILON*Math.max(1,d);
 }
 const seamChord=(a,b)=>panel.welded?.some(path=>path.has(a)&&path.has(b));
 const fixedBoundary=protectedSites.size===required.size,spacing2=spacingM*spacingM;
 const heap=[];
 const push=(a,b)=>{
   if(a===b||!used.has(a)||!used.has(b))return;
   if(protectedSites.has(a)&&protectedSites.has(b)){if(!redundantBoundary(a,b)){if(!redundantBoundary(b,a))return;[a,b]=[b,a];}}
   if(!(protectedSites.has(a)&&protectedSites.has(b))&&(protectedSites.has(b)||!protectedSites.has(a)&&a>b))[a,b]=[b,a];
   const row=[reference[a].distanceToSquared(reference[b]),a,b,version[a],version[b]];
   let i=heap.length;heap.push(row);
   while(i){const p=(i-1)>>1;if(heap[p][0]<=row[0])break;heap[i]=heap[p];i=p;}heap[i]=row;
 };
 const pop=()=>{
   const first=heap[0],last=heap.pop();if(!heap.length)return first;let i=0;
   for(;;){let a=i*2+1;if(a>=heap.length)break;if(a+1<heap.length&&heap[a+1][0]<heap[a][0])a++;if(last[0]<=heap[a][0])break;heap[i]=heap[a];i=a;}
   heap[i]=last;return first;
 };
 for(const a of used)for(const b of neighbors(a))if(a<b)push(a,b);
 const r=V(),normal=(face,out)=>out.subVectors(reference[face[1]],reference[face[0]]).cross(r.subVectors(reference[face[2]],reference[face[0]]));
 const oldNormal=V(),nextNormal=V(),normalAt=(p,f)=>p[f[1]].clone().sub(p[f[0]]).cross(p[f[2]].clone().sub(p[f[0]]));
 const coordinatePrecision=reference.reduce((max,p)=>Math.max(max,...p.toArray().map(x=>Math.abs(x)*2**-23)),Number.MIN_VALUE);
 const preserved=assembled?new Map([...used].map(i=>[i,new Set([i])])):null;
 function exactChartPoint(i,f,geometry){
   const t=chartTriangle(panel.pattern.uv,f,panel.pattern.periodU),coord=panel.pattern.uv[i];if(!t.det)return null;
   const x=chartDelta(coord[0],t.a[0],panel.pattern.periodU),y=coord[1]-t.a[1],b=(x*t.v-y*t.u)/t.det,c=(t.x*y-t.y*x)/t.det,a=1-b-c,eps=32*Number.EPSILON*Math.max(1,Math.abs(a),Math.abs(b),Math.abs(c));
   if(a<-eps||b<-eps||c<-eps)return null;
   return geometry[f[0]].clone().multiplyScalar(a).addScaledVector(geometry[f[1]],b).addScaledVector(geometry[f[2]],c);
 }

 const longest=face=>Math.max(reference[face[0]].distanceTo(reference[face[1]]),reference[face[1]].distanceTo(reference[face[2]]),reference[face[2]].distanceTo(reference[face[0]]));
 const height=(face,normal)=>normal.length()/longest(face);
 // A flat reference chart can be perfectly regular across an actual
 // crease. Check the accepted drape before removing a material address.
 const drapeNormal=V(),changedNormal=V(),reconstructed=V();
 const drapeFace=([a,b,c],out)=>out.subVectors(assembled[b],assembled[a]).cross(r.subVectors(assembled[c],assembled[a]));
 // Each removed address belongs to a surviving face. If that face is
 // modified later, test the old addresses again. Otherwise successive
 // locally valid contractions can add up to a large error in the drape.
 const coverage=assembled&&thickness>0?new Map():null;
 function resolvesPoint(index,replace,assigned){
   const {uv,periodU}=panel.pattern,point=uv[index];
   for(const [i,face] of replace){
     const t=chartTriangle(uv,face,periodU);
     const x=chartDelta(point[0],t.a[0],periodU),y=point[1]-t.a[1];
     const b=(x*t.v-y*t.u)/t.det,c=(t.x*y-t.y*x)/t.det,a=1-b-c;
     const eps=32*Number.EPSILON*Math.max(1,Math.abs(a),Math.abs(b),Math.abs(c));
     if(a<-eps||b<-eps||c<-eps)continue;
     reconstructed.copy(assembled[face[0]]).multiplyScalar(a)
       .addScaledVector(assembled[face[1]],b).addScaledVector(assembled[face[2]],c);
     if(!(reconstructed.distanceToSquared(assembled[index])<=thickness*thickness*.25))return false;
     let row=assigned.get(i);if(!row)assigned.set(i,row=[]);
     row.push(index);
     return true;
   }
   return false;
 }
 contractions:while(heap.length){
   if(fixedBoundary&&used.size<=target)break;
   const [,a,b,av,bv]=pop();if(!used.has(a)||!used.has(b)||version[a]!==av||version[b]!==bv)continue;
   const boundary=redundantBoundary(a,b);
   if(used.size<=target&&!boundary)continue;
   if(protectedSites.has(b)&&!boundary)continue;
   const shared=edgeFaces(a,b);if(shared.length!==(boundary?1:2))continue;
   const na=neighbors(a),nb=neighbors(b),common=[...na].filter(v=>v!==a&&v!==b&&nb.has(v));
   // A global vertex count does not enforce a local physical spacing.
   // Bound newly created material edges only. Never shorten or split an
   // existing authored edge to satisfy a request for finer resolution.
   if(Number.isFinite(spacing2)&&[...nb].some(v=>v!==a&&!na.has(v)&&reference[a].distanceToSquared(reference[v])>spacing2))continue;
   // Preserve genuine boundary segments, including paired contractions.
   // Only a newly created internal diagonal can duplicate a second panel.
   if(panel.welded&&[...nb].some(v=>v!==a&&!na.has(v)&&seamChord(a,v)&&edgeFaces(b,v).length===2))continue;
   const opposite=new Set(shared.flatMap(i=>faces[i].filter(v=>v!==a&&v!==b)));
   if(common.length!==opposite.size||common.some(v=>!opposite.has(v)))continue;
   const replace=[];
   let valid=true;for(const i of incident[b]){
     const f=faces[i];if(f.includes(a))continue;
     const g=f.map(v=>v===b?a:v);
     normal(f,oldNormal);normal(g,nextNormal);
     if(!(oldNormal.dot(nextNormal)>0)||!(chartTriangle(panel.pattern.uv,f,panel.pattern.periodU).det*chartTriangle(panel.pattern.uv,g,panel.pattern.periodU).det>0)||height(g,nextNormal)<Math.min(thickness,height(f,oldNormal))){valid=false;break;}
     if(assembled&&!(drapeFace(f,drapeNormal).dot(drapeFace(g,changedNormal))>0)){valid=false;break;}
     replace.push([i,g]);
   }
   if(valid&&assembled&&thickness>0){
     const patch=[...incident[a]].filter(i=>!faces[i]?.includes(b)).map(i=>faces[i]).concat(replace.map(([,f])=>f)),originals=new Set([...preserved.get(a),...preserved.get(b)]);
     // Every source address previously represented by a neighboring
     // vertex must remain represented if its old chart face changes.
     for(const v of [...na,...nb])for(const i of preserved.get(v)??[])originals.add(i);
     for(const i of originals){
       let certified=false;
       for(const f of patch){
         const q=exactChartPoint(i,f,reference),p=exactChartPoint(i,f,assembled);
         // Preserve intrinsic source metric to its authored coordinate
         // precision, and assembled geometry within its actual cloth
         // half thickness. Independent raw geometry validation follows.
         if(q&&p&&q.distanceTo(reference[i])<=coordinatePrecision&&p.distanceTo(assembled[i])<=thickness*.5){certified=true;break;}
       }
       // Addresses outside the affected chart patch keep their old
       // faces. Only a removed site itself requires a new address.
       if(!certified&&preserved.get(b).has(i)){valid=false;break;}
     }
   }
   if(!valid)continue;
   if(coverage){
     const assigned=new Map();
     if(!resolvesPoint(b,replace,assigned))continue;
     for(const i of incident[b])for(const index of coverage.get(i)??[])
       if(!resolvesPoint(index,replace,assigned))continue contractions;
     for(const i of incident[b])coverage.delete(i);
     for(const [i,row] of assigned)coverage.set(i,row);
   }
   const affected=new Set([...na,...nb,a,b]);
   for(const i of [...incident[b]]){
     const f=faces[i];for(const v of f)incident[v].delete(i);faces[i]=null;
   }
   for(const [i,f] of replace){faces[i]=f;for(const v of f)incident[v].add(i);}
   used.delete(b);if(boundary)protectedSites.delete(b);parent[b]=a;
   if(preserved){for(const i of preserved.get(b))preserved.get(a).add(i);preserved.delete(b);}
   for(const v of affected){version[v]++;rings[v]=undefined;}
   for(const v of affected)if(used.has(v))for(const w of neighbors(v))push(v,w);
 }
 const sites=[...used].sort((a,b)=>a-b),map=new Map(sites.map((v,i)=>[v,i]));
 const root=i=>{while(parent[i]!==i){parent[i]=parent[parent[i]];i=parent[i];}return i;};
 const compactFaces=[],fixedFaces=new Set();
 for(const [i,f] of faces.entries())if(f){
   const next=f.map(v=>map.get(v));
   compactFaces.push(next);
   // A late quality flip cannot invalidate an earlier drape test, alter
   // the mass of a protected vertex or exceed the requested spacing.
   if(coverage?.has(i)||Number.isFinite(spacing2)&&f.some(v=>required.has(v)))fixedFaces.add(next);
 }
 if(thickness>0&&!assembled)conditionSites(compactFaces,sites.map(i=>reference[i]),thickness,sites.map(i=>panel.pattern.uv[i]),panel.pattern.periodU,assembled&&sites.map(i=>assembled[i]),fixedFaces,spacing2,panel.welded?(a,b)=>seamChord(sites[a],sites[b]):null);
 return {faces:compactFaces,uv:sites.map(i=>panel.pattern.uv[i]),periodU:panel.pattern.periodU,
   sites,sourceMap:Array.from({length:n},(_,i)=>map.get(root(i))??null),
   protectedSites:[...protectedSites].map(i=>map.get(i)),target,achieved:sites.length};
}

// Search in authored face order. Bound groups of requested UV points using
// the same rounded expressions as the final barycentric test. This retains
// the first matching triangle, including ties along a crease or welded edge.
// A periodic wrap is discontinuous, so those charts keep the direct scan.
function chartHits(used,coords,triangles,periodU){
 const found=new Map();
 function visitPoint(i,t){
   const coord=coords[i];
   const x=chartDelta(coord[0],t.a[0],periodU),y=coord[1]-t.a[1];
   const b=(x*t.v-y*t.u)/t.det,c=(t.x*y-t.y*x)/t.det,a=1-b-c;
   const eps=32*Number.EPSILON*Math.max(1,Math.abs(a),Math.abs(b),Math.abs(c));
   if(a<-eps||b<-eps||c<-eps)return false;
   found.set(i,{hit:t,weights:[Math.max(0,a),Math.max(0,b),Math.max(0,c)]});
   return true;
 }
 const leaf=12;
 if(periodU||used.length<=leaf||triangles.length<=leaf){
   for(const i of used)for(const t of triangles)if(t.det&&visitPoint(i,t))break;
   return found;
 }
 function build(ids){
   const node={x0:Infinity,x1:-Infinity,y0:Infinity,y1:-Infinity,open:ids.length};
   for(const i of ids){
     const p=coords[i];
     node.x0=Math.min(node.x0,p[0]);node.x1=Math.max(node.x1,p[0]);
     node.y0=Math.min(node.y0,p[1]);node.y1=Math.max(node.y1,p[1]);
   }
   if(ids.length<=leaf)node.ids=ids;
   else{
     const axis=node.x1-node.x0>=node.y1-node.y0?0:1,middle=ids.length>>1;
     ids.sort((a,b)=>coords[a][axis]-coords[b][axis]);
     node.left=build(ids.slice(0,middle));node.right=build(ids.slice(middle));
   }
   return node;
 }
 function visit(node,t){
   if(!node.open)return;
   const x0=node.x0-t.a[0],x1=node.x1-t.a[0],y0=node.y0-t.a[1],y1=node.y1-t.a[1];
   // Products, differences and division by a fixed nonzero determinant
   // are monotone. Evaluate opposite extrema of each weight independently.
   const bx=t.v<0,by=t.u>0,cx=t.y>0,cy=t.x<0;
   const b0=((bx?x1:x0)*t.v-(by?y1:y0)*t.u)/t.det;
   const b1=((bx?x0:x1)*t.v-(by?y0:y1)*t.u)/t.det;
   const c0=(t.x*(cy?y1:y0)-t.y*(cx?x1:x0))/t.det;
   const c1=(t.x*(cy?y0:y1)-t.y*(cx?x0:x1))/t.det;
   const b=Math.max(b0,b1),c=Math.max(c0,c1);
   const a=1-Math.min(b0,b1)-Math.min(c0,c1);
   const eps=32*Number.EPSILON*Math.max(1,a,b,c,-(1-b-c),-b0,-b1,-c0,-c1);
   if(a<-eps||b<-eps||c<-eps)return;
   if(node.ids){
     for(const i of node.ids)if(!found.has(i)&&visitPoint(i,t))node.open--;
   }else{
     visit(node.left,t);visit(node.right,t);
     node.open=node.left.open+node.right.open;
   }
 }
 const root=build(used.slice());
 for(const t of triangles){
   if(!root.open)break;
   if(t.det)visit(root,t);
 }
 return found;
}

// An interactive drape can have a narrow, folded triangle whose edges
// almost cancel. Expressing its residual in those changing edges magnifies
// small solver motions by the inverse altitude. Rotate the actual offset
// instead. A convex blend of rotations cannot lengthen that offset.
function rotatingDetail(reference,base,faces,bindings){
 const x=V(),y=V(),z=V(),frame=new Matrix4();
 const supports=base.map(()=>({area:0,rotation:new Quaternion()}));
 function axes(p,[a,b,c]){
   x.subVectors(p[b],p[a]);y.subVectors(p[c],p[a]);z.crossVectors(x,y);
   return z.lengthSq();
 }
 // Select the largest face incident on a node or one of its immediate
 // neighbors. A node at a narrow folded boundary can itself have only
 // slivers. Sharing each node's frame keeps the rotations continuous
 // between adjacent material triangles.
 for(const f of faces){
   const area=axes(base,f);
   for(const i of f)if(area>supports[i].area){
     supports[i].face=f;supports[i].area=area;
   }
 }
 function orient(target){
   x.normalize();z.normalize();y.crossVectors(z,x).normalize();
   return target.setFromRotationMatrix(frame.makeBasis(x,y,z)).normalize();
 }
 const local=supports.map(s=>({area:s.area,face:s.face}));
 for(const f of faces)for(const i of f)for(const j of f)if(local[j].area>supports[i].area){
   supports[i].face=local[j].face;supports[i].area=local[j].area;
 }
 for(const s of supports)if(s.face){
   axes(base,s.face);
   s.inverse=orient(new Quaternion()).invert();
 }
 const rows=[];
 for(const [i,{f,weights}] of bindings){
   const residual=reference[i].clone();
   for(let j=0;j<3;j++)residual.addScaledVector(base[f[j]],-weights[j]);
   rows.push({i,f,weights,residual});
 }
 const point=V(),v=V();
 return (positions,write)=>{
   for(const s of supports){
     if(s.face&&axes(positions,s.face)>0)orient(s.rotation).multiply(s.inverse).normalize();
     else s.rotation.identity();
   }
   for(const {i,f,weights,residual} of rows){
     point.set(0,0,0);
     for(let j=0;j<3;j++)if(weights[j]){
       const k=f[j];
       v.copy(residual).applyQuaternion(supports[k].rotation).add(positions[k]);
       point.addScaledVector(v,weights[j]);
     }
     write(i,point);
   }
 };
}

// Every original retained dense vertex is bound to a real coarse
// material triangle in the same periodic chart. This is not the collapse
// representative map: that would snap fine material to coarse points.
// Residual detail follows the triangle's tangent and normal frame.
export function bindSewnChart(panel,reference,coarse,{baseOverride,sewnBoundary,nearestMaterial=false}={}){
 const {uv,periodU}=coarse,triangles=coarse.faces.map((f,index)=>({f,index,...chartTriangle(uv,f,periodU)}));
 const bindings=new Map(),base=baseOverride??coarse.sites.map(i=>reference[i]),retained=new Map(coarse.sites.map((v,i)=>[v,i])),incident=new Map();
 for(const t of triangles)for(const i of t.f)if(!incident.has(i)&&t.det)incident.set(i,t);
 const tangent=V(),bitangent=V(),normal=V(),offset=V(),point=V();
 const used=[...panel.used],hits=chartHits(used,panel.pattern.uv,triangles,periodU);
 // A coarsened boundary must still address every original material
 // coordinate. Report all uncovered source addresses together so the
 // paired physical chart can retain exactly the necessary points.
 if(!nearestMaterial){
   const missing=used.filter(i=>!hits.has(i)&&!(retained.has(i)&&incident.has(retained.get(i))));
   if(missing.length){
     const error=new RangeError('Dense source lies outside reconstructed material chart at '+missing[0]);
     error.materialAddresses=missing;throw error;
   }
 }
 for(const i of used){
   const coord=panel.pattern.uv[i];
   let {hit,weights}=hits.get(i)??{};
   if(retained.has(i)&&incident.has(retained.get(i))){const k=retained.get(i),t=incident.get(k);hit=t;weights=t.f.map(v=>v===k?1:0);}
   if(!hit&&nearestMaterial){
     // Native interpolation may put a decoration just beyond the
     // discretized sewn boundary. Its address remains in the original
     // material chart, not a nearest point on the posed body.
     let best=Infinity;
     for(const t of triangles){
       const x=chartDelta(coord[0],t.a[0],periodU),y=coord[1]-t.a[1];
       const tri=new Triangle(V(),V(t.x,t.y,0),V(t.u,t.v,0));
       const q=tri.closestPointToPoint(V(x,y,0),V()),distance=q.distanceToSquared(V(x,y,0));
       if(distance>=best)continue;
       const w=tri.getBarycoord(q,V());if(!w)continue;
       best=distance;hit=t;weights=w.toArray().map(v=>Math.max(0,v));
     }
   }
   if(!hit)throw RangeError('Dense source lies outside reconstructed material chart at '+i);
   const sum=weights.reduce((a,b)=>a+b,0);weights=weights.map(w=>w/sum);
   const {f}=hit,[a,b,c]=f.map(k=>base[k]);
   tangent.subVectors(b,a);bitangent.subVectors(c,a);normal.crossVectors(tangent,bitangent);
   const length=normal.length();
   if(!(length>0))throw RangeError('Degenerate dense binding');
   normal.divideScalar(length);
   point.copy(a).multiplyScalar(weights[0]).addScaledVector(b,weights[1]).addScaledVector(c,weights[2]);
   if(sewnBoundary?.has(i))offset.set(0,0,0);else offset.subVectors(reference[i],point);
   const aa=tangent.lengthSq(),bb=bitangent.lengthSq(),ab=tangent.dot(bitangent),d=aa*bb-ab*ab;
   if(!(d>0))throw RangeError('Unrepresentable dense binding');
   const at=offset.dot(tangent),bt=offset.dot(bitangent);
   bindings.set(i,{f,weights,detail:[(at*bb-bt*ab)/d,(bt*aa-at*ab)/d,offset.dot(normal)]});
 }
 let rotate;
 return {bindings,base,draw(positions,write,interactive=false){
   if(interactive){
     rotate??=rotatingDetail(reference,base,coarse.faces,bindings);
     return rotate(positions,write);
   }
   for(const [i,{f,weights,detail}] of bindings){
     const direct=weights.indexOf(1);if(direct>=0&&detail.every(x=>x===0)){write(i,positions[f[direct]]);continue;}
     const [a,b,c]=f.map(k=>positions[k]);
     tangent.subVectors(b,a);bitangent.subVectors(c,a);normal.crossVectors(tangent,bitangent).normalize();
     point.copy(a).multiplyScalar(weights[0]).addScaledVector(b,weights[1]).addScaledVector(c,weights[2])
       .addScaledVector(tangent,detail[0]).addScaledVector(bitangent,detail[1]).addScaledVector(normal,detail[2]);
     write(i,point);
   }
 }};
}

// The structured trousers' dense mesh uses sixteen signed native material
// interpolation weights per vertex. Recover its original sparse material
// coordinate and side, then locate the true sewn boundary in that chart.
// No garment label or fixed dense row chooses the cut or seam.
export function structuredDenseCharts(g,part,chart,base){
 const it=part.it,geo=it.o.geometry,reference=it.fitOriginalSource??it.source,ix=geo.userData.garmentPattern??geo.index.array;
 const columns=chart.periodU,one=chart.sourceCount/2,{r:split,lo,hi}=chart.branch;
 const coords=[];
 for(let i=0;i<reference.length/3;i++){
   const entries=[];let sideWeight=[0,0],peak=null;
   for(let j=16*i;j<16*(i+1);j++){
     const weight=part.w[j],native=part.id[j]/3;
     if(!weight||native<0||native>=chart.sourceCount)continue;
     const side=native>=one?1:0,k=native%one,r=Math.floor(k/columns),c=k%columns;
     entries.push({weight,side,r,c});sideWeight[side]+=Math.abs(weight);
     if(!peak||Math.abs(weight)>Math.abs(peak.weight))peak=entries.at(-1);
   }
   if(!peak){coords.push(null);continue;}
   const side=sideWeight[1]>sideWeight[0]?1:0,relevant=entries.filter(e=>e.side===side);
   const total=relevant.reduce((sum,e)=>sum+e.weight,0);
   if(!total){coords.push(null);continue;}
   const origin=relevant.reduce((best,e)=>Math.abs(e.weight)>Math.abs(best.weight)?e:best,relevant[0]).c;
   const r=relevant.reduce((sum,e)=>sum+e.weight*e.r,0)/total;
   const c=origin+relevant.reduce((sum,e)=>sum+e.weight*chartDelta(e.c,origin,columns),0)/total;
   coords.push({side,r,c:c-columns*Math.floor(c/columns)});
 }
 const leg=[];
 let first=0,at=0;
 for(const [,faces,count] of it.labels){
   const stride=ix[at+2]-first,rows=count/stride,cols=faces===2*(rows-1)*stride?stride:stride-1;
   const range=coords.slice(first,first+count);
   if(Number.isInteger(rows)&&rows>1&&cols>=3&&faces===2*(rows-1)*cols&&range.every(Boolean)&&range.every(c=>c.side===range[0].side)&&Math.min(...range.map(c=>c.r))<split&&Math.max(...range.map(c=>c.r))>split){
     leg.push({it,first,count,stride,rows,columns:cols,side:range[0].side,p:Array.from({length:count},(_,i)=>V().fromArray(reference,3*(first+i))),coords:range});
   }
   first+=count;at+=3*faces;
 }
 if(leg.length!==2||leg[0].side===leg[1].side||leg[0].rows!==leg[1].rows)return null;
 leg.sort((a,b)=>a.side-b.side);
 const nearest=(ch,r,c)=>{
   let best=Infinity,hit=0;
   for(let j=0;j<ch.stride;j++){const q=ch.coords[r*ch.stride+j],distance=Math.abs(chartDelta(q.c,c,columns));if(distance<best){best=distance;hit=r*ch.stride+j;}}
   return {i:hit,coordinate:ch.coords[hit],distance:best};
 };
 const rowAt=r=>leg.flatMap(ch=>[nearest(ch,r,lo),nearest(ch,r,hi)]).reduce((sum,q)=>sum+q.coordinate.r,0)/4;
 let start=0;
 for(let r=1;r<leg[0].rows;r++)if(Math.abs(rowAt(r)-split)<Math.abs(rowAt(start)-split))start=r;
 const joins=[],boundary=[new Map(),new Map()];
 for(let r=start;r<leg[0].rows;r++)for(const c of [lo,hi]){
   const p=leg.map(ch=>nearest(ch,r,c));joins.push(p.map(q=>q.i));
   const rr=r===start?split:Math.min(one/columns-1,Math.max(split,(p[0].coordinate.r+p[1].coordinate.r)*.5));
   for(let side=0;side<2;side++)boundary[side].set(p[side].i,[c,rr]);
 }
 const sewn=sewnPanelPatterns(leg,joins);if(!sewn)return null;
 const bound=leg.map((ch,side)=>{
   const panel=sewn.panels[side];
   panel.pattern.uv=ch.coords.map((q,i)=>boundary[side].get(i)??[q.c,q.r]);
   // Every actual sewn boundary sample shares the physical material
   // address, while the exterior surface retains the authored relief.
   const coarse={uv:chart.uv,periodU:columns,faces:chart.faces.filter((_,i)=>(chart.sourceFaces[i][0]>=one?1:0)===side),sites:chart.classes.map((_,i)=>i)};
   return bindSewnChart(panel,ch.p,coarse,{baseOverride:base,sewnBoundary:new Set(boundary[side].keys()),nearestMaterial:true});
 });
 return {leg,sewn,bound,coords,joins};
}

// Exact linear native trim displacement address, including the signed
// interpolation stencil on an explicitly removed inner chart cell.
export function structuredTrimBinding(part,chart,vertex){
 const width=chart.periodU,one=chart.sourceCount/2,{lo,hi}=chart.branch,weights=new Map();
 const add=(k,w)=>{if(k==null)throw RangeError('Unbound trim exterior');if(w)weights.set(k,(weights.get(k)??0)+w);};
 for(let j=16*vertex;j<16*(vertex+1);j++)if(part.w[j]){
   const native=part.id[j]/3,w=part.w[j],k=chart.map[native];
   if(k!=null){add(k,w);continue;}
   const side=native>=one?one:0,q=native%one,r=Math.floor(q/width),c=q%width,edge=c-lo<=hi-c?lo:hi,outer=(edge===lo?lo+width-1:hi+1)%width,d=Math.abs(c-edge);
   add(chart.map[side+r*width+edge],w*(1+d));add(chart.map[side+r*width+outer],-w*d);
 }
 return weights;
}
// Details outside the reconstructed leg charts (authored cuffs/waist
// trim) retain their signed native interpolation stencil. The stencil can
// just overlap an omitted interior chart cell at a sewn boundary. Extend
// the *exterior material displacement field* along its actual material
// coordinates there; do not re-create the removed interior membrane.
export function transferStructuredTrim(dense,part,chart,positions,sourcePose,sourceDense,write){
 const width=chart.periodU,one=chart.sourceCount/2,{lo,hi}=chart.branch;
 const displacement=sourcePose.map((p,i)=>{
   const k=chart.map[i];return k==null?null:positions[k].clone().sub(p);
 });
 const extension=i=>{
   if(displacement[i])return displacement[i];
   const side=i>=one?one:0,k=i%one,r=Math.floor(k/width),c=k%width;
   const edge=c-lo<=hi-c?lo:hi,outer=(edge===lo?lo+width-1:hi+1)%width;
   const a=displacement[side+r*width+edge],b=displacement[side+r*width+outer];
   if(!a||!b)throw RangeError('Unbound exterior trim stencil');
   return a.clone().addScaledVector(a.clone().sub(b),Math.abs(c-edge));
 };
 let count=0;
 for(let i=0;i<sourceDense.length/3;i++){
   if(dense.leg.some(ch=>i>=ch.first&&i<ch.first+ch.count)||part.data?.[8*i+7]===2)continue;
   const q=V().fromArray(sourceDense,3*i);
   for(let j=16*i;j<16*(i+1);j++)if(part.w[j]){
     const k=part.id[j]/3;
     if(!Number.isInteger(k)||!sourcePose[k])throw RangeError('Invalid native trim interpolation address');
     q.addScaledVector(extension(k),part.w[j]);
   }
   write(i,q);count++;
 }
 return count;
}

// Derive actual two-panel branch construction from indexed native chart
// geometry and explicit sewing relations, without interpreting garment names.
// The source addresses and render bindings remain available to the native
// physical/renderer adapter. A pair without sufficient sewing evidence
// remains the original article rather than fabricating a branch.
export function reconstructPairedFitted(g,material,{identity='fitted',position=(it,i)=>V().fromArray(it.o.geometry.attributes.position.array,3*i),assembled=null,fullResolution=false,refinement=null}={}){
 const charts=[];
 for(const part of g.parts??[]){
   const it=part.mesh?.it,geo=it?.o?.geometry;
   if(!geo||!it.o.visible)continue;
   const index=geo.userData.garmentPattern??geo.index?.array;
   const source=it.fitOriginalSource??it.source;
   if(!index||!source)continue;
   let first=0,at=0;
   for(const [,faces,count] of it.labels??[]){
     if(part.begin===first&&part.count===count){
       const stride=index[at+2]-first,rows=count/stride;
       const columns=faces===2*(rows-1)*stride?stride:stride-1;
       if(Number.isInteger(rows)&&rows>1&&columns>=3&&faces===2*(rows-1)*columns){
         charts.push({it,part,first,stride,rows,columns,p:Array.from({length:count},(_,i)=>V().fromArray(source,3*(first+i)))});
       }
     }
     first+=count;at+=3*faces;
   }
 }
 const links=new Map();
 const chartAt=(array,index)=>charts.findIndex(c=>(array===c.it.freeWorld||array===c.part.mesh.xyz)&&index/3>=c.first&&index/3<c.first+c.part.count);
 for(const [x,i,y,j] of g.joins??[]){
   let a=chartAt(x,i),b=chartAt(y,j);
   if(a<0||b<0||a===b)continue;
   let u=i/3-charts[a].first,v=j/3-charts[b].first;
   if(a>b){[a,b]=[b,a];[u,v]=[v,u];}
   const key=a+':'+b,join=links.get(key)??{a,b,pairs:[]};join.pairs.push([u,v]);links.set(key,join);
 }
 const result=[];
 for(const {a,b,pairs} of links.values()){
   const pair=[charts[a],charts[b]],sewn=sewnPanelPatterns(pair,pairs);
   if(!sewn)continue;
   const sourceCount=pair.map(ch=>ch.p.length),renderSites=pair.map(()=>new Map()),oldCrotchCount=new Set(sewn.panels.flatMap(p=>p.crotch.t)).size;
   if(refinement)for(let side=0;side<2;side++){
     const r=refinement[side],panel=sewn.panels[side],ch=pair[side];
     if(!r)continue;
     const originalUsed=panel.used,free=Array.from({length:ch.p.length},(_,i)=>i).filter(i=>!originalUsed.has(i));
     panel.pattern={...panel.pattern,faces:r.faces,uv:r.uv};panel.used=new Set(r.faces.flat());if(r.seamArc)panel.crotch=r.seamArc;
     // Keep every original material and attachment index. New physical
     // sites borrow only unreferenced display storage; this is not a
     // material identity or an alteration of source reference geometry.
     for(const i of panel.used)if(i<sourceCount[side])renderSites[side].set(i,i);
     for(const q of r.newSites){renderSites[side].set(q.i,free.length?free.shift():null);}
     ch.p=r.reference;ch.sourceCount=sourceCount[side];ch.renderSites=renderSites[side];ch.renderSource=new Map([...renderSites[side]].filter(([,j])=>j!=null).map(([i,j])=>[j,i]));ch.refinement=r;
   }
   if(refinement?.every(r=>r.seamArc)){
     const [a,b]=sewn.panels.map(p=>p.crotch);
     if(a.t.length!==b.t.length||a.t.some((t,i)=>t!==b.t[i]))throw RangeError('Refined sewn curve lacks matched knots');
     sewn.seam=a.ids.map((i,j)=>[{f:[i],w:[1]},{f:[b.ids[j]],w:[1]}]).concat(sewn.seam.slice(oldCrotchCount));
   }
   const coarse=sewn.panels.map((panel,side)=>fullResolution||refinement?.[side]?.newSites.length?fullSewnChart(panel):coarsenSewnChart(panel,pair[side].p,pair[side].part.s.sites.length,material.thickness,{assembled:assembled?.[side]??null}));
   const pieces=coarse.map((c,side)=>{
     const ch=pair[side],base=c.sites.map(i=>ch.p[i]),posed=c.sites.map(i=>assembled?assembled[side][i]:position(ch.it,ch.first+i));
     return authoredPiece(identity+'/'+ch.part.start+'/'+side,material,base,{...c,integration:{shell:'coupled-implicit'}},posed);
   });
   const dense=coarse.map((c,side)=>bindSewnChart(sewn.panels[side],assembled?assembled[side]:pair[side].p,c));
   const binding=(edge,side)=>{
     const weights=new Map(),samples=[];
     for(let j=0;j<edge.f.length;j++){
       const row=dense[side].bindings.get(edge.f[j]);
       if(!row)throw RangeError('Unbound authored seam');
       if(edge.w[j])samples.push(materialSample(row,edge.w[j]));
       for(let k=0;k<row.f.length;k++)if(row.weights[k]>32*Number.EPSILON)weights.set(row.f[k],(weights.get(row.f[k])??0)+row.weights[k]*edge.w[j]);
     }
     const f=[...weights.keys()],sum=[...weights.values()].reduce((x,y)=>x+y,0);
     return {id:pieces[side].m.id,binding:{f,w:f.map(i=>weights.get(i)/sum),samples}};
   };
   const seams=sewn.seam.map(([x,y])=>({a:binding(x,0),b:binding(y,1),slack:0,boundaryJoin:true}));
   result.push({charts:pair,sewn,coarse,pieces,dense,seams,sourceJoins:pairs});
 }
 return result;
}

export function authoredPiece(id,material,base,pattern,positions=base){
 const p=positions.map(v=>v.clone()),prev=p.map(v=>v.clone());
 const m={id,root:id,form:'garment',parent:null,revision:0,material,...pattern,
   p,prev,referenceP:base.map(v=>v.clone()),contactNodes:{}};
 const shell=constraints(m);
 const inv=shell.inv.slice();
 const bounds=new Box3().setFromPoints(base),center=bounds.getCenter(V());
 center.y=bounds.max.y;
 return {m,base,center,inv,factors:[1,1,1]};
}

// Resize the unstrained metric, preserving the velocity, reference mass,
// grain and viscoelastic memory. Redistribute new length from the opening.
// Never contract the live surface through a body to initialize a tight fit.
export function fitPiece(article,factors,project){
 const {m,base,center,inv}=article;
 if(equalAxes(article.factors,factors))return false;
 const scaled=base.map(v=>v.clone().sub(center).multiply(V(...factors)).add(center));
 const proposed={...m,referenceP:scaled};
 try{
   if(!factors.every(x=>x>0&&Math.fround(x)>0&&Number.isFinite(Math.fround(x))))throw RangeError();
   const next=constraints(proposed);
   if(!next.tris.every(t=>Number.isFinite(t.A)&&t.A>0))throw RangeError();
 }catch(e){throw new FitGeometryError('Invalid garment metric');}
 const ratio=V(...factors.map((v,i)=>Math.max(1,v)/Math.max(1,article.factors[i])));
 const opening=V(),sum=V(),candidate=V();
 let count=0;
 for(let i=0;i<base.length;i++)if(base[i].y===center.y){
   opening.add(m.p[i]);sum.add(base[i]);count++;
 }
 opening.addScaledVector(center,count).sub(sum).divideScalar(count);
 const fitted=m.p.map(p=>{
   candidate.copy(p).sub(opening).multiply(ratio).add(opening);
   if(!candidate.toArray().every(x=>Number.isFinite(Math.fround(x/unit))))
     throw new FitGeometryError('Fit exceeds native coordinates');
   project?.(candidate,p);
   return candidate.clone();
 });
 for(let i=0;i<m.p.length;i++){
   const p=m.p[i],candidate=fitted[i];
   m.prev[i].add(candidate).sub(p);
   p.copy(candidate);
 }
 article.factors=factors.slice();
 m.referenceP=scaled;
 invalidate(m);
 constraints(m).inv=inv.slice();
 return true;
}

// The resident normally solves in the portrait's local frame. Expose
// the same free vertices in room space, with last-frame motion for CCD.
// Do not allow a late contact response to modify a replacement pattern.
export function worldSurfaces(articles,matrix,version,commit,reset=false){
 const scale=matrix.getMaxScaleOnAxis();
 const meshes=articles.map(article=>{
   const {m}=article;
   let world=article.world;
   if(!world||world.metric!==m.referenceP||world.scale!==scale){
     const mesh={...m,p:m.p.map(()=>V()),prev:m.prev.map(()=>V()),
       referenceP:m.referenceP?.map(q=>q.clone().multiplyScalar(scale)),
       ...(m.faceCharts?{uv:m.uv.map(q=>q.map(x=>x*scale)),
         faceCharts:new Map(Array.from(m.faceCharts,([face,c])=>[face,{...c,uv:c.uv.map(q=>q.map(x=>x*scale))}]))}:{})};
     world=article.world={mesh,metric:m.referenceP,scale};
     constraints(mesh).inv=article.inv.map(v=>v/(scale*scale));
   }
   const {mesh}=world;
   mesh.contacts=m.contacts;mesh.tension=m.tension;mesh.rejection=m.rejection;
   mesh.contactNodes=m.contactNodes;mesh.contactEstimate=m.contactEstimate;
   mesh.stepSeconds=m.stepSeconds;
   mesh.worldStart??=m.p.map(()=>V());
   const continuous=!reset&&!m.rejection&&!world.rejected&&world.frame===version-1;
   for(let i=0;i<m.p.length;i++){
     if(world.frame===version)mesh.worldStart[i].copy(mesh.p[i]);
     else if(continuous)sweepStart(m,i,mesh.worldStart[i]).applyMatrix4(world.lastMatrix);
     else mesh.worldStart[i].copy(m.p[i]).applyMatrix4(matrix);
     mesh.p[i].copy(m.p[i]).applyMatrix4(matrix);
     mesh.prev[i].copy(m.prev[i]).applyMatrix4(matrix);
   }
   world.frame=version;world.rejected=!!m.rejection;
   (world.lastMatrix??=new Matrix4()).copy(matrix);
   return mesh;
 });
 const inverse=new Matrix4().copy(matrix).invert();
 let committed=false;
 return {meshes,commit(){
   if(committed)return false;
   committed=true;
   return commit(version,()=>{
     for(let j=0;j<articles.length;j++){
       const {m}=articles[j],mesh=meshes[j];
       for(let i=0;i<m.p.length;i++){
         m.p[i].copy(mesh.p[i]).applyMatrix4(inverse);
         m.prev[i].copy(mesh.prev[i]).applyMatrix4(inverse);
       }
     }
   });
 }};
}

// An authored tape in a private pattern has a centreline and actual width
// on its high-resolution mesh. Supply the missing transverse DOF by two
// flanking rows. The original centreline and both sewn ends survive.
function tape(base,placed,pattern,first,count,half){
 const direction=V(),across=V(),previous=V(),side=V(1,0,0);
 for(let i=0;i<count;i++){
   const j=first+i;
   direction.subVectors(base[Math.min(j+1,first+count-1)],base[Math.max(first,j-1)]).normalize();
   if(i===0&&Math.abs(direction.x)>.95)side.set(0,0,1);
   across.copy(side).addScaledVector(direction,-side.dot(direction)).normalize();
   if(!across.lengthSq())across.copy(previous);
   previous.copy(across);side.copy(across);
   pattern.uv[j]=[0,i];
   for(const sign of [-1,1]){
     const k=base.length;
     base.push(base[j].clone().addScaledVector(across,sign*half));
     placed.push(placed[j].clone().addScaledVector(across,sign*half));
     pattern.uv[k]=[sign*.25,i];
     if(i)pattern.faces.push([j-1,k-2,j],[j,k-2,k]);
   }
 }
}

const xyz=(a,i)=>V().fromArray(a,3*i).multiplyScalar(unit);
function ringInto(pattern,first,columns,rows){
 const {faces,uv}=ringPattern(columns,rows);
 for(const f of faces)pattern.faces.push(f.map(k=>k+first));
 uv.forEach((q,i)=>{pattern.uv[first+i]=q;});
 pattern.periodU=columns;
}
const pair=(m,i,j,slack=0)=>({a:point(m,i),b:point(m,j),slack});
function fasteningLinks(group,controls){
 const {pairs}=group.g.closure,m=group.articles[0].m;
 const links=[],closed=[];
 for(let k=0;k<pairs.length;k++){
   const [a,b]=pairs[k];
   // Keep the fly stop, button and every graded zipper pair, including
   // the open allowances. Only the engaged subset reports closure load.
   const fraction=k===0?0:k===1?Number(controls.button!==false):
     Math.max(0,Math.min(1,(controls.zip??1)*(pairs.length-2)-(pairs.length-1-k)));
   const link=pair(m,a,b,unit*(1.95-1.75*fraction));
   links.push(link);
   if(fraction>0)closed.push(link);
 }
 return {links,closed};
}
function installLinks(links,saved){
 if(saved.length!==links.length)throw RangeError('Wardrobe seam count changed');
 for(const [j,link] of links.entries()){
   const source=saved[j];
   for(const key of ['forceEstimateN','slipM','strain']){
     if(source[key]===undefined)delete link[key];else link[key]=source[key];
   }
 }
}
function appendLink(links,m,i,j,slack){
 if(i!==j&&m.p[i]&&m.p[j])links.push(pair(m,i,j,slack));
}
function topPattern(g,base,placed,shape){
 const pattern=ringPattern(shape.width,shape.rows);
 const starts=g.seams.map(s=>s[0]/3);
 for(let j=0;j<starts.length;j+=2){
   const first=starts[j],n=starts[j+1]-first+1;
   // Estimate half width from transverse offsets of the bound mesh.
   const spans=[];
   for(const {it,ix,w} of g.meshes){
     for(let i=0;i<it.source.length/3;i++){
       let best=0,k;
       for(let j=16*i;j<16*i+16;j++)if(w[j]>best){best=w[j];k=ix[j]/3;}
       if(k>=first&&k<first+n)spans.push(Math.abs(it.source[3*i]-base[k].x));
     }
   }
   spans.sort((a,b)=>a-b);
   tape(base,placed,pattern,first,n,spans[Math.floor(.9*spans.length)]||base[first].distanceTo(base[first+1])*.5);
 }
 return pattern;
}

// Clustering a dense render triangle onto adjacent simulation sites can
// place one site almost on a generated diagonal. Flip only internal
// diagonals where the shared tangent projection keeps both orientations
// and strictly improves the worst aspect ratio. Vertex IDs, boundary
// edges and seam bindings are immutable.
function conditionSites(faces,base,thickness,uv=null,period=0,assembled=null,fixedFaces,spacing2=Infinity,blockedDiagonal=null){
 const normal=([a,b,c])=>V().subVectors(base[b],base[a]).cross(V().subVectors(base[c],base[a]));
 const longest=([a,b,c])=>Math.max(base[a].distanceToSquared(base[b]),base[a].distanceToSquared(base[c]),base[b].distanceToSquared(base[c]));
 const quality=f=>normal(f).length()/longest(f);
 if(!faces.some(t=>!fixedFaces?.has(t)&&normal(t).lengthSq()<thickness*thickness*longest(t)))return;
 for(;;){
   const edges=edgesOf(faces);
   let changed=false;
   for(const {faces:pair,a,b,opposite:[c,d]} of edges.values()){
     if(pair.length!==2||edges.has(edge(c,d))||blockedDiagonal?.(c,d))continue;
     if(pair.some(f=>fixedFaces?.has(f))||base[c].distanceToSquared(base[d])>spacing2)continue;
     if(pair.every(t=>normal(t).length()>=thickness*Math.sqrt(longest(t))))continue;
     const [f,g]=pair,u=[c,d,b],v=[d,c,a];
     const n=normal(f).normalize(),p=normal(g).normalize();
     if(n.dot(p)<=0||normal(u).dot(n)<=0||normal(v).dot(p)<=0)continue;
     if(uv&&(!(chartTriangle(uv,f,period).det*chartTriangle(uv,u,period).det>0)||!(chartTriangle(uv,g,period).det*chartTriangle(uv,v,period).det>0)))continue;
     if(!(Math.min(quality(u),quality(v))>Math.min(quality(f),quality(g))))continue;
     if(assembled){
       const actual=([i,j,k])=>V().subVectors(assembled[j],assembled[i]).cross(V().subVectors(assembled[k],assembled[i]));
       if(!(actual(f).dot(actual(u))>0&&actual(g).dot(actual(v))>0))continue;
     }
     faces[faces.indexOf(f)]=u;faces[faces.indexOf(g)]=v;
     changed=true;break;
   }
   if(!changed)break;
 }
}

// Fit meshes are unstructured. Map *indexed adjacent faces*, never closest
// world-space neighbors, back onto the authored sample sites. Keep their
// stitch graph separate from the resulting membrane surface.
function fittedPattern(g,parts,base,start,thickness){
 const faces=[],seen=new Set(),incidence=base.map(()=>0),adj=base.map(()=>new Set());
 const side=V(),other=V();
 function add(a,b,c){
   if(!base[a]||!base[b]||!base[c]||a===b||b===c||c===a)return;
   const key=[a,b,c].sort((i,j)=>i-j).join(',');
   if(seen.has(key))return;
   const area=side.subVectors(base[b],base[a]).cross(other.subVectors(base[c],base[a])).length();
   if(area<1e-14)return;
   faces.push([a,b,c]);seen.add(key);
   incidence[a]++;incidence[b]++;incidence[c]++;
 }
 for(const part of parts){
   const {s,i,begin,count,mesh}=part,geometry=mesh.it.o.geometry;
   const index=geometry.userData.garmentPattern||geometry.index.array;
   const site=[];
   for(let j=0;j<count;j++){
     let best=-1;
     for(let k=4*(i+j);k<4*(i+j+1);k++)if(s.weights[k]>best){
       best=s.weights[k];site[begin+j]=s.ix[k]+part.start-start;
     }
   }
   for(let j=0;j<index.length;j+=3)add(site[index[j]],site[index[j+1]],site[index[j+2]]);
 }
 // A site on a narrow binding may not dominate any output vertex. Use
 // its incident authored edges to recover a local triangle in that case.
 for(let j=0;j<g.edges.length;j+=4){
   const a=g.edges[j]/3-start,b=g.edges[j+1]/3-start;
   if(adj[a]&&adj[b]){adj[a].add(b);adj[b].add(a);}
 }
 for(let i=0;i<base.length;i++)if(!incidence[i]){
   const near=[...adj[i]].sort((a,b)=>base[a].distanceToSquared(base[i])-base[b].distanceToSquared(base[i]));
   for(let j=1;j<near.length&&!incidence[i];j++)add(i,near[0],near[j]);
 }
 conditionSites(faces,base,thickness);
 const center=new Box3().setFromPoints(base).getCenter(V());
 const uv=base.map(p=>[Math.atan2(p.x-center.x,p.z-center.z),p.y]);
 return {faces,uv,periodU:2*Math.PI};
}

// Project by the enrolled pattern weights. Offsets contain the authored
// piping, embroidery and trim. Always evaluate against the bind frame,
// rather than accumulating independently rounded render displacements.
function bindOutput(group,part){
 const fitted=!!part.s,it=fitted?part.mesh.it:part.it;
 const first=fitted?part.begin:0,end=fitted?first+part.count:it.freeWorld.length/3;
 const index=fitted?part.s.ix:part.ix??part.id,w=fitted?part.s.weights:part.w??part.weight;
 const target=it.o.geometry.attributes.position,offset=Float64Array.from(it.freeWorld);
 const rows=new Uint32Array(end-first+1),ids=[],weights=[];
 for(let i=first;i<end;i++){
   const j=part.offset?part.offset[i]:fitted?4*(part.i+i-first):16*i;
   const last=part.offset?part.offset[i+1]:j+(fitted?4:16);
   let total=0;
   if(index&&w&&part.data?.[8*i+7]!==2)for(let k=j;k<last;k++){
     const a=fitted?3*(part.start+index[k]):index[k];
     if(!w[k]||!(a>=0&&a+2<group.p.length))continue;
     ids.push(a);weights.push(w[k]);total+=w[k];
   }
   if(!total&&part.data?.[8*i+7]!==2){
     let at=0,best=Infinity;
     for(let k=0;k<group.p.length;k+=3){
       const d=(group.p[k]-offset[i*3])**2+(group.p[k+1]-offset[i*3+1])**2+(group.p[k+2]-offset[i*3+2])**2;
       if(d<best){at=k;best=d;}
     }
     ids.push(at);weights.push(1);total=1;
   }
   rows[i-first+1]=ids.length;
   if(total)for(let k=rows[i-first];k<ids.length;k++){
     weights[k]/=total;
     for(let d=0;d<3;d++)offset[i*3+d]-=group.p[ids[k]+d]*weights[k];
   }
 }
 return ()=>{
   if(!it.o.visible)return;
   for(let i=first;i<end;i++){
     const a=rows[i-first],b=rows[i-first+1];
     if(a===b)continue;
     for(let d=0;d<3;d++){
       let v=offset[3*i+d];
       for(let j=a;j<b;j++)v+=weights[j]*group.p[ids[j]+d];
       it.freeWorld[3*i+d]=v;target.array[3*i+d]=unit*v;
     }
   }
   target.needsUpdate=true;
   it.o.geometry.boundingBox=it.o.geometry.boundingSphere=null;
 };
}

// Permanently stitch an authored open edge to the garment surface.
// Resolve these locations once, while the parts are laid out. Changing
// stance and loading the seam cannot select a different material sample.
export function sewEdge(m,edge,targets){
 const tri=new Triangle(),near=V(),weights=V();
 return edge.map(i=>{
   const at=m.p[i];
   let best=Infinity,b;
   for(const target of targets){
     for(const f of target.faces){
       tri.set(target.p[f[0]],target.p[f[1]],target.p[f[2]]).closestPointToPoint(at,near);
       const d=at.distanceToSquared(near);
       if(d>=best||!tri.getBarycoord(near,weights))continue;
       const w=weights.toArray().map(x=>Math.max(0,x)),sum=w[0]+w[1]+w[2];
       if(!(sum>0))continue;
       best=d;b={id:target.id,binding:{f,w:w.map(x=>x/sum)}};
     }
   }
   if(!b)throw new RangeError('Missing garment seam surface');
   return {a:point(m,i),b,slack:Math.sqrt(best)};
 });
}

// The paired hosiery grids live in their parent render buffer but have
// their own physical vertices. Import the authored foot and cuff sampling
// intervals and reconstruct dense detail as offsets from bilinear weights.
function hosiery(g){
 const records=[],rest=[],parts=[];
 for(const panel of g.panels)for(const [first,n] of panel.socks||[]){
   const it=panel.it,src=it.fitOriginalSource??it.source;
   const index=it.o.geometry.index.array,k=index.indexOf(first),at=k-k%3;
   const stride=Math.max(index[at],index[at+1],index[at+2])-first;
   const w=stride-1,h=n/stride-1;
   if(!(w>1&&h>1&&Number.isInteger(h)))throw RangeError('Unrecognized cuff chart');
   const foot=!(parts.length%2);
   const cols=foot?w/3:w/4,rows=foot?h/2+1:Math.ceil(h/2)+1;
   if(!Number.isInteger(cols)||!Number.isInteger(rows))throw RangeError('Unrecognized hosiery pitch');
   const start=rest.length/3;
   for(let r=0;r<rows;r++)for(let c=0;c<cols;c++){
     const v=r*h/(rows-1),i=3*(first+Math.floor(v)*stride+c*w/cols);
     for(let d=0;d<3;d++)rest.push((src[i+d]+(v%1? (v%1)*(src[i+d+3*stride]-src[i+d]):0))/unit);
   }
   for(let r=0;r<=h;r++)for(let c=0;c<=w;c++){
     const u=c*cols/w,v=r*(rows-1)/h,a=Math.floor(u),b=Math.floor(v);
     const ids=[],weight=[];
     for(let j=0;j<=1;j++)for(let i=0;i<=1;i++){
       const t=(j?v-b:1-v+b)*(i?u-a:1-u+a);
       if(t>0){ids.push(3*(start+(b+j)*cols+(a+i)%cols));weight.push(t);}
     }
     const o=3*(first+r*stride+c);
     const delta=[0,1,2].map(d=>src[o+d]/unit-ids.reduce((sum,id,i)=>sum+weight[i]*rest[id+d],0));
     records.push({it,ids,weight,delta,o});
   }
   parts.push({start,cols,rows,foot});
 }
 const p=Float32Array.from(rest);
 return {rest,p,parts,render(){
   for(const {it,ids,weight,delta,o} of records)for(let d=0;d<3;d++){
     const x=ids.reduce((sum,id,i)=>sum+weight[i]*p[id+d],delta[d]);
     it.freeWorld[o+d]=x;
     it.o.geometry.attributes.position.array[o+d]=unit*x;
   }
 }};
}

export function buildGroup(id,p,weave,config){
 const {upper,identity,material,topology}=config;
 const g=id==='tops'?weave.upper.active:id==='pants'?weave.pants.current:id==='socks'?weave.pants.current.hosiery:
   weave.outer.garments.find(o=>o.P===p)??weave.stretch.groups.find(c=>c.g?.p===p)?.g;
 if(!g)return;
 const group={id,p,g,articles:[],links:[],lookup:[]},links=group.links;
 const parts=g.meshes&&g.rest&&g.constraint?g.meshes:g.panels&&g.dist?g.panels:g.pieces??g.parts;
 const v=id==='tops'?weave.upper.V:g.V??g.v;
 const source=g.rest??g.S??g.P;
 const src=config.originals?.get(g)??source.slice();
 config.originals?.set(g,src);
 function panel(first,n,slot,chart){
   const base=Array.from({length:n},(_,i)=>xyz(src,first+i));
   if(g.nl)for(let i=g.nl;i<base.length;i++)base[i].x*=-1;
   const placed=Array.from({length:n},(_,i)=>xyz(p,first+i));
   const pattern=chart(base,placed);
   const piece=authoredPiece('wardrobe/'+identity[slot]+'/'+id+'/'+first,material[slot],base,pattern,placed);
   Object.assign(piece,{first,n,slot,group});
   group.articles.push(piece);
   for(let i=0;i<n;i++)group.lookup[first+i]={m:piece.m,i};
   return piece.m;
 }
 if(id==='tops'){
   const shape=topology(g);
   const m=panel(0,p.length/3,'top',(base,placed)=>topPattern(g,base,placed,shape));
   group.articles[0].opening=shape;
   for(const [i,a,b,t] of g.seams)links.push({a:point(m,i/3),b:{id:m.id,binding:{f:[a/3,b/3],w:[1-t,t]}},slack:0});
 }else if(id==='socks'){
   let foot;
   for(const {start,cols,rows,foot:isFoot} of g.parts){
     const m=panel(start,cols*rows,'bottom',()=>ringPattern(cols,rows));
     if(isFoot)foot=m;
     else links.push(...sewEdge(m,Array.from({length:cols},(_,i)=>i),[foot]));
   }
 }else if(g.nl){
   let width=0;
   for(let i=0;i<g.dist.length;i+=5)if(g.dist[i+1]===0&&g.dist[i+3]===g.dist[3]){width=g.dist[i]/3+1;break;}
   if(!(width>=3&&g.nl%width===0))throw RangeError('Unrecognized trouser ring');
   const m=panel(0,p.length/3,'bottom',()=>{
     const pattern=ringPattern(width,g.nl/width);
     ringInto(pattern,g.nl,width,g.nl/width);
     return pattern;
   });
   for(let i=0;i<g.sewn.length;i+=4)appendLink(links,m,g.sewn[i]/3,g.sewn[i+1]/3,g.sewn[i+2]*unit);
 }else if(g.S){
   const m=panel(0,p.length/3,'top',(base,placed)=>{
     const pattern={uv:[],faces:[]};
     for(const {start,w,h} of g.panels){
       ringInto(pattern,start/3,w,h);
       for(let i=start/3;i<start/3+w*h;i++)pattern.uv[i][0]/=w;
     }
     pattern.periodU=1;
     for(const s of g.strings){
       const i=s.start/3,end=g.panels.find(p=>p.start>s.start)?.start/3||p.length/3;
       tape(base,placed,pattern,i,end-i,base[i].distanceTo(base[i+1])*.5);
     }
     return pattern;
   });
   group.articles[0].opening=config.outer?.(g);
   const edges=constraints(m).edges;
   for(let i=0;i<g.E.length;i+=4){
     const a=g.E[i]/3,b=g.E[i+1]/3;
     if(g.region[a]!==g.region[b]||!edges.has(Math.min(a,b)+':'+Math.max(a,b))&&g.E[i+3]>.9)
       appendLink(links,m,a,b,g.E[i+2]*unit);
   }
 }else{
   const sections=new Map();
   for(const part of parts)if(part.mesh.it.o.visible){
     if(!sections.has(part.start))sections.set(part.start,[]);
     sections.get(part.start).push(part);
   }
   for(const [start,section] of sections){
     const n=section[0].s.sites.length;
     const slot=upper(section[0].mesh.it)||section[0].mesh.it.k==='Swim'?'top':'bottom';
     panel(start,n,slot,base=>fittedPattern(g,section,base,start,material[slot].thickness));
   }
   const address=(xyz,index)=>{
     const vertex=index/3;
     const part=parts.find(p=>(p.mesh.it.freeWorld===xyz||p.mesh.xyz===xyz)&&vertex>=p.begin&&vertex<p.begin+p.count);
     if(!part)return;
     const o=group.lookup[part.start];
     if(!o)return;
     const at=4*(part.i+vertex-part.begin);
     const f=Array.from(part.s.ix.subarray(at,at+4)),w=Array.from(part.s.weights.subarray(at,at+4));
     const sum=w.reduce((s,v)=>s+v,0);
     return sum?{id:o.m.id,binding:{f,w:w.map(q=>q/sum)}}:null;
   };
   for(const [x,i,y,j] of g.joins){
     const a=address(x,i),b=address(y,j);
     if(a&&b)links.push({a,b,slack:0});
   }
 }
 group.render=id==='socks'?[g.render]:parts.map(part=>bindOutput(group,part));
 group.output=()=>{
   for(const {m,first,n} of group.articles){
     for(let i=0;i<n;i++){
       const k=3*(first+i);
       for(let d=0;d<3;d++){
         p[k+d]=m.p[i].getComponent(d)/unit;
         if(v)v[k+d]=(p[k+d]-m.prev[i].getComponent(d)/unit)/(m.stepSeconds||1/45);
       }
     }
   }
   for(const render of group.render)render();
 };
 return group;
}

// Contact with skin is sampled in its original lattice. The native
// occupancy sweep is an additional obstacle inside each shared iteration,
// not a pose target. Fingers are analytic swept spheres against faces.
export function skinObstacle(barrier){return sampledSkinObstacle(barrier,unit);}
// A newly visible article, a change of pose or a resize can already
// overlap the sampled support at the beginning of an interval. Advance the
// occupied boundary once before adaptive retries. Repeating the entire
// imposed displacement for every shorter trial injects unbounded velocity.
export function projectSkin(m,skin){
 let maxDepth=0;
 const at=V(),fresh=!m.stepSeconds,overlap=[];
 for(let i=0;i<m.p.length;i++){
   const p=m.p[i];
   at.copy(p);
   if(!skin.project(p,p))continue;
   const depth=at.distanceTo(p);
   maxDepth=Math.max(maxDepth,depth);
   if(fresh)overlap.push({i,depth});
 }
 if(fresh&&overlap.length){
   // At a first placement near the middle of a solid, the two local
   // nearest exits can be on opposite sides. Also test skin CCD from
   // adjacent exterior material samples. Accept only a lower *physical*
   // energy on every incident element and hinge. No vertex is pinned.
   const s=constraints(m),tris=m.p.map(()=>[]),bends=m.p.map(()=>[]);
   for(const t of s.tris)for(const i of t.face)tris[i].push(t);
   for(const h of s.bends)for(const i of [h.a,h.b,h.c,h.d])bends[i].push(h);
   const local={...s,inv:[]},best=V(),delta=V();
   const energy=()=>{
     const e=shellEnergy(local,1);
     return e.membraneJ+e.bendingJ;
   };
   overlap.sort((a,b)=>a.depth-b.depth);
   const waiting=new Set(overlap.map(o=>o.i));
   for(const {i} of overlap){
     waiting.delete(i);
     local.tris=tris[i];local.bends=bends[i];
     const p=m.p[i];
     best.copy(p);
     let low=energy();
     for(const j of s.neighbors[i]){
       if(waiting.has(j))continue;
       const start=m.p[j];
       delta.subVectors(start,m.prev[j]);
       for(const carry of [false,true]){
         if(carry&&!delta.lengthSq())continue;
         p.copy(m.prev[i]);
         if(carry)p.add(delta);
         skin.project(p,start,false);
         if(p.distanceToSquared(start)<1e-14)continue;
         const next=energy();
         if(next<low){best.copy(p);low=next;}
       }
     }
     p.copy(best);
   }
   for(let i=0;i<m.p.length;i++)m.prev[i].copy(m.p[i]);
 }
 return maxDepth;
}
// A freshly assembled article has no velocity yet. The posed support
// can displace adjacent samples to different sides of the same contact
// cell. Reduce the resulting prestress with the shared shell and contact
// kernels before the first dynamic interval. Keep only descent steps.
// Never reset a worn article, advance its history or constrain a joint.
export function* settlePlacementSteps(meshes,skin,dt,seams=[],shouldYield){
 const fresh=meshes.filter(m=>!m.stepSeconds);
 if(!fresh.length)return;
 const shells=fresh.map(constraints),joins=placementSeams(fresh,seams);
 function energy(){
   let value=joins.energy();
   for(const s of shells){
     const e=shellEnergy(s,dt);
     value+=e.membraneJ+e.bendingJ;
   }
   return value;
 }
 let before=energy();
 if(!(before>1e-10))return;
 const initial=before;
 let passes=0;
 for(;passes<24;passes++){
   if(shouldYield?.())yield;
   for(const s of shells){if(s.projected){s.projectTrial=skin.projectTrial;s.beginTrial=s.acceptTrial=undefined;}beginShell(s,dt);}
   joins.reset();
   for(let k=0;k<2;k++){
     for(const s of shells)solveShell(s,dt);
     joins.solve(dt);
   }
   softContacts(fresh,constraints,dt,undefined,{seamAdjacency:joins.adjacency});
   for(const m of fresh)for(let i=0;i<m.p.length;i++)skin.project(m.p[i],m.prev[i],false);
   const after=energy();
   if(!(after<before)){
     for(const m of fresh)for(let i=0;i<m.p.length;i++)m.p[i].copy(m.prev[i]);
     break;
   }
   for(const m of fresh)for(let i=0;i<m.p.length;i++)m.prev[i].copy(m.p[i]);
   const converged=before-after<=1e-8;
   before=after;
   if(shouldYield?.())yield;
   if(converged)break;
 }
 return {initialJ:initial,relaxedJ:before,passes};
}
export function settlePlacement(meshes,skin,dt,seams=[]){
 return immediate(settlePlacementSteps(meshes,skin,dt,seams));
}
// A native patch is a candidate material address. Test the triangles at
// that address against both tip probes; a vertex-only test misses contact
// inside a coarse triangle, and the cached address alone survives a slip.
const incidentFaces=new WeakMap();
function garmentPinch(group,hit,hand,reset){
 const tips=hand.probes.filter(p=>p.tip&&p.r>0);
 const closest=q=>tips.reduce((p,v)=>!p||v.p.distanceToSquared(q)<p.p.distanceToSquared(q)?v:p,null);
 if(!tips.length||!hand.thumb||!hand.index)return 0;
 const t=closest(hand.thumb),i=closest(hand.index);
 if(t===i)return 0;
 const thumbRadius=t.r*unit,indexRadius=i.r*unit,radius=(thumbRadius+indexRadius)/2;
 const reading=(thumb,index)=>{
   const a=thumb.clone().multiplyScalar(unit),b=index.clone().multiplyScalar(unit);
   const gap=a.distanceTo(b);
   // With unequal native probes the midpoint of the opposing surfaces
   // is displaced from the midpoint of their centres.
   const at=a.clone().lerp(b,gap ? .5+(thumbRadius-indexRadius)/(2*gap) : .5);
   return {a,b,at,gap,thumbRadius,indexRadius};
 };
 const current=reading(hand.thumb,hand.index),samples=[current];
 if(!reset&&t.prev&&i.prev)samples.push(reading(t.prev,i.prev));
 const test=new Triangle(),at=V();
 let compression=0;
 for(const {i,weight} of hit.patch){
   const binding=group.lookup[i/3];
   if(!binding||!(weight>0))continue;
   const {m,i:k}=binding;
   let incident=incidentFaces.get(m.faces);
   if(!incident){
     incident=m.p.map(()=>[]);
     for(const f of m.faces)for(const id of f)incident[id].push(f);
     incidentFaces.set(m.faces,incident);
   }
   const half=m.material.thickness/2,closure=radius+half-current.gap/2;
   if(!(closure>0))continue;
   for(const [a,b,c] of incident[k]){
     test.set(m.p[a],m.p[b],m.p[c]);
     for(const sample of samples){
       test.closestPointToPoint(sample.at,at);
       compression=Math.max(compression,Math.min(closure,pinchDepth(sample,at,half)));
     }
   }
 }
 return compression;
}
export function handContact(contact,groups,shapes,handles,reset=false){
 const actuator=typeof reset==="function"?reset:null;if(actuator)reset=false;
 function pull(hit,goal,hand,initialGoal){
   const group=groups.find(g=>g.id===hit.id);
   if(!group||!goal)return;
   const depth=hand&&garmentPinch(group,hit,hand,reset);
   if(hand&&!depth)return false;
   const start=handles.length;
   for(const {i,weight,offset} of hit.patch){
     const binding=group.lookup[i/3];
     if(!binding||!(weight>0))continue;
     const {m,i:k}=binding;
     const handle={...point(m,k),goal:goal.clone().add(offset).multiplyScalar(unit),stiffnessNPerM:3000*weight};
     if(hand){
       handle.capacityN=2*constraints(m).r.staticFriction*180*depth*weight;
       if(!handle.capacityN)continue;
     }
     actuator?.(hit,handle,initialGoal?.clone().add(offset).multiplyScalar(unit));
     handles.push(handle);
   }
   return start<handles.length;
 }
 const pointer=contact.pointer;
 if(pointer?.hit)pull(pointer.hit,pointer.cursor,null,actuator?pointer.cursor?.clone().sub(pointer.viewerDisplacement??V()):undefined);
 for(const side of ['L','R']){
   const hand=contact.hands?.[side];
   if(!hand)continue;
   const hit=contact.holds[side];
   if(hit&&pull(hit,hand.probes[hit.probe]?.p??hand.pinch,hand,hand.probes[hit.probe]?.prev??hand.probes[hit.probe]?.p??hand.pinch)===false)contact.holds[side]=null;
   for(const probe of hand.probes){
     const q=probe.p.clone().multiplyScalar(unit),old=reset?q:(probe.prev??probe.p).clone().multiplyScalar(unit);
     shapes.push(capsule('hand'+side,q,q,probe.r*unit,old,old));
   }
 }
}

// Existing owner comparison is an explicit, unilateral support envelope.
// Bind its opening samples once in joint space. No inverse mass is zeroed.
// A disabled comparison, or an article being removed, has no such handles.
export function comparisonHandles(piece,joints,handles){
 const {m,slot,center,base}=piece;
 const joint=joints[slot==='top'?'Chest':'Pelvis'];
 if(!joint)return;
 if(!piece.support){
   const inverse=new Matrix4().copy(joint.matrixWorld).invert();
   const support=piece.support=[];
   for(let i=0;i<base.length;i++){
     const neighbor=constraints(m).neighbors[i];
     if(!neighbor.size)continue;
     let distance=0;
     for(const j of neighbor)distance+=base[j].distanceTo(base[i]);
     if(center.y-base[i].y>distance/neighbor.size)continue;
     support.push({i,offset:m.p[i].clone().applyMatrix4(inverse)});
   }
 }
 for(const {i,offset} of piece.support){
   handles.push({...point(m,i),goal:offset.clone().applyMatrix4(joint.matrixWorld),slack:.035});
 }
}

// Older private bundles close over their pattern factories. Their setup
// methods publish the pattern immediately before any numerical integration.
// Read that result on an isolated receiver and stop at publication. Neither
// the live solver nor its particle buffer is advanced, even on first wear.
function patternResult(source,key,build){
 const receiver=Object.create(source),complete={};
 let pattern;
 Object.defineProperty(receiver,key,{set(value){pattern=value;throw complete;}});
 try{build(receiver);}catch(e){if(e!==complete)throw e;}
 if(pattern===undefined)throw new Error('Unsupported pattern factory for '+key);
 return pattern;
}
function enrollPatterns(body,w,c,originals,patterns){
 c.live.clear();
 const register=(id,g,p)=>{
   const source=g.rest??g.S??g.P;
   if(!originals.has(g))originals.set(g,source.slice());
   patterns.set(p,g);
   p.set(originals.get(g));
   if(g.nl)for(let i=g.nl*3;i<p.length;i+=3)p[i]*=-1;
   c.live.set(id,{p,seen:c.clock});
 };
 for(const it of body.list)if(it.cloth&&it.o.visible&&it.source){
   const src=it.fitOriginalSource??it.source;
   it.freeWorld??=new Float32Array(src.length);
   for(let i=0;i<src.length;i++)it.freeWorld[i]=src[i]/unit;
   const position=it.o.geometry.attributes.position;
   position.array.set(src);position.needsUpdate=true;
 }
 const u=w.upper;
 if(u){
   u.active=patternResult(u,'active',r=>r.step(body,0,true));
   if(u.active)register('tops',u.active,u.P);
 }
 const pants=w.pants;
 if(pants){
   const state=Object.create(w);
   pants.current=patternResult(pants,'current',r=>r.step(body,state,0,true));
   w.label=state.label;
   w.cargoBinding=pants.current?.closure??null;
   if(pants.current){
     register('pants',pants.current,pants.current.p);
     if(pants.current.panels.some(p=>p.socks?.length)){
       const h=pants.current.hosiery??=hosiery(pants.current);
       register('socks',h,h.p);
     }
   }
 }
 for(const g of w.outer?.garments??[]){
   g.awake=g.pieces.some(piece=>piece.it.o.visible);
   if(g.awake){if(!g.P)g.build();register('outer',g,g.P);}
 }
 for(const part of w.stretch?.groups??[]){
   part.awake=part.meshes.some(m=>m.it.k===part.key&&m.it.o.visible);
   if(!part.awake)continue;
   if(!part.g)part.g=patternResult(part,'g',r=>{
     const builder=Object.create(w.stretch);
     builder.groups=[r];
     builder.step(body,0,true);
   });
   register('fitted'+part.key,part.g,part.g.p);
 }
}

const sharedWorldFields=['relaxedStrain','contacts','contactNodes','contactEstimate'];
function worldState(a){
 const m=a.world.mesh;
 const shared=sharedWorldFields.filter(k=>m[k]!==undefined&&m[k]===a.m[k]);
 const {tris}=constraints(m);
 const q=new Float64Array(3*tris.length);
 for(let i=0;i<tris.length;i++)q.set(tris[i].q,3*i);
 return {shared,q};
}
function installWorldState(a,{shared,q}={}){
 const m=a.world.mesh,{tris}=constraints(m);
 if(!(q instanceof Float64Array)||q.length!==3*tris.length||!Array.isArray(shared)||
    !shared.every(k=>sharedWorldFields.includes(k)))throw RangeError('Adaptive world history changed');
 for(const k of shared)m[k]=a.m[k];
 for(const [i,t] of tris.entries())for(let j=0;j<3;j++)t.q[j]=q[3*i+j];
}
// The body writer keeps exclusive ownership across each suspension. A
// scheduling yield may service the independent view, never read this rig.
// Unlike a Room yield there is no accepted material to publish mid-pose.
// Return errors to the generator too: a declined/refined trial may suspend
// again for its own rollback receipt without restarting the pose.
export async function runWardrobeAsync(makeSteps,{maxMs=60000,now=()=>performance.now()}={}){
 if(!Number.isFinite(maxMs)||maxMs<=0)throw RangeError('Invalid wardrobe convergence budget');
 const end=now()+maxMs;
 const expired=()=>{const e=new DOMException('Wardrobe convergence effort exhausted; accepted parent retained','AbortError');e.convergenceExhausted=true;return e;};
 const due=()=>{if(now()>=end)throw expired();return now()>=deadline;};
 due.remainingMs=()=>Math.max(0,end-now());
 let deadline=now()+8;
 const steps=makeSteps(due);
 let method='next',value;
 for(;;){
   const next=steps[method](value);
   if(next.done)return next.value;
   try{
     if(next.value===undefined){
       await (globalThis.scheduler?.yield?.()??new Promise(resolve=>setTimeout(resolve,0)));
       value=undefined;
       deadline=now()+8;
       if(now()>=end)throw expired();
     }else if(next.value.kind==='local-physical-trial'){
       value=await next.value.promise;
       if(value==null&&now()>=end)throw expired();
     }else throw Error('Unexpected wardrobe suspension');
     method='next';
   }catch(error){method='throw';value=error;}
 }
}

export function wardrobeSolver(sim,barrier){
 const w=sim.weave,c=sim.contact15;
 if(!w?.step||!c?.live||!barrier)return;
 let groups=[],articles=[],signature,inventory,version=0,stamp,reset;
 const skin=skinObstacle(barrier),originals=new WeakMap(),patterns=new WeakMap(),retained=new WeakMap();
 const fasteningGroup=()=>api.pattern?null:groups.find(g=>g.g.closure?.pairs);
 w.step=body=>{
   const key=body.list.filter(it=>it.cloth&&it.o.visible).map(it=>it.id).join('|');
   if(signature!==key){
     enrollPatterns(body,w,c,originals,patterns);signature=key;inventory=null;
   }else{
     for(const {id,p} of groups)c.live.set(id,{p,seen:c.clock});
   }
 };
 function output(){
   for(const group of groups)group.output();
   for(const a of articles)if(a.draw){
     for(let i=0;i<a.m.p.length;i++)for(let j=0;j<3;j++)
       a.group.p[3*i+j]=a.m.p[i].getComponent(j)/unit;
     a.draw();
   }
 }
 const api={
   pattern:null,
   resetInventory(){signature=inventory=null;c.live.clear();version++;},
   get articles(){return api.pattern?.articles??articles;},
   // Only the private studio calls this after independent endpoint checks.
   // Keep each mounted pattern's original material and render bindings.
   drawCapture(){
     if(api.pattern)for(const a of api.articles)a.view.draw();
     else output();
   },
   captureClosure(){
     const group=fasteningGroup();
     if(!group)return null;
     if(!group.acceptedClosure)throw RangeError('Missing accepted fastening');
     return group.acceptedClosure;
   },
   restoreCaptureClosure(row){
     const group=fasteningGroup();
     if(!group&&!row)return;
     if(!group||group.id!==row?.id)throw RangeError('Wardrobe fastening changed');
     const {id,button,zip}=row,{links,closed}=fasteningLinks(group,row);
     installLinks(links,row.links);
     group.fasteners=closed;
     group.g.closure.closed=closed.length;
     group.g.closure.load=closed.reduce((sum,h)=>sum+h.strain/unit,0);
     group.acceptedClosure={id,button,zip,links};
     w.button=button;w.zip=zip;
   },
   checkpoint(mesh){
     const entries=api.articles.map(a=>{
       const {identity,slot,placed,factors,support,world}=a;
       const links=a.m.links??a.links??a.group?.links??[];
       const adaptive=api.pattern?.checkpointAdaptive?.(a,mesh);
       if(adaptive&&world)adaptive.world=worldState(a);
       return {identity,slot,placed,factors,support,mesh:mesh(a.m),links,...(adaptive&&{adaptive}),
         world:world&&{frame:world.frame,rejected:world.rejected,lastMatrix:world.lastMatrix,mesh:mesh(world.mesh)}};
     });
     return {signature,inventory,version,stamp,reset,report:api.report,entries,pattern:api.pattern?.checkpoint()};
   },
   restoreCheckpoint(row,installMesh){
     if(!!row.pattern!==!!api.pattern||row.entries.length!==api.articles.length||
        row.signature!==signature||row.inventory!==inventory)throw RangeError('Wardrobe inventory changed');
     ({version,stamp,reset}=row);
     api.report=row.report;
     for(const [i,a] of api.articles.entries()){
       const entry=row.entries[i];
       if(entry.slot!==a.slot||entry.identity!==a.identity||entry.adaptive&&!api.pattern?.restoreAdaptive)
         throw RangeError('Wardrobe construction changed');
       api.pattern?.restoreAdaptive?.(a,entry.adaptive,installMesh,installLinks);
       installLinks(a.m.links??a.links??a.group?.links??[],entry.links);
       installMesh(a.m,entry.mesh);
       if(a.dense)a.inv=constraints(a.m).inv;
       a.factors=entry.factors;a.support=entry.support;a.placed=entry.placed;
       if(entry.world===null)a.world=null;else delete a.world;
       // Preserve a separate room-space sweep. Previous velocity is not
       // the start of a collision interval across a changing actor pose.
       const world=entry.world;
       if(world){
         worldSurfaces([a],world.lastMatrix,world.frame,()=>false);
         installMesh(a.world.mesh,world.mesh);a.world.rejected=world.rejected;
         if(entry.adaptive)installWorldState(a,entry.adaptive.world);
       }
     }
     if(api.pattern)api.pattern.restoreCheckpoint(row.pattern);
     else output();
   },
   surfaces(matrix){
     return worldSurfaces(articles,matrix,version,(generation,apply)=>{
       if(generation!==version||api.report?.rejected)return false;
       apply();output();
       barrier.restore();barrier(null,true,0);
       return true;
     },reset);
   },
   step(config,dt,state){return runPhysicalSync(api.steps(config,dt,state));},
   stepAsync(config,dt,state,localPhysicalCandidate){return runWardrobeAsync(due=>api.steps(config,dt,state,localPhysicalCandidate,due));},
   *steps(config,dt,state,localPhysicalCandidate,shouldYield){
     const current=poseStamp(state??{},state?.clock,true);
     reset=!!sweepBreak(stamp,current)||!!api.report?.rejected;
     stamp=current;
     const id=JSON.stringify([signature,config.identity]);
     if(inventory!==id){
       const active=[];
       for(const [key,{p}] of c.live){
         if(key.startsWith('wardrobe/'))continue;
         // Multiple articles can use the same native render buffer. Retain
         // the independent shell, sizing and strain history of each one.
         const pattern=patterns.get(p);
         if(!pattern)continue;
         const saved=retained.get(pattern)??[];
         const prior=saved.find(g=>g.id===key&&g.p===p&&g.articles.every(a=>
           a.identity===config.identity[a.slot]&&a.m.material===config.material[a.slot])&&
           g.visibility.every(([o,visible])=>o.visible===visible));
         if(prior){active.push(prior);continue;}
         if(shouldYield?.())yield;
         const group=buildGroup(key,p,w,{...config,originals});
         if(group){
           for(const a of group.articles)a.identity=config.identity[a.slot];
           group.visibility=(Array.isArray(pattern.parts)?pattern.parts:[]).filter(a=>a.mesh?.it?.o).map(a=>[a.mesh.it.o,a.mesh.it.o.visible]);
           saved.push(group);retained.set(pattern,saved);
           active.push(group);
         }
       }
       groups=active;inventory=id;
     }
     articles=groups.flatMap(g=>g.articles);
     version++;
     api.report=null;
     // stepCloth rolls back its own trial. Also checkpoint changes made
     // outside that transaction by the sizing and posed-skin adapters.
     function checkpoint(a){
       const {m}=a;
       const pose=a.savedPose??=new Float64Array(6*m.p.length);
       for(let i=0;i<m.p.length;i++){
         m.p[i].toArray(pose,6*i);
         m.prev[i].toArray(pose,6*i+3);
       }
       a.savedFit={referenceP:m.referenceP,factors:a.factors,support:a.support,
         axes:m.fitAxes,anchored:m.anchored,skinCorrection:m.skinCorrection};
     }
     function rollback(a,rejection){
       const {m,savedPose,savedFit}=a;
       for(let i=0;i<m.p.length;i++){
         m.p[i].fromArray(savedPose,6*i);
         m.prev[i].fromArray(savedPose,6*i+3);
       }
       if(m.referenceP!==savedFit.referenceP){
         m.referenceP=savedFit.referenceP;
         invalidate(m);
         constraints(m).inv=a.inv.slice();
       }
       a.factors=savedFit.factors;a.support=savedFit.support;
       m.fitAxes=savedFit.axes;m.anchored=savedFit.anchored;
       m.skinCorrection=savedFit.skinCorrection;m.rejection=rejection;
     }
     const shapes=[skin],handles=[],seams=groups.flatMap(g=>g.links);
     const fastening=fasteningGroup();
     let closure;
     if(fastening){
       const {links,closed}=fasteningLinks(fastening,w);
       closure={id:fastening.id,button:w.button,zip:w.zip,links};
       seams.push(...links);
       fastening.fasteners=closed;
     }
     for(const article of articles){
       if(shouldYield?.())yield;
       const {m,slot}=article;
       if(!article.placed){
         barrier.place?.(m);
         article.placed=true;
       }
       checkpoint(article);
       const resized=fitPiece(article,config.axes[slot],skin.project);
       if(resized){
         article.support=null;
         if(article.opening&&config.axes[slot][1]>1)config.placeOpenPanel?.(article,article.opening);
       }
       m.fitAxes=config.axes[slot];m.anchored=config.anchored;
       if(config.anchored)comparisonHandles(article,sim.joints,handles);
     }
     if(api.extensions){
       const pieces=api.extensions(config,articles,state);
       for(const piece of pieces){
         checkpoint(piece);
         fitPiece(piece,piece.axes,skin.project);
         piece.m.fitAxes=piece.axes;piece.m.anchored=false;
         piece.group??={id:piece.m.id,p:new Float32Array(piece.m.p.length*3),
           lookup:piece.m.p.map((_,i)=>({m:piece.m,i}))};
         c.live.set(piece.group.id,{p:piece.group.p,seen:c.clock});
         seams.push(...piece.links);
         articles.push(piece);
       }
     }
     handContact(c,[...new Set(articles.map(a=>a.group))],shapes,handles,reset);
     const meshes=articles.map(a=>a.m);
     if(meshes.length){
       const profile={};
       for(const m of meshes)m.skinCorrection=projectSkin(m,skin);
       api.profile=profile;
       profile.placement=yield* settlePlacementSteps(meshes,skin,dt,[],shouldYield);
       if(shouldYield?.())yield;
       try{
         api.report=yield* stepClothSteps(meshes,shapes,seams,handles,{dt,profile,shouldYield,trace:api.trace,preferIterations:true,localPhysicalCandidate:api.trace?undefined:localPhysicalCandidate});
       }catch(error){
         if(!(error instanceof RangeError)||!error.detail||
            !['Nonfinite cloth state','Unresolved cloth energy'].includes(error.message))throw error;
         const rejection={reason:error.message,...error.detail};
         api.report={checked:true,rejected:true,...rejection};
         for(const a of articles)rollback(a,rejection);
         if(c.holds)for(const side of ['L','R'])c.holds[side]=null;
         c.hitCount=0;c.reports={};
         output();
         return;
       }
       for(const m of meshes)delete m.rejection;
       if(fastening){
         fastening.acceptedClosure=closure;
         fastening.g.closure.closed=fastening.fasteners.length;
         fastening.g.closure.load=fastening.fasteners.reduce((s,h)=>s+h.strain/unit,0);
       }
       for(const a of articles){
         for(const side of ['L','R']){
           const n=a.m.contactNodes['hand'+side]?.size||0;
           if(n){
             const key=a.group?.id??a.m.id;
             c.hitCount+=n;c.reports[key]=(c.reports[key]||0)+n;
           }
         }
         c.total+=a.m.p.length;
       }
       output();
     }
   }
 };
 return api;
}
