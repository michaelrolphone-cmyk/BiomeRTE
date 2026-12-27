// One-time topological embedding of actual paired sewn material charts.
// Intrinsic material rest lengths are unchanged. No body anchor survives
// construction; ordinary material/contact integration owns later motion.
import {Box3,Vector3} from 'three';
import {kinematicTriangleQuery} from './textile_contact.js';
import {posedSkinWinding} from './textile_kinematic_surface.js';
const V=(...x)=>new Vector3(...x);
const mean=points=>points.reduce((q,p)=>q.add(p),V()).divideScalar(points.length);
const cross2=(a,b,c)=>(b.x-a.x)*(c.z-a.z)-(b.z-a.z)*(c.x-a.x);
function hull(points){
 const p=points.map(q=>V(q.x,0,q.z)).sort((a,b)=>a.x-b.x||a.z-b.z),q=[];
 for(const v of p)if(!q.length||!v.equals(q.at(-1)))q.push(v);
 if(q.length<3)return q;
 const half=p=>{const a=[];for(const v of p){while(a.length>1&&cross2(a.at(-2),a.at(-1),v)<=0)a.pop();a.push(v);}a.pop();return a;};
 return half(q).concat(half(q.slice().reverse()));
}
function radius(poly,c,d){
 let best=0;
 for(let i=0;i<poly.length;i++){
   const a=poly[i].clone().sub(c),b=poly[(i+1)%poly.length].clone().sub(poly[i]),det=d.x*b.z-d.z*b.x;
   if(Math.abs(det)<=Number.EPSILON*b.length())continue;
   const t=(a.x*b.z-a.z*b.x)/det,u=(a.x*d.z-a.z*d.x)/det;
   if(t>=0&&u>=0&&u<=1)best=Math.max(best,t);
 }
 return best;
}
function row(ch,p,r){return p.slice(r*ch.stride,r*ch.stride+ch.columns);}
function bands(points,ch,p,r){
 const here=mean(row(ch,p,r)),lo=mean(row(ch,p,Math.max(0,r-1))),hi=mean(row(ch,p,Math.min(ch.rows-1,r+1)));
 const ys=row(ch,p,r).map(q=>q.y),low=Math.min(...ys,here.y-Math.abs(here.y-lo.y)/2,here.y-Math.abs(here.y-hi.y)/2),high=Math.max(...ys,here.y+Math.abs(here.y-lo.y)/2,here.y+Math.abs(here.y-hi.y)/2);
 return points.filter(q=>q.y>=low&&q.y<=high);
}
function arclength(points,closed){
 const t=[0];for(let i=1;i<points.length;i++)t.push(t.at(-1)+points[i].distanceTo(points[i-1]));
 const len=t.at(-1)+(closed?points[0].distanceTo(points.at(-1)):0);
 return t.map(x=>len?x/len:0);
}
function lowerExit(body,p,clearance){
 if(!body||Math.abs(posedSkinWinding(body,p))<=.5)return p;
 const bounds=new Box3().setFromPoints(body.p),end=V(p.x,bounds.min.y-clearance,p.z),range=new Box3().setFromPoints([p,end]).expandByScalar(clearance),query=kinematicTriangleQuery(body),dir=V(0,-1,0);let nearest=Infinity;
 query(range,f=>{
   const [a,b,c]=f.map(i=>body.p[i]),e=b.clone().sub(a),g=c.clone().sub(a),cross=V().crossVectors(dir,g),det=e.dot(cross);
   if(Math.abs(det)<=Number.EPSILON*Math.sqrt(e.lengthSq()*cross.lengthSq()))return;
   const v=p.clone().sub(a),u=v.dot(cross)/det;if(u<0||u>1)return;
   const z=V().crossVectors(v,e),w=dir.dot(z)/det;if(w<0||u+w>1)return;
   const d=g.dot(z)/det;if(d>=0&&d<nearest)nearest=d;
 });
 return Number.isFinite(nearest)?p.clone().addScaledVector(dir,nearest+clearance):p;
}
export function embedPairedSewnCharts(pair,dense,support,wholeBody,body,clearance,layerDepth=()=>0){
 const charts=pair.charts,rows=charts[0].rows,split=pair.sewn.split,output=dense.map(p=>p.map(q=>q.clone()));
 const centres=dense.map((p,i)=>Array.from({length:rows},(_,r)=>mean(row(charts[i],p,r))));
 // A single material frame across the entire branching join. Recomputing
 // phase and the medial axis from overlapping source rows can flip them
 // and twist one material strip through the neighboring strip.
 const axis=V();for(let r=0;r<split;r++)axis.add(centres[1][r].clone().sub(centres[0][r]));axis.y=0;if(!axis.lengthSq())axis.x=1;axis.normalize();const perpendicular=V(-axis.z,0,axis.x);
 const frontColumns=charts.map((ch,side)=>{
   const seq=pair.sewn.panels[side].exterior[split],p=dense[side][split*ch.stride+seq[0]],q=dense[side][split*ch.stride+seq.at(-1)];
   return p.clone().sub(q).dot(perpendicular)>=0?[seq[0],seq.at(-1)]:[seq.at(-1),seq[0]];
 });
 let conflicts=0,branchRows=0,seamMin=Infinity;
 const cyclic=(a,b,n)=>Math.min(Math.abs(a-b),n-Math.abs(a-b));
 for(let r=split;r<rows;r++){
   const center=centres[0][r].clone().add(centres[1][r]).multiplyScalar(.5),source=charts.flatMap((ch,i)=>row(ch,dense[i],r)),actual=charts.flatMap((ch,i)=>bands(wholeBody,ch,dense[i],r));
   const poly=hull([...source,...actual]),hullCenter=poly.length?mean(poly):center.clone().setY(0);
   const point=angle=>{const d=axis.clone().multiplyScalar(Math.cos(angle)).addScaledVector(perpendicular,Math.sin(angle));return hullCenter.clone().addScaledVector(d,radius(poly,hullCenter,d)+clearance).setY(center.y);};
   const front=point(Math.PI/2),back=point(-Math.PI/2);
   for(let side=0;side<2;side++){
     const ch=charts[side],seq=pair.sewn.panels[side].exterior[r],ref=seq.map(i=>ch.p[r*ch.stride+i]),ts=arclength(ref,false),[f,b]=frontColumns[side];
     const forward=cyclic(seq[0],f,ch.columns)<=cyclic(seq[0],b,ch.columns);
     for(let k=0;k<seq.length;k++){
       const t=forward?ts[k]:1-ts[k],angle=Math.PI/2+(side?-1:1)*Math.PI*t;
       output[side][r*ch.stride+seq[k]].copy(t===0?front:t===1?back:point(angle));
     }
   }
   if(r===split){
     const a=pair.sewn.panels[0].crotch,first=a.ids[0]%charts[0].stride,[f,b]=frontColumns[0],forward=cyclic(first,f,charts[0].columns)<=cyclic(first,b,charts[0].columns);
     const x=forward?front:back,y=forward?back:front,cache=new Map();
     for(const panel of pair.sewn.panels)for(const t of panel.crotch.t)if(!cache.has(t)){const q=lowerExit(body,x.clone().lerp(y,t),clearance);cache.set(t,q);seamMin=Math.min(seamMin,q.y);}
     for(let side=0;side<2;side++){const edge=pair.sewn.panels[side].crotch;for(let i=0;i<edge.ids.length;i++)output[side][edge.ids[i]].copy(cache.get(edge.t[i]));}
     branchRows++;
   }
 }
 // The lower rings continue the exact cyclic material ordering of
 // the assembled branching ring, rather than finding a new phase
 // from each intersecting visual source row.
 const angles=charts.map((ch,side)=>{
   const ring=row(ch,output[side],split),center=mean(ring),t=arclength(ring,true),phase=Math.atan2(ring[0].z-center.z,ring[0].x-center.x);
   let area=0;for(let i=0;i<ring.length;i++){const a=ring[i].clone().sub(center),b=ring[(i+1)%ring.length].clone().sub(center);area+=a.x*b.z-a.z*b.x;}
   return t.map(v=>phase+(area<0?-1:1)*2*Math.PI*v);
 });
 const heights=charts.map((ch,side)=>{
   const old=centres[side].map(c=>c.y),hem=old[0],top=Math.min(old[split],seamMin);
   // Preserve material order. If the measured crotch surface lowers
   // the branch, the preceding physical rings must remain below it.
   return old.slice(0,split).map((y,r)=>old[split]===hem?y:hem+(top-hem)*(y-hem)/(old[split]-hem));
 });
 for(let r=0;r<split;r++){
   const supports=charts.map((ch,i)=>{
     const y=heights[i][r],a=heights[i][Math.max(0,r-1)],b=r+1<split?heights[i][r+1]:Math.min(centres[i][split].y,seamMin),low=y-Math.abs(y-a)/2,high=y+Math.abs(b-y)/2;
     return hull(support[i].filter(q=>q.y>=low&&q.y<=high));
   });
   const c=supports.map((h,i)=>h.length>2?mean(h):centres[i][r].clone().setY(0)),middle=c[0].clone().add(c[1]).multiplyScalar(.5);
   for(let side=0;side<2;side++){
     const ch=charts[side],source=row(ch,dense[side],r),center=centres[side][r],toward=axis.clone().multiplyScalar(side?-1:1);
     for(let i=0;i<source.length;i++){
       const angle=angles[side][i],d=V(Math.cos(angle),0,Math.sin(angle)),delta=source[i].clone().sub(center);delta.y=0;
       const needed=radius(supports[side],c[side],d)+clearance+layerDepth(side,heights[side][r]),desired=Math.max(needed,delta.length());let length=desired;
       if(d.dot(toward)>0){const limit=(middle.clone().sub(c[side]).dot(toward)-clearance)/d.dot(toward);if(limit>=needed)length=Math.min(length,limit);else conflicts++;}
       output[side][r*ch.stride+i].copy(c[side]).addScaledVector(d,length).setY(heights[side][r]);
     }
     if(ch.stride>ch.columns)output[side][r*ch.stride+ch.columns].copy(output[side][r*ch.stride]);
   }
 }
 return {positions:output,conflicts,branchRows};
}
