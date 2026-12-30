// Adaptive sewn material discretization. Original material charts and dense
// presentation remain authoritative addresses; only physical DOFs change.
import {Vector3} from 'three';
import {coarsenSewnChart,bindSewnChart,worldSurfaces} from './wardrobe_textiles.js';
import {PRESETS} from './textile_presets.js';
import {assemblePattern} from './sewn-pattern.js';
import {mass,area} from './textile_mesh.js';
import {constraints} from './textile_physics.js';
import {protectedNodes,expandPatch} from './physical_lod.js';
import {endShell} from './textile_shell.js';
export function reduceDraft(draft,material,ratio,extraProtected=new Map(),resolution){
 if(!(ratio>0&&ratio<=1))throw RangeError('Invalid experiment ratio');
 // A chord joining two vertices of the same welded seam is shared
 // after assembly. Two locally valid, identical interior diagonals
 // would become a single edge incident on four faces.
 const welded=new Map();
 for(const seam of draft.seams)if((seam.boundaryJoin??true)&&(seam.slack??0)===0){
   for(const [id,indices] of [seam.a,seam.b]){
     if(!welded.has(id))welded.set(id,[]);
     welded.get(id).push(new Set(indices));
   }
 }
 const protectedByPanel=new Map(),paired=!!resolution?.interactive;
 const add=(id,i)=>{const set=protectedByPanel.get(id)??new Set();const changed=!set.has(i);set.add(i);protectedByPanel.set(id,set);return changed;};
 const permanent=s=>(s.boundaryJoin??true)&&(s.slack??0)===0;
 for(const [id,set] of extraProtected)for(const i of set)add(id,i);
 for(const s of draft.seams)for(const [id,indices] of [s.a,s.b]){
   if(!paired||!permanent(s))indices.forEach(i=>add(id,i));
   else {add(id,indices[0]);add(id,indices.at(-1));}
 }
 const start=performance.now(),panelCache=new Map();let charts,panels;
 // Independent charts may have different incident topology. Keep the
 // union of surviving paired stitch addresses, and repeat only if that
 // union adds actual required addresses. A finite authored seam can
 // converge to its original exact stitch set; no unilateral weld.
 for(;;){
   charts=new Map();
   panels=draft.panels.map(p=>{
     const required=protectedByPanel.get(p.id),old=panelCache.get(p.id);
     if(old&&old.requiredSize===(required?.size??0)){charts.set(p.id,old.chart);return old.panel;}
     const panel={pattern:{faces:p.faces,uv:p.uv},used:new Set(p.faces.flat()),welded:welded.get(p.id)};
     const ref=p.uv.map(([x,y])=>new Vector3(x,y,0)),assembled=p.p.map(q=>new Vector3(...q));
     const layer=PRESETS[p.material]??material,protectedSource=[...(protectedByPanel.get(p.id)??[])];
     const target=resolution?protectedSource.length+Math.ceil(resolution.areas.get(p.id)/(resolution.spacingM**2)):Math.ceil(panel.used.size*ratio);
     const coarse=coarsenSewnChart(panel,ref,target,layer.thickness,{assembled:paired?null:assembled,protectedSource,spacingM:resolution?.spacingM,...(paired?{boundarySpacingM:resolution.spacingM}:{})});
     for(const i of protectedSource)if(coarse.sites[coarse.sourceMap[i]]!==i)throw RangeError('Physical seam address removed');
     const chart={p,coarse},next={...p,p:coarse.sites.map(i=>p.p[i]),uv:coarse.uv,faces:coarse.faces};
     charts.set(p.id,chart);panelCache.set(p.id,{chart,panel:next,requiredSize:required?.size??0});return next;
   });
   let changed=false;
   for(const s of draft.seams)if(paired&&permanent(s)){
     const [aid,A]=s.a,[bid,B]=s.b,ac=charts.get(aid).coarse,bc=charts.get(bid).coarse;
     for(let i=0;i<A.length;i++){
       const a=ac.sites[ac.sourceMap[A[i]]]===A[i],b=bc.sites[bc.sourceMap[B[i]]]===B[i];
       if(a!==b){changed=add(aid,A[i])||changed;changed=add(bid,B[i])||changed;}
     }
   }
   if(changed)continue;
   for(const chart of charts.values()){
     const {p,coarse}=chart;
     if(chart.binding)continue;
     const panel={pattern:{faces:p.faces,uv:p.uv},used:new Set(p.faces.flat())};
     try{chart.binding=bindSewnChart(panel,p.p.map(q=>new Vector3(...q)),coarse);}
     catch(error){
       // A numerical chart contraction can expose an authored boundary
       // point which the resulting triangles cannot represent. Retain
       // that actual material address (and its paired partner on the next
       // seam closure pass) rather than inventing an extrapolated position.
       if(!paired||!Array.isArray(error.materialAddresses))throw error;
       let recovered=false;for(const i of error.materialAddresses)recovered=add(p.id,i)||recovered;
       if(!recovered)throw error;
       changed=true;
     }
   }
   if(!changed)break;
 }
 return {draft:sewnDraft(draft,panels,charts),charts,prepareMs:performance.now()-start};
}
function sewnDraft(draft,panels,charts){
 const seams=draft.seams.map(s=>{
   const [aid,A]=s.a,[bid,B]=s.b,ac=charts.get(aid).coarse,bc=charts.get(bid).coarse;
   const a=[],b=[];
   for(let i=0;i<A.length;i++){
     const x=ac.sourceMap[A[i]],y=bc.sourceMap[B[i]],left=ac.sites[x]===A[i],right=bc.sites[y]===B[i];
     if(left!==right||(!left&&(!(s.boundaryJoin??true)||(s.slack??0)!==0)))throw RangeError('Lost paired material seam address');
     if(left){a.push(x);b.push(y);}
   }
   if(a.length<2)throw RangeError('Lost material seam endpoints');
   return {...s,a:[aid,a],b:[bid,b]};
 });
 return {...draft,panels,seams};
}
export function chartNodes(mesh,panels){
 const maps=new Map(),uvs=new Map(panels.map(p=>[p.id,new Map(p.uv.map((q,i)=>[q,i]))]));
 for(const face of mesh.faces){
   const chart=mesh.faceCharts.get(face),panel=chart.panel,m=maps.get(panel)??new Map(),u=uvs.get(panel);
   for(let j=0;j<3;j++){const i=u.get(chart.uv[j]);if(i==null)throw RangeError('Unbound unique chart address');m.set(i,face[j]);}
   maps.set(panel,m);
 }
 return maps;
}
export function denseBinding(origin,reduced,mesh,material,baseline){
 const dense=assemblePattern(origin,mesh.id,material),coarseNodes=chartNodes(mesh,reduced.draft.panels),denseNodes=chartNodes(dense,origin.panels);
 const retained=new Map(),sourceIndex=[];
 for(const [id,{coarse}] of reduced.charts){
   for(const [i,k] of coarse.sites.entries()){
     const full=denseNodes.get(id).get(k),active=coarseNodes.get(id).get(i);
     if(retained.has(full)&&retained.get(full)!==active)throw RangeError('Ambiguous retained material address');
     retained.set(full,active);sourceIndex[active]=full;
   }
 }
 const seamDelta=Math.max(...mesh.joins.flatMap((j,i)=>j.lengths.map((v,k)=>Math.abs(v-dense.joins[i].lengths[k]))));
 if(seamDelta>1e-12)throw RangeError('Sewn metric altered');
 const mass0=mass(dense),mass1=mass(mesh),initial=dense.p.map(q=>q.clone());
 // Immutable chart/address mapping is already proven at binding. Keep
 // the original authored iteration order and exact welded agreement,
 // avoiding repeated Map/Set construction for every accepted lift.
 const drawPlans=[];
 for(const [id,{binding,coarse,p}] of reduced.charts){
   const a=coarseNodes.get(id),b=denseNodes.get(id),indices=Int32Array.from(coarse.sites,(_,i)=>a.get(i)),targets=new Int32Array(p.uv.length).fill(-1);
   for(const [i,k] of b)targets[i]=k;
   drawPlans.push({binding,indices,targets,source:new Array(indices.length)});
 }
 // A condensed permanent seam has one actual dense welded vertex.
 // Choose its first authored chart as a canonical displacement witness.
 // The other charts reference that vertex rather than making competing
 // positions for an unrepresented physical seam DOF.
 const touched=new Uint8Array(dense.p.length),sharedRemoved=new Set(dense.joins.filter(j=>j.permanent).flatMap(j=>j.marks.flat()).filter(i=>!retained.has(i)));
 function drawField(points,target,interactive=false){
   let disagreement=0,count=0;touched.fill(0);
   for(const {binding,indices,targets,source} of drawPlans){
     for(let i=0;i<indices.length;i++)source[i]=points[indices[i]];
     binding.draw(source,(i,q)=>{
       const k=targets[i];
       if(!(k>=0))throw RangeError('Unmapped dense sewn address');
       if(touched[k]){if(!sharedRemoved.has(k))disagreement=Math.max(disagreement,q.distanceTo(target[k]));}
       else{target[k].copy(q);touched[k]=1;count++;}
     },interactive);
   }
   if(count!==dense.p.length||disagreement>1e-10)throw RangeError('Dense sewn binding lost exact welded continuity');
   return disagreement;
 }
 const update=(measure=true,interactive=false)=>{
   const disagreement=Math.max(drawField(mesh.p,dense.p,interactive),drawField(mesh.prev,dense.prev,interactive));
   let displacement=0;if(measure)for(let i=0;i<dense.p.length;i++)displacement=Math.max(displacement,dense.p[i].distanceTo(initial[i]));
   return {...(measure?{maxInitialDisplacementM:displacement}:{}),sharedJoinErrorM:disagreement};
 };
 // Preserve every original material draw witness, in authored
 // order including shared welded duplicates, for the device history law.
 let deviceRows;
 function deviceHistoryDescriptor(target){
   if(!deviceRows){
     deviceRows=[];
     for(const [id,{binding}] of reduced.charts){
       const a=coarseNodes.get(id),b=denseNodes.get(id);
       for(const [i,r] of binding.bindings)deviceRows.push({dense:b.get(i),f:r.f.map(v=>a.get(v)),weights:r.weights,detail:r.detail});
     }
   }
   return {identity:deviceRows,dense,target,rows:deviceRows,initial:target.relaxedStrain};
 }
 // Apply the original native constitutive law, once for each accepted
 // physical substep, to the original material faces at reconstructed
 // geometry. A trial never mutates the committed dense history.
 function advanceHistory(target,rows){
   if(!rows.length)throw RangeError('Missing accepted material substeps');
   // Reuse the disposable dense trial mesh and seed it from the exact
   // accepted history. Nothing in the actual dense article is changed
   // until the shared solver's complete endpoint validation succeeds.
   installConstitutiveHistory(dense,target.relaxedStrain);
   const shell=constraints(dense);
   for(const {seconds,p} of rows){
     drawField(p,dense.p);endShell(shell,seconds);
   }
   return dense.relaxedStrain?.slice();
 }
 function protect(witnesses,extra){
   const affected=new Set();
   for(const w of witnesses){
     if(w.a===mesh)for(const i of w.aIds)affected.add(i);
     if(w.b===mesh)for(const i of w.bIds)affected.add(i);
     for(const [owner,ids] of [[w.a,w.aIds],[w.b,w.bIds]])if(owner===dense){
       const support=new Set(ids);
       for(const [id,{binding}] of reduced.charts){
         const a=coarseNodes.get(id),b=denseNodes.get(id);
         for(const [i,record] of binding.bindings)if(support.has(b.get(i)))for(const v of record.f)affected.add(a.get(v));
       }
     }
   }
   // Mark all original material addresses represented by any touched
   // coarse interpolation support. Refine contact itself, not the entire
   // garment, with exact source addresses. Do not weaken contact margin.
   let added=0;
   for(const [id,{binding}] of reduced.charts){
     const map=coarseNodes.get(id),set=extra.get(id)??new Set();
     for(const [i,record] of binding.bindings){
       if(record.f.some(v=>affected.has(map.get(v)))&&!set.has(i)){set.add(i);added++;}
     }
     if(set.size)extra.set(id,set);
   }
   return added;
 }
 // Compare the extension of the *same original material edge*
 // against the affine coarse interpolant at its actual two addresses.
 // The initial woven curvature/detail is a measured baseline, not a
 // strain error. Adjacent triangles' strain components are not comparable
 // material samples and falsely flag perfectly valid standing folds.
 const referenceEdges=[];
 for(const [id,{p,binding,coarse}] of reduced.charts){
   const a=coarseNodes.get(id),b=denseNodes.get(id),seen=new Set();
   const base=coarse.sites.map(i=>new Vector3(...p.p[i]));
   const at=(r,positions)=>r.f.reduce((q,k,i)=>q.addScaledVector(positions[k],r.weights[i]),new Vector3());
   const points=new Map([...binding.bindings].map(([i,r])=>[i,at(r,base)]));
   for(const face of p.faces)for(let k=0;k<3;k++){
     const i=face[k],j=face[(k+1)%3],key=i<j?i+':'+j:j+':'+i;
     if(seen.has(key))continue;seen.add(key);
     const exact=new Vector3(...p.p[i]).distanceTo(new Vector3(...p.p[j]));
     referenceEdges.push({id,i,j,x:b.get(i),y:b.get(j),a,
       u:binding.bindings.get(i),v:binding.bindings.get(j),
       base:exact-points.get(i).distanceTo(points.get(j)),
       thickness:(PRESETS[p.material]??material).thickness});
   }
 }
 function strainSites(reset=false){
   const out=[],mapped=new Map();
   const at=(id,i,r,a)=>{
     let m=mapped.get(id);if(!m){m=new Map();mapped.set(id,m);}
     if(!m.has(i))m.set(i,r.f.reduce((q,k,h)=>q.addScaledVector(mesh.p[a.get(k)],r.weights[h]),new Vector3()));
     return m.get(i);
   };
   for(const e of referenceEdges){
     const fine=dense.p[e.x].distanceTo(dense.p[e.y]);
     const coarse=at(e.id,e.i,e.u,e.a).distanceTo(at(e.id,e.j,e.v,e.a));
     if(reset)e.base=fine-coarse;
     else if(Math.abs(fine-coarse-e.base)>e.thickness*.5)out.push({a:dense,aIds:[e.x,e.y],b:null,bIds:[]});
   }
   return out;
 }
 function supportAt(id){
   for(const [panel,{binding}] of reduced.charts){
     const d=denseNodes.get(panel),a=coarseNodes.get(panel);
     for(const [i,r] of binding.bindings)if(d.get(i)===id)return r.f.map((v,k)=>[a.get(v),r.weights[k]]);
   }
   throw RangeError('No native material address for dense vertex');
 }
 // A strain reset changes the reference difference independently of the
 // binding's source positions. Keep both when crossing an execution host.
 if(baseline!==undefined){
   if(!(baseline instanceof Float64Array)||baseline.length!==referenceEdges.length||!baseline.every(Number.isFinite))
     throw RangeError('Adaptive strain baseline changed');
   referenceEdges.forEach((edge,i)=>{edge.base=baseline[i];});
 }
 function checkpoint(){
   // Preserve the actual reduction, even after contact protection or a
   // new material representation at release. Current positions cannot
   // recreate the tangent-frame residuals of the original UV binding.
   const panels=[...reduced.charts].map(([id,{p,coarse}])=>({
     id,basis:Float64Array.from(p.p.flat()),sites:Uint32Array.from(coarse.sites),
     faces:Uint32Array.from(coarse.faces.flat())
   }));
   return {panels,baseline:Float64Array.from(referenceEdges,e=>e.base)};
 }
 // Identify the exact original material support of a false physical
 // chord. Do not enlarge every face sharing a vertex, and preserve welded
 // seam identity across charts. Retained corner vertices are included.
 function sourceSitesForFaces(faces){
   const key=f=>[...f].sort((a,b)=>a-b).join(':');
   const targets=new Set(),sites=new Set();
   for(const n of faces){
     const f=mesh.faces[n];if(!f)throw RangeError('Missing physical chart face');
     targets.add(key(f));for(const i of f)sites.add(sourceIndex[i]);
   }
   for(const [id,{binding}] of reduced.charts){
     const a=coarseNodes.get(id),b=denseNodes.get(id);
     for(const [i,row] of binding.bindings)
       if(targets.has(key(row.f.map(j=>a.get(j)))))sites.add(b.get(i));
   }
   return sites;
 }
 const exact=update();
 return {dense,update,retained,sourceIndex,protect,supportAt,sourceSitesForFaces,strainSites,advanceHistory,deviceHistoryDescriptor,checkpoint,evidence:{prepareMs:reduced.prepareMs,originalFaces:dense.faces.length,solverFaces:mesh.faces.length,originalNodes:dense.p.length,solverNodes:mesh.p.length,mass0,mass1,massErrorKg:Math.abs(mass1-mass0),seamDelta,...exact}};
}

