// One-time topological embedding of actual paired sewn material charts.
// Intrinsic material rest lengths are unchanged. No body anchor survives
// construction; ordinary material/contact integration owns later motion.
import {Box3,Vector3} from 'three';
import {kinematicTriangleQuery} from './textile_contact.js';
import {posedSkinWinding} from './textile_kinematic_surface.js';
import {staticMaterialContactRows} from './textile_static_contact.js';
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
function circumscribedRadius(poly,center,d,neighbor,clearance){
 const n=d.clone().add(neighbor);if(!n.lengthSq())return 0;n.normalize();
 const cosine=d.dot(n);if(!(cosine>0))return 0;
 let support=0;for(const q of poly)support=Math.max(support,q.clone().sub(center).dot(n));
 return (support+clearance)/cosine;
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
export function lowerExit(body,p,clearance){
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
// Construct a shared crotch curve below the exact posed skin section
// along its vertical material plane. Each material interval preserves
// clearance at its entire span, not just the sampled stitch endpoints.
function medialSeam(body,x,y,parameters,clearance){
 const ts=[...new Set(parameters)].sort((a,b)=>a-b),points=ts.map(t=>lowerExit(body,x.clone().lerp(y,t),clearance)),beforePlane=points.map(p=>p.clone());
 if(!body)return new Map(ts.map((t,i)=>[t,points[i]]));
 const d=y.clone().sub(x);d.y=0;const length=d.length();if(!length)return new Map(ts.map((t,i)=>[t,points[i]]));
 d.divideScalar(length);const n=V(-d.z,0,d.x),limits=Array(ts.length-1).fill(Infinity);
 for(const f of body.faces){
   const p=f.map(i=>body.p[i]),signed=p.map(q=>q.clone().sub(x).dot(n));
   if(signed.every(s=>s>0)||signed.every(s=>s<0))continue;
   const hits=[];
   for(let i=0;i<3;i++){
     const j=(i+1)%3,a=signed[i],b=signed[j];if(a===0)hits.push(p[i]);if(a*b<0)hits.push(p[i].clone().lerp(p[j],a/(a-b)));
   }
   if(hits.length<2)continue;
   for(let a=0;a<hits.length;a++)for(let b=a+1;b<hits.length;b++){
     let u=hits[a].clone().sub(x).dot(d)/length,v=hits[b].clone().sub(x).dot(d)/length,Y=hits[a].y,Z=hits[b].y;
     if(u>v){[u,v]=[v,u];[Y,Z]=[Z,Y];}
     if(v<0||u>1||v===u)continue;
     for(let k=0;k+1<ts.length;k++){
       const lo=Math.max(u,ts[k]),hi=Math.min(v,ts[k+1]);if(hi<lo)continue;
       const at=t=>Y+(Z-Y)*(t-u)/(v-u);limits[k]=Math.min(limits[k],at(lo),at(hi));
     }
   }
 }
 for(let k=0;k<limits.length;k++)if(Number.isFinite(limits[k])&&limits[k]<Math.max(points[k].y,points[k+1].y)+clearance){
   const limit=limits[k]-clearance;points[k].y=Math.min(points[k].y,limit);points[k+1].y=Math.min(points[k+1].y,limit);
 }
 const result=new Map(ts.map((t,i)=>[t,points[i]]));
 result.evidence={knots:ts.length,loweredByPlane:points.filter((p,i)=>p.y<beforePlane[i].y).length,maxPlaneDropM:Math.max(...points.map((p,i)=>beforePlane[i].y-p.y)),maxCombinedDropM:Math.max(...points.map((p,i)=>x.clone().lerp(y,ts[i]).y-p.y))};return result;
}
export function embedPairedSewnCharts(pair,dense,support,wholeBody,body,clearance,layerDepth=()=>0,layerOuter=()=>0,bodySides=new Map()){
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
 let conflicts=0,branchRows=0,seamMin=Infinity,seamAudit=null;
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
     const x=forward?front:back,y=forward?back:front,cache=medialSeam(body,x,y,pair.sewn.panels.flatMap(panel=>panel.crotch.t),clearance);
     for(const q of cache.values())seamMin=Math.min(seamMin,q.y);seamAudit=cache.evidence??null;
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
 const slices=new Map();
 const exactSlice=y=>{
   if(slices.has(y))return slices.get(y);
   const points=[[],[]],allSegments=[];
   if(body)for(const f of body.faces){
     const labels=f.map(i=>bodySides.get(i)).filter(i=>i!=null),side=labels.length&&labels.every(v=>v===labels[0])?labels[0]:null;
     const p=f.map(i=>body.p[i]);if(p.every(q=>q.y<y)||p.every(q=>q.y>y))continue;
     const hits=[];for(let k=0;k<3;k++){
       const a=p[k],b=p[(k+1)%3];if((a.y-y)*(b.y-y)>0||a.y===b.y)continue;
       const q=a.clone().lerp(b,(y-a.y)/(b.y-a.y));hits.push(q);if(side!=null)points[side].push(q);
     }if(hits.length>1)allSegments.push(hits);
   }
   const polys=points.map(hull),extent=polys.map(p=>({min:Math.min(...p.map(q=>q.dot(axis))),max:Math.max(...p.map(q=>q.dot(axis)))}));
   const gap=extent.every(e=>Number.isFinite(e.min)&&Number.isFinite(e.max))?extent[1].min-extent[0].max:null,sep=gap!=null?(extent[0].max+extent[1].min)*.5:0;
   let left=-Infinity,right=Infinity,crossingSegments=0;const full=[[],[]];
   for(const hits of allSegments){
     const values=hits.map(q=>q.dot(axis)-sep);if(Math.min(...values)<0&&Math.max(...values)>0)crossingSegments++;
     for(const q of hits){const d=q.dot(axis)-sep;if(d<=0){left=Math.max(left,d);full[0].push(q);}if(d>=0){right=Math.min(right,d);full[1].push(q);}}
   }
   const result={polys,extent,gap,actualGap:crossingSegments?0:right-left,crossingSegments,full:full.map(hull)};slices.set(y,result);return result;
 };
 const commonHeights=heights[0].map((y,r)=>(y+heights[1][r])*.5),gapAudit=commonHeights.map((y,r)=>({r,gap:exactSlice(y).gap,actualGap:exactSlice(y).actualGap,crossingSegments:exactSlice(y).crossingSegments}));
 const frames=commonHeights.map((y,r)=>{
   const slice=exactSlice(y),polys=slice.polys.map((p,i)=>p.length>2?p:hull(bands(support[i],charts[i],dense[i],r))),centers=polys.map((p,i)=>p.length>2?mean(p):centres[i][r].clone().setY(0));
   const separator=slice.gap!=null?(slice.extent[0].max+slice.extent[1].min)*.5:(centers[0].dot(axis)+centers[1].dot(axis))*.5;
   return {y,polys,centers,separator};
 });
 const frameAt=y=>{
   let i=0;while(i+1<frames.length&&frames[i+1].y<y)i++;
   const a=frames[i],b=frames[Math.min(i+1,frames.length-1)],t=b.y===a.y?0:Math.max(0,Math.min(1,(y-a.y)/(b.y-a.y)));
   return {separator:a.separator+(b.separator-a.separator)*t,centers:a.centers.map((p,k)=>p.clone().lerp(b.centers[k],t))};
 };
 // Collect exact triangle vertices and edge intersections in each
 // incident slab and express them in the shared moving separator frame.
 const actualFaces=body?body.faces.map(f=>f.map(i=>body.p[i])):[];
 function clipPolygon(poly,signed){
   const out=[];for(let i=0;i<poly.length;i++){const a=poly[i],b=poly[(i+1)%poly.length],u=signed(a),v=signed(b);if(u>=0)out.push(a);if((u>=0)!==(v>=0))out.push(a.clone().lerp(b,u/(u-v)));}return out;
 }
 function slabHull(r,side){
   const f=frames[r],points=[];
   const add=q=>{const at=frameAt(q.y),p=q.clone().addScaledVector(axis,f.separator-at.separator).addScaledVector(perpendicular,f.centers[side].clone().sub(at.centers[side]).dot(perpendicular));points.push(p);};
   for(const [lo,hi] of [[frames[Math.max(0,r-1)].y,f.y],[f.y,frames[Math.min(frames.length-1,r+1)].y]]){
     if(hi<lo)continue;
     for(const tri of actualFaces){
       if(tri.every(p=>p.y<lo)||tri.every(p=>p.y>hi))continue;
       let poly=clipPolygon(tri,q=>q.y-lo);if(!poly.length)continue;poly=clipPolygon(poly,q=>hi-q.y);if(!poly.length)continue;
       // The actual separator is linear within each row interval. All
       // posed skin triangles, regardless of authored label, contribute
       // their exact clipped geometry on the appropriate material side.
       poly=clipPolygon(poly,q=>(side?1:-1)*(q.dot(axis)-frameAt(q.y).separator));for(const q of poly)add(q);
     }
   }
   return points.length>2?hull(points):f.polys[side];
 }

 // Follow the actual branch columns in the measured limb-centered frame.
 // A star-shaped sewn ring supplies its own angular correspondence; otherwise
 // retain the monotonic arclength seed and expose the failed star-shape proof.
 const angleEvidence=[];
 for(let side=0;side<2;side++){
   const ch=charts[side],ring=row(ch,output[side],split),center=frames.at(-1).centers[side],
    a=ring.map(q=>Math.atan2(q.z-center.z,q.x-center.x)),sign=Math.sign(angles[side][1]-angles[side][0]),
    differences=a.map((v,i)=>Math.atan2(Math.sin(a[(i+1)%a.length]-v),Math.cos(a[(i+1)%a.length]-v))*sign);
   const monotonic=differences.every(d=>d>0),total=differences.reduce((x,y)=>x+y,0);
   const valid=monotonic&&Math.abs(total-2*Math.PI)<1e-8;
   angleEvidence.push({side,valid,reversed:differences.filter(d=>d<=0).length,min:Math.min(...differences),max:Math.max(...differences),total});
   if(valid)angles[side]=a;
 }
 const branchRadial=charts.map((ch,side)=>{
   const c=frames.at(-1).centers[side],refCenter=centres[side][split];
   return row(ch,output[side],split).map((p,i)=>{
     const q=p.clone().sub(c),r=dense[side][split*ch.stride+i].clone().sub(refCenter);
     return Math.hypot(q.x,q.z)-Math.hypot(r.x,r.z);
   });
 });
 // Each physical ring carries its own intrinsic circumferential edge
 // lengths. Transport the branch angle increments using these actual
 // material ratios so a locally narrow authored span is not stretched
 // to the width of a different row. Positive intervals retain winding.
 const rowAngles=charts.map((ch,side)=>{
   const a=angles[side],ref=row(ch,ch.p,split),sign=Math.sign(Math.atan2(Math.sin(a[1]-a[0]),Math.cos(a[1]-a[0]))),
      deltas=a.map((v,i)=>sign*Math.atan2(Math.sin(a[(i+1)%a.length]-v),Math.cos(a[(i+1)%a.length]-v)));
   if(deltas.some(d=>!(d>0)))return Array.from({length:split},()=>a);
   const edges=ref.map((v,i)=>v.distanceTo(ref[(i+1)%ref.length]));
   return Array.from({length:split},(_,r)=>{
     const points=row(ch,ch.p,r),lengths=points.map((v,i)=>v.distanceTo(points[(i+1)%points.length])),
       weights=deltas.map((d,i)=>edges[i]>0?d*lengths[i]/edges[i]:d),
       total=weights.reduce((x,y)=>x+y,0);
     if(!(total>0)||weights.some(w=>!(w>0)))return a;
     let t=a[0];return weights.map(w=>{const v=t;t+=sign*w*2*Math.PI/total;return v;});
   });
 });
 const radialAddress=[new Map(),new Map()];
 for(let r=0;r<split;r++){
   const {y,centers:c,separator}=frames[r],supports=[slabHull(r,0),slabHull(r,1)];

   for(let side=0;side<2;side++){
     const ch=charts[side],source=row(ch,dense[side],r),center=centres[side][r],toward=axis.clone().multiplyScalar(side?-1:1);
     for(let i=0;i<source.length;i++){
       const angle=rowAngles[side][r][i],d=V(Math.cos(angle),0,Math.sin(angle)),delta=source[i].clone().sub(center);delta.y=0;
       const prev=rowAngles[side][r][(i+source.length-1)%source.length],next=rowAngles[side][r][(i+1)%source.length],gap=clearance+layerDepth(side,y,r);
       const needed=Math.max(radius(supports[side],c[side],d)+gap,circumscribedRadius(supports[side],c[side],d,V(Math.cos(prev),0,Math.sin(prev)),gap),circumscribedRadius(supports[side],c[side],d,V(Math.cos(next),0,Math.sin(next)),gap)),fraction=(centres[side][r].y-centres[side][0].y)/(centres[side][split].y-centres[side][0].y),
         desired=Math.max(needed,delta.length()+branchRadial[side][i]*fraction);let length=desired,limit=Infinity;
       if(d.dot(toward)>0){
         limit=((side?-1:1)*(separator-c[side].dot(axis))-clearance-layerOuter(side,y,r))/d.dot(toward);
         if(limit<needed)conflicts++;
         if(!(limit>0))throw RangeError('No physical separate limb support at this material row');
         length=Math.min(length,limit);
       }
       output[side][r*ch.stride+i].copy(c[side]).addScaledVector(d,length).setY(y);radialAddress[side].set(r*ch.stride+i,{center:c[side].clone().setY(y),d,length,limit,needed});
     }
     if(ch.stride>ch.columns)output[side][r*ch.stride+ch.columns].copy(output[side][r*ch.stride]);
   }
 }
 // Refine the actual affected material rays, never the other side of
 // the body. This is an initial chart construction, not a constraint on
 // subsequent cloth motion. Original row/angle coordinates and the
 // shared separator remain unchanged.
 const refined=[];
 if(body){
   const bounds=new Box3().setFromPoints(body.p),span=bounds.getSize(V()).length(),query=kinematicTriangleQuery(body);
   const rayHits=(origin,d,limit)=>{
     const range=new Box3().setFromPoints([origin,origin.clone().addScaledVector(d,Math.min(span,limit))]),hits=[];
     query(range,f=>{
       const [a,b,c]=f.map(i=>body.p[i]),e=b.clone().sub(a),g=c.clone().sub(a),cross=V().crossVectors(d,g),det=e.dot(cross);if(Math.abs(det)<=Number.EPSILON*Math.sqrt(e.lengthSq()*cross.lengthSq()))return;
       const q=origin.clone().sub(a),u=q.dot(cross)/det;if(u<0||u>1)return;const z=V().crossVectors(q,e),v=d.dot(z)/det;if(v<0||u+v>1)return;
       const t=g.dot(z)/det;if(t>=0&&t<=Math.min(span,limit))hits.push(t);
     });return hits.sort((a,b)=>a-b);
   };
   const surfaces=pair.sewn.panels.map((p,i)=>({id:pair.pieces[i].m.id,p:output[i],faces:p.pattern.faces,used:p.pattern.uv.map((_,i)=>i),gradient:()=>new Map(),material:pair.pieces[i].m.material}));
   const raw=staticMaterialContactRows(surfaces,body,clearance,(_,n)=>n,{collectFaces:true}),affected=[new Set(),new Set()];
   for(const hit of raw.crossingFaces){const side=surfaces.findIndex(s=>s.id===hit.surface);for(const i of hit.face)if(radialAddress[side].has(i))affected[side].add(i);}
   for(let side=0;side<2;side++)for(const [i,r] of radialAddress[side])if(r.needed>r.limit||Math.floor(i/charts[side].stride)===split-1)affected[side].add(i);
   for(let side=0;side<2;side++)for(const i of affected[side]){
     const r=radialAddress[side].get(i),p=output[side][i],w=posedSkinWinding(body,p);
     if(Math.abs(w)<=.5)continue;
     const hits=rayHits(r.center,r.d,r.limit);
     let exit=null;
     for(const h of hits)if(h>=r.length&&h+clearance<=r.limit){
       const q=r.center.clone().addScaledVector(r.d,h+clearance);
       if(Math.abs(posedSkinWinding(body,q))<=.5){exit=h+clearance;break;}
     }
     if(exit!=null){const old=r.length;p.copy(r.center).addScaledVector(r.d,exit);r.length=exit;refined.push({side,i,success:true,moveM:exit-old,w});}
     else refined.push({side,i,success:false,w,hits:hits.length,limit:r.limit,length:r.length});
   }
 }
 const transitionMetrics=charts.map((ch,side)=>{
   const r=split-1,rows=[];
   for(let c=0;c<ch.columns;c++){
     const i=r*ch.stride+c,j=split*ch.stride+c,a=ch.p[i],b=ch.p[j],p=output[side][i],q=output[side][j],d=b.clone().sub(a),e=q.clone().sub(p);
     const x=p.clone().sub(frames[r].centers[side]),y=q.clone().sub(frames[r].centers[side]);x.y=y.y=0;
     rows.push({column:c,refM:d.length(),posedM:e.length(),ratio:e.length()/d.length(),refVerticalM:Math.abs(d.y),posedVerticalM:Math.abs(e.y),refHorizontalM:Math.hypot(d.x,d.z),posedHorizontalM:Math.hypot(e.x,e.z),azimuthMismatchRad:x.angleTo(y),sewn:pair.sewn.panels[side].crotch.ids.includes(j)});
   }
   rows.sort((a,b)=>b.ratio-a.ratio);
   const stat=a=>{a.sort((x,y)=>x-y);return {median:a[Math.floor(a.length/2)],max:a.at(-1)};};
   return {side,vertical:stat(rows.map(q=>q.posedVerticalM)),horizontal:stat(rows.map(q=>q.posedHorizontalM)),azimuth:stat(rows.map(q=>q.azimuthMismatchRad)),seamBelowReferenceBranchMeanM:centres[side][split].y-seamMin,top:rows.slice(0,12)};
 });
 return {positions:output,conflicts,branchRows,gapAudit,refined,seamAudit,transitionMetrics,angleEvidence,materialFrame:{axis,split,separatorAt:y=>frameAt(y).separator}};
}