// Reconstruct the cut from accepted material addresses, not from the
// current body pose. The exact welded dense topology is immutable.
export function acceptedDraft(origin,dense,nodes=chartNodes(dense,origin.panels)){
 return {...origin,panels:origin.panels.map(p=>({...p,p:p.uv.map((_,i)=>dense.p[nodes.get(p.id).get(i)].toArray())}))};
}
export function transferRepresentation(origin,dense,ratio,extra=new Map(),moving=false,resolution){
 const nodes=resolution?.nodes??chartNodes(dense,origin.panels);
 const draft=acceptedDraft(origin,dense,nodes),reduced=reduceDraft(draft,dense.material,ratio,extra,resolution);
 if(resolution?.diagnostics)resolution.diagnostics.coarseFaces=reduced.draft.panels.reduce((n,p)=>n+p.faces.length,0);
 if(reduced.draft.panels.every((p,i)=>p.faces.length===draft.panels[i].faces.length)){if(resolution?.diagnostics)resolution.diagnostics.failure='no reduction';return null;}
 const m=assemblePattern(reduced.draft,dense.id,dense.material),dst=chartNodes(m,reduced.draft.panels);
 for(const [id,{coarse}] of reduced.charts)for(const [i,source] of coarse.sites.entries()){
   const a=nodes.get(id).get(source),b=dst.get(id).get(i);
   m.prev[b].copy(dense.prev[a]);
 }
 m.stepSeconds=dense.stepSeconds;m.fitAxes=dense.fitAxes;m.anchored=dense.anchored;m.requireClearance=dense.requireClearance;m.refinement=dense.refinement;m.refinementPhase=dense.refinementPhase;
 const binding=denseBinding(draft,reduced,m,dense.material);
 // The fine constitutive state is always retained, not replaced by
 // interpolated strain. On reduction project only the native coarse
 // sufficient statistic by material-area overlap, preserving its integral.
 if(dense.relaxedStrain?.some(v=>v!==0))projectConstitutiveHistory(dense,m);
 const momentum=moving?restrictMotion(dense,m,binding,resolution?.interactive===true):null;
 if(moving&&!momentum){if(resolution?.diagnostics)resolution.diagnostics.failure='momentum transfer';return null;}
 let positionError=0,historyError=0;
 for(let i=0;i<dense.p.length;i++){
   positionError=Math.max(positionError,dense.p[i].distanceTo(binding.dense.p[i]));
   historyError=Math.max(historyError,dense.prev[i].distanceTo(binding.dense.prev[i]));
 }
 // A topology transition must preserve physical state. If representation
 // cannot express the previous endpoint, keep the existing representation.
 // The bound is Float64 roundoff, not a geometric or strain allowance.
 const scale=Math.max(1,...dense.p.map(q=>q.length()));
 const precision=(resolution?.interactive?Math.sqrt(Number.EPSILON):128*Number.EPSILON)*scale;
 if(resolution?.diagnostics)Object.assign(resolution.diagnostics,{positionError,historyError,precision});
 if(positionError>precision||(!moving&&historyError>precision)){if(resolution?.diagnostics)resolution.diagnostics.failure='initial visual continuity';return null;}
 if(moving){
   const bad=[];
   for(let i=0;i<dense.p.length;i++)if(dense.prev[i].distanceTo(binding.dense.prev[i])>dense.material.thickness*.5)bad.push(i);
   if(bad.length&&!resolution?.interactive){const e=new RangeError('Unresolved material velocity');e.velocitySites=bad;throw e;}
   binding.strainSites(true);
   // Reduced interactive history carries only retained measured sites.
    // Unretained skin/self contact is recomputed on the physical chart.
    if(resolution?.interactive){
      m.contactNodes={};for(const [label,ids] of Object.entries(dense.contactNodes??{}))
        m.contactNodes[label]=new Set([...ids].map(i=>binding.retained.get(i)).filter(Number.isInteger));
    }else copyContacts(dense,m,i=>binding.retained.get(i));
 }
 if(resolution?.diagnostics)Object.assign(resolution.diagnostics,{massErrorKg:binding.evidence.massErrorKg,massKg:binding.evidence.mass0});
 if(m.faces.length>=dense.faces.length||binding.evidence.massErrorKg>128*Number.EPSILON*Math.max(1,binding.evidence.mass0)){if(resolution?.diagnostics)resolution.diagnostics.failure='mass or face count';return null;}
 return {m,binding,extra,positionError,historyError,momentum};
}
export function trialDense(a){
 if(!a.binding)return a.m;
 a.binding.update(false,a.lod?.interactive===true&&a.lod.rotatingDetail===true);
 const d=a.binding.dense;
 if(a.lod&&!restrictMotion(a.m,d))throw RangeError('Unrepresentable lifted velocity');
 return d;
}
export function updateAcceptedDense(a){
 if(!a.binding)return a.dense;
 const d=trialDense(a);d.stepSeconds=a.m.stepSeconds;
 for(let i=0;i<a.dense.p.length;i++){
   a.dense.p[i].copy(d.p[i]);a.dense.prev[i].copy(d.prev[i]);
 }
 a.dense.stepSeconds=a.m.stepSeconds;
 if(a.lod)copyContacts(a.m,a.dense,i=>a.binding.sourceIndex[i]);
 return a.dense;
}
// Refine source material addresses from exact dense swept contact.
// No spatial nearest-neighbor weld and no changed rest dimensions.
export function protectContacts(a,witnesses){
 if(!a.binding)return 0;
 const rows=witnesses.map(w=>({...w,a:w.a===a.dense?a.binding.dense:w.a,b:w.b===a.dense?a.binding.dense:w.b}));
 return a.binding.protect(rows,a.extra);
}
// Rebuild the world-space cache against the new material support. Keep
// the previous root transform for the next sweep even when a checkpoint
// is taken before the room gets to observe the newly accepted interval.
export function replaceChart(a,candidate){
 const {world}=a,next={...candidate,inv:constraints(candidate.m).inv,world:null};
 if(world?.lastMatrix){
   worldSurfaces([next],world.lastMatrix,world.frame,()=>false,true);
   next.world.rejected=world.rejected;
 }
 Object.assign(a,next);
}
export function useFull(a){
 if(!a.binding)return false;
 if(!a.lod)updateAcceptedDense(a);
 replaceChart(a,{m:a.dense,binding:null});
 return true;
}

// L2 projection of the piecewise-constant internal strain field in
// immutable material coordinates. No nearest-point lookup, reset or
// transfer between different panels/materials. Fine history stays intact.
export function projectConstitutiveHistory(source,target){
 const area=t=>Math.abs(t.slice(1,-1).reduce((n,p,i)=>{const a=t[0],q=t[i+2];return n+(p[0]-a[0])*(q[1]-a[1])-(p[1]-a[1])*(q[0]-a[0]);},0))*.5;
 const cross=(a,b,p)=>(b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0]);
 function intersection(a,b){
   const orientation=Math.sign(cross(...b));if(!orientation)return 0;
   let poly=a;
   for(let i=0;i<3&&poly.length;i++){
     const u=b[i],v=b[(i+1)%3],next=[];
     for(let j=0;j<poly.length;j++){
       const p=poly[j],q=poly[(j+1)%poly.length],x=orientation*cross(u,v,p),y=orientation*cross(u,v,q);
       if(x>=0)next.push(p);
       if((x<0)!==(y<0)){
         const h=x/(x-y);next.push([p[0]+h*(q[0]-p[0]),p[1]+h*(q[1]-p[1])]);
       }
     }
     poly=next;
   }
   return poly.length>=3?area(poly):0;
 }
 const bounds=uv=>[Math.min(...uv.map(p=>p[0])),Math.min(...uv.map(p=>p[1])),Math.max(...uv.map(p=>p[0])),Math.max(...uv.map(p=>p[1]))];
 const panels=new Map();
 for(const [i,f] of source.faces.entries()){
   const chart=source.faceCharts.get(f),rows=panels.get(chart.panel)??[];
   rows.push({i,uv:chart.uv,material:chart.material,box:bounds(chart.uv)});panels.set(chart.panel,rows);
 }
 const grids=new Map();
 for(const [id,rows] of panels){
   const lo=[Math.min(...rows.map(r=>r.box[0])),Math.min(...rows.map(r=>r.box[1]))],hi=[Math.max(...rows.map(r=>r.box[2])),Math.max(...rows.map(r=>r.box[3]))];
   const n=Math.max(1,Math.ceil(Math.sqrt(rows.length))),scale=hi.map((v,i)=>n/Math.max(v-lo[i],Number.MIN_VALUE)),bins=new Map();
   const cells=box=>{
     const a=[0,1].map(i=>Math.min(n-1,Math.max(0,Math.floor((box[i]-lo[i])*scale[i]))));
     const b=[0,1].map(i=>Math.min(n-1,Math.max(0,Math.floor((box[i+2]-lo[i])*scale[i]))));
     const out=[];for(let y=a[1];y<=b[1];y++)for(let x=a[0];x<=b[0];x++)out.push(y*n+x);return out;
   };
   for(const row of rows)for(const k of cells(row.box)){const v=bins.get(k)??[];v.push(row);bins.set(k,v);}
   grids.set(id,{cells,bins});
 }
 const history=new Array(3*target.faces.length).fill(0),integral=[0,0,0],reference=[0,0,0];
 for(const [i,f] of source.faces.entries()){const A=area(source.faceCharts.get(f).uv);for(let j=0;j<3;j++)reference[j]+=A*source.relaxedStrain[3*i+j];}
 for(const [i,f] of target.faces.entries()){
   const chart=target.faceCharts.get(f),g=grids.get(chart.panel),A=area(chart.uv);
   if(!g||!(A>0))throw RangeError('Material history chart mismatch');
   const q=[0,0,0];let covered=0;
   for(const r of new Set(g.cells(bounds(chart.uv)).flatMap(k=>g.bins.get(k)??[]))){
     const a=intersection(chart.uv,r.uv);if(!a)continue;
     if(r.material!==chart.material)throw RangeError('Material history identity mismatch');
     covered+=a;for(let j=0;j<3;j++)q[j]+=a*source.relaxedStrain[3*r.i+j];
   }
   // Account for cancellation in the absolute authored UV coordinates.
   const coordinate=Math.max(...chart.uv.flat().map(Math.abs)),precision=128*Number.EPSILON*Math.max(A,coordinate*coordinate);
   if(Math.abs(covered-A)>precision)throw RangeError('Material history chart area not preserved');
   for(let j=0;j<3;j++){history[3*i+j]=q[j]/covered;integral[j]+=A*history[3*i+j];}
 }
 if(integral.some((v,i)=>Math.abs(v-reference[i])>Math.sqrt(Number.EPSILON)*Math.max(Math.abs(v),Math.abs(reference[i]),Number.MIN_VALUE)))throw RangeError('Material history integral changed');
 target.relaxedStrain=history;
 return {sourceIntegral:reference,targetIntegral:integral};
}

export function installConstitutiveHistory(m,history){
 const s=constraints(m);
 if(!s.tris.some(t=>t.response.relaxationFraction||t.response.tensileSoftening))return;
 if(history&&history.length!==3*s.tris.length)throw RangeError('Constitutive history shape changed');
 m.relaxedStrain=history?.slice()??new Array(3*s.tris.length).fill(0);
 for(const [i,t] of s.tris.entries())for(let j=0;j<3;j++)t.q[j]=m.relaxedStrain[3*i+j];
}

// Restore the exact coarse support against the destination's immutable
// material charts. Re-running geometric simplification on a new pose can
// select different triangles even with the same target and protected set.
function rebind(draft,dense,{panels,baseline}){
 if(!Array.isArray(panels)||panels.length!==draft.panels.length||!(baseline instanceof Float64Array))
   throw RangeError('Adaptive panel count or baseline changed');
 const charts=new Map(),reduced=[];
 const origin={...draft,panels:draft.panels.map((local,index)=>{
   const {id,basis,sites,faces}=panels[index],n=local.uv.length;
   if(id!==local.id||!(basis instanceof Float64Array)||basis.length!==3*n||
      !basis.every(Number.isFinite)||!(sites instanceof Uint32Array)||!sites.length||
      !sites.every((v,i)=>v<n&&(!i||sites[i-1]<v))||!(faces instanceof Uint32Array)||
      !faces.length||faces.length%3||!faces.every(i=>i<sites.length)||
      new Set(faces).size!==sites.length)throw RangeError('Invalid adaptive material addresses');
   const p={...local,p:Array.from({length:n},(_,i)=>[basis[i*3],basis[i*3+1],basis[i*3+2]])};
   const sourceMap=new Array(n);
   sites.forEach((v,i)=>{sourceMap[v]=i;});
   const coarse={sites:Array.from(sites),sourceMap,uv:Array.from(sites,i=>p.uv[i]),
     faces:Array.from({length:faces.length/3},(_,i)=>[faces[i*3],faces[i*3+1],faces[i*3+2]])};
   const panel={pattern:{faces:p.faces,uv:p.uv},used:new Set(p.faces.flat())};
   const binding=bindSewnChart(panel,p.p.map(q=>new Vector3(...q)),coarse);
   charts.set(id,{p,coarse,binding});
   reduced.push({...p,p:coarse.sites.map(i=>p.p[i]),uv:coarse.uv,faces:coarse.faces});
   return p;
 })};
 const cut=sewnDraft(origin,reduced,charts);
 const m=assemblePattern(cut,dense.id,dense.material);
 return {m,binding:denseBinding(origin,{draft:cut,charts},m,dense.material,baseline)};
}

export function checkpointAdaptive(a,mesh){
 return {format:'sewn-adaptive/1',...(a.lod&&{lod:a.lod}),extra:a.extra,contactActive:a.contactActive,refineRoom:a.refineRoom,
   binding:a.binding?.checkpoint()??null,
   fine:a.binding?{mesh:mesh(a.dense),links:a.dense.links}:null};
}
export function restoreAdaptive(a,row,installMesh,installLinks){
 // Earlier physical/1 checkpoints represented only the original fine mesh.
 // Their entire topology must still pass the enclosing installMesh check.
 if(row===undefined){
   delete a.lod;
   Object.assign(a,{m:a.dense,binding:null,extra:new Map(),contactActive:undefined,refineRoom:undefined});
   return;
 }
 if(row?.format!=='sewn-adaptive/1'||!(row.extra instanceof Map)||
    ![row.refineRoom,row.contactActive].every(v=>v===undefined||typeof v==='boolean')||
    (row.binding===null)!==(row.fine===null))
   throw RangeError('Invalid adaptive checkpoint');
 for(const [id,sites] of row.extra){
   const p=a.draft.panels.find(p=>p.id===id);
   if(!p||!(sites instanceof Set)||![...sites].every(i=>Number.isInteger(i)&&i>=0&&i<p.uv.length))
     throw RangeError('Invalid protected contact address');
 }
 if(row.lod!==undefined){
   const {spacing,required,failed,quiet,pending}=row.lod??{};
    const integrity=row.lod.integrity;
    if(integrity!==undefined&&(!(integrity instanceof Set)||![...integrity].every(i=>Number.isInteger(i)&&i>=0&&i<a.dense.p.length)))
      throw RangeError('Invalid material integrity address');
   if(pending!==undefined&&(!(pending instanceof Set)||![...pending].every(i=>Number.isInteger(i)&&i>=0&&i<a.dense.p.length)))
     throw RangeError('Invalid coupled material address');
   if(!(spacing>0&&Number.isFinite(spacing))||!(required instanceof Set)||
      ![...required].every(i=>Number.isInteger(i)&&i>=0&&i<a.dense.p.length)||
      typeof failed!=='boolean'||!Number.isSafeInteger(quiet)||quiet<0)
     throw RangeError('Invalid physical resolution checkpoint');
 }
 const next=row.binding?rebind(a.draft,a.dense,row.binding):{m:a.dense,binding:null};
 if(next.binding){
   installLinks(a.dense.links,row.fine.links);
   installMesh(a.dense,row.fine.mesh);
 }
 // Keep the original dense object bound to the view and native hand
 // lookup. Only the private physical chart is replaceable.
 Object.assign(a,next,{lod:row.lod,extra:row.extra,contactActive:row.contactActive,refineRoom:row.refineRoom});
}

// Restrict the accepted displacement, not a new body pose. Translating
// the centre-of-mass velocity preserves impulse. Scale only fluctuations
// when the new mass quadrature would inject kinetic energy. The untouched
// fine previous field survives until an accepted physical substep.
function restrictMotion(dense,m,binding,interactive=false){
 const dt=dense.stepSeconds||1;
 function measure(mesh){
   const inv=constraints(mesh).inv,mean=new Vector3(),v=new Vector3();
   let mass=0;
   for(let i=0;i<inv.length;i++){
     if(!(inv[i]>0))throw RangeError('Unsupported pinned sewn vertex');
     mass+=1/inv[i];
     mean.addScaledVector(v.subVectors(mesh.p[i],mesh.prev[i]),1/inv[i]);
   }
   mean.divideScalar(mass);
   let variance=0;
   for(let i=0;i<inv.length;i++)variance+=v.subVectors(mesh.p[i],mesh.prev[i]).sub(mean).lengthSq()/inv[i];
   return {mass,mean,variance,energy:(variance+mass*mean.lengthSq())/(2*dt*dt)};
 }
 const fine=measure(dense),coarse=measure(m),v=new Vector3();
 const scale=coarse.variance>fine.variance?Math.sqrt(fine.variance/coarse.variance):1;
 for(let i=0;i<m.p.length;i++){
   v.subVectors(m.p[i],m.prev[i]).sub(coarse.mean).multiplyScalar(scale).add(fine.mean);
   m.prev[i].copy(m.p[i]).sub(v);
 }
 binding?.update(false,interactive);
 const end=measure(m);
 const errorNs=end.mean.multiplyScalar(end.mass).distanceTo(fine.mean.multiplyScalar(fine.mass))/dt;
 if(!Number.isFinite(errorNs)||errorNs>1e-10||end.energy>fine.energy+1e-10)return null;
 return {errorNs,beforeJ:fine.energy,afterJ:end.energy};
}
function copyContacts(src,dst,map){
 const sets={};
 for(const [label,nodes] of Object.entries(src.contactNodes??{})){
   const set=sets[label]=new Set();
   for(const i of nodes){
     const j=map(i);
     if(!Number.isInteger(j))throw RangeError('Unmapped contact point');
     set.add(j);
   }
 }
 dst.contactNodes=sets;
 for(const k of ['contacts','contactEstimate','tension']){
   if(src[k]!==undefined)dst[k]=structuredClone(src[k]);else delete dst[k];
 }
 if(src.links.length!==dst.links.length)throw RangeError('Sewn link count changed');
 for(const [i,link] of src.links.entries())for(const k of ['slipM','forceEstimateN','strain']){
   if(link[k]===undefined)delete dst.links[i][k];else dst.links[i][k]=link[k];
 }
}
// Only immutable cut coordinates, stitch incidence and chart addresses
// survive a pose change. Every contact and motion test is run anew.
const cutCache=new WeakMap();
function materialSupport({dense,draft}){
 const prior=cutCache.get(dense);
 if(prior?.faces===dense.faces&&prior.panels===draft.panels&&prior.charts===dense.faceCharts&&prior.joins===dense.joins)return prior;
 const areas=new Map(),nodes=chartNodes(dense,draft.panels);
 for(const f of dense.faces){
   const id=dense.faceCharts.get(f).panel;
   areas.set(id,(areas.get(id)??0)+area(dense,f));
 }
 // Keep the incident triangles that give stitch vertices their mass
 // and transfer seam tension, including joins with nonzero slack.
 const seams=expandPatch(dense,new Set(dense.joins.flatMap(j=>j.marks.flat())));
 const support={areas,nodes,seams,faces:dense.faces,panels:draft.panels,charts:dense.faceCharts,joins:dense.joins};
 cutCache.set(dense,support);
 return support;
}
function protectedPanels({nodes,seams},ids,contact){
 const extra=new Map();
 for(const [panel,map] of nodes){
   const set=new Set();
   for(const [k,id] of map)if(ids.has(id)||seams.has(id)||contact.has(id))set.add(k);
   if(set.size)extra.set(panel,set);
 }
 return extra;
}
function retains(binding,ids){
 for(const i of ids)if(!binding.retained.has(i))return false;
 return true;
}
export function localResolution(a,attention,policy,sites,report,force=false){
 const dense=a.dense,prior=a.lod,spacing=policy.spacingM;
 const required=protectedNodes(dense,attention,expandPatch(dense,sites));
 // Committed contact can outlive the predicted pad sweep. Its support
 // must stay physical even while the transient prediction ages out.
 const loaded=new Set();
 for(const nodes of Object.values(dense.contactNodes??{}))for(const i of nodes)if(!sites.has?.(i))loaded.add(i);
 const contact=loaded.size?expandPatch(dense,loaded):loaded;
 // A quiet patch can return to a coarse chart after the previous contact
 // clears. Do not rebuild an unchanged chart at every physical tick.
 if(!force&&prior?.spacing===spacing){
   // Older checkpoints retained each stitch vertex, but may have
   // condensed the incident faces that distribute its reaction.
   const covered=a.binding&&retains(a.binding,required)&&retains(a.binding,contact)&&retains(a.binding,materialSupport(a).seams);
   let release=prior.required.size>required.size;
   if(!release)for(const i of prior.required)if(!required.has(i)){release=true;break;}
   const same=!release&&prior.required.size===required.size;
   if(covered&&(!release||prior.quiet<2)){
     // A saved or rollback chart may own the old set. Reuse its immutable
     // membership only after proving equality. Never edit the prior set.
     let keep=prior.required;
     if(!same){
       keep=new Set(prior.required);
       for(const i of required)keep.add(i);
     }
     a.lod={...prior,required:keep,quiet:release?prior.quiet+1:0};return true;
   }
   if(!a.binding&&prior.failed&&same&&prior.quiet<2){
     a.lod={...prior,quiet:prior.quiet+1};return false;
   }
 }
 const start=performance.now();
 a.lod={spacing,required,quiet:0,failed:false};
 const info={id:dense.id,reason:'local resolution',required:required.size,spacingM:spacing};
 try{
   if(required.size===dense.p.length)return false;
   const resolution={...materialSupport(a),spacingM:spacing};
   for(;;){
     try{
       const candidate=transferRepresentation(a.draft,dense,1,protectedPanels(resolution,required,contact),true,resolution);
       if(!candidate)return false;
       replaceChart(a,candidate);
       Object.assign(info,{positionError:a.positionError,historyError:a.historyError,momentum:a.momentum});
       return true;
     }catch(error){
       if(!error.velocitySites)throw error;
       const size=required.size;
       for(const i of error.velocitySites)required.add(i);
       if(required.size===size||required.size===dense.p.length)return false;
     }
   }
 }catch(error){info.error=error.message;return false;}
 finally{
   a.lod.failed=!info.momentum;
   report.adaptive.push({...info,faces:a.m.faces.length,ms:performance.now()-start});
 }
}

// Coarse interactive physical chart. Authored surface and visual relief still
// use exact original addresses. The selected policy controls approximation;
// active hand/tool sites and welded seam vertices remain actual DOFs.
export function interactiveResolution(a,spacing,sites,report){
 const dense=a.dense,required=expandPatch(dense,sites),prior=a.lod;
 if(a.binding&&prior?.interactive&&prior.pairedSeams===true&&prior.spacing===spacing&&retains(a.binding,required)){
   // Releasing a hand leaves a valid physical chart. Keep its drape and
   // rest lengths until new support or a spacing change requires a cut.
   // Publish the actual active set, without mutating the saved parent.
   const same=required.size===prior.required.size&&[...required].every(i=>prior.required.has(i));
   if(!same||!prior.rotatingDetail)a.lod={...prior,required,rotatingDetail:true};
   return true;
 }
 const start=performance.now(),support=materialSupport(a),diagnostics={};
 const seams=new Set(dense.joins.filter(j=>!j.permanent).flatMap(j=>j.marks.flat()));
 try{
   const resolution={...support,seams,spacingM:spacing,interactive:true,diagnostics};
   // On the first transition from a legacy paired chart, reconstruct
   // both endpoints from the accepted physical support before binding
   // a different chart. Never bake an extrapolated spike into its basis.
   let source=dense;
   if(a.binding&&prior?.interactive&&!prior.rotatingDetail){
     const lifted=trialDense({...a,lod:{...prior,rotatingDetail:true}});
     source={...dense,p:lifted.p,prev:lifted.prev};
   }
   const next=transferRepresentation(a.draft,source,1,protectedPanels(resolution,required,new Set()),true,resolution);
   if(!next)return false;
   replaceChart(a,next);a.lod={interactive:true,pairedSeams:true,rotatingDetail:true,spacing,required,quiet:0,failed:false};
   return true;
 }finally{
   report.adaptive.push({id:dense.id,reason:'interactive physical chart',faces:a.m.faces.length,
      required:required.size,spacingM:spacing,ms:performance.now()-start,diagnostics,positionError:a.positionError,historyError:a.historyError,momentum:a.momentum});
 }
}


// Original-material integrity witnesses from a trial, never from a
// previous rendered image or a coarse bounding box. The candidate lift
// must already have been updated via trialDense. Exact contact witnesses
// may refer either to a physical full article or its disposable dense lift.
export function interactiveLiftIssues(articles,witnesses=[]){
  const issues=new Map();
  for(const a of articles)if(a.binding){
    const local=new Set();
    for(const w of a.binding.strainSites())for(const i of w.aIds)local.add(i);
    if(local.size)issues.set(a,local);
  }
  for(const w of witnesses)if(w.depth>0){
    for(const a of articles){
      const m=a.binding?.dense??a.m;
      if(w.a!==m&&w.b!==m)continue;
      const local=issues.get(a)??new Set();
      for(const i of [...(w.a===m?w.aIds??[]:[]),...(w.b===m?w.bIds??[]:[])])local.add(i);
      if(local.size)issues.set(a,local);
    }
  }
  return issues;
}
