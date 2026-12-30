import {Vector3} from 'three';
// Distances are metres. Resolution hints never grant contact or acceptance.
// Keep consumer requests scoped to one simulation and nestable across awaits.
const requests=new WeakMap(), diagnostics=new WeakMap(), topology=new WeakMap();
export function requestFullResolution(owner){
  if(!owner)throw TypeError('Physical simulation owner required');
  requests.set(owner,(requests.get(owner)??0)+1);
  let open=true;
  return ()=>{if(open){open=false;requests.set(owner,requests.get(owner)-1);}};
}
export function lodPolicy(attention={},owner){
  const p=attention?.policy??{};
  const mode=requests.get(owner)||p.mode==='full'?'full':p.mode==='legacy'?'legacy':p.mode==='interactive'?'interactive':'adaptive';
  const spacingM=Number.isFinite(p.spacingM)&&p.spacingM>0?p.spacingM:.06;
  return {mode,spacingM,...(mode==='interactive'?{skinSpacingM:Number.isFinite(p.skinSpacingM)&&p.skinSpacingM>0?p.skinSpacingM:.035,passes:Number.isSafeInteger(p.passes)&&p.passes>0?p.passes:3}:{})};
}
// The enrolled 177323 replay exhausted both the new chart and its dense
// retry. Preserve the previous selection for worn articles until the
// execution owner opts into the new path. Direct full requests win.
export function wardrobePolicy(attention,owner){
  const selected=lodPolicy(attention,owner);
  if(selected.mode==='adaptive'&&attention?.policy?.mode!=='adaptive')
    selected.mode='legacy';
  return selected;
}
function sizes(articles){
  return articles.map(a=>({id:a.m.id,physicalFaces:a.m.faces.length,visualFaces:a.dense.faces.length,
    protectedNodes:a.lod?.required.size??0,physicalNodes:a.m.p.length,visualNodes:a.dense.p.length}));
}
export function inspectPhysicalLOD(owner){
  const last=diagnostics.get(owner),report=owner?.report??last?.report;
  if(!report)return null;
  const current=last?.report===report;
  // A restored checkpoint, late rejection, or an in-flight update must
  // never satisfy a new full-resolution request using the previous proof.
  const rows=owner.articles?sizes(owner.articles):report.resolution;
  return structuredClone({...report.lod,articles:rows,accepted:current&&report.accepted===true&&!report.rejected,
    sequence:last?.sequence??0,elapsedMs:report.elapsedMs,quality:report.quality??'full-work',fullWorkChecked:report.result?.fullWorkChecked!==false,full:report.result?.fullWorkChecked!==false&&!!rows?.length&&rows.every(r=>r.visualFaces===r.physicalFaces&&r.visualNodes===r.physicalNodes),
    changes:(report.adaptive??[]).map(({id,reason,faces})=>({id,reason,faces}))});
}
export function recordLOD(owner,report,articles){
  report.resolution=sizes(articles);
  diagnostics.set(owner,{report,sequence:(diagnostics.get(owner)?.sequence??0)+1});
}

// Return dense material addresses for only the articles implicated in a
// crossing. A skin triangle has no garment address. Coarse face numbers
// are not comparable to the original indices after a chart replacement.
export function crossingSites(articles,audit,coarse=false,witnesses=[]){
  const out=new Map();
  for(const a of articles)if(a.binding){
    const m=coarse?a.m:a.binding.dense,ids=new Set();
    for(const pair of Object.values(audit.examples).flat())for(const [id,index] of [pair.a,pair.b])
      if(id===m.id)for(const i of m.faces[index])ids.add(coarse?a.binding.sourceIndex[i]:i);
    for(const w of witnesses)if(w.depth>0){
      if(w.a===m)for(const i of w.aIds)ids.add(i);
      if(w.b===m)for(const i of w.bIds)ids.add(i);
    }
    if(ids.size)out.set(a,ids);
  }
  return out;
}

// Two triangles sharing AB have the same affine deformation exactly when
// their two interpolations at the material intersection of AB and CD
// agree (C,D are opposite vertices). Precompute the material coordinates.
// Using differences from A gives a displacement in metres, even under
// finite stretch, shear, translation or rotation. Never cross a UV seam.
function stencil(m,e){
  const {a,b,left,right}=e,f=m.faces[left],g=m.faces[right];
  const l=m.faceCharts.get(f),r=m.faceCharts.get(g);
  if(!l||!r||l.panel!==r.panel||l.material!==r.material)return null;
  const c=f.find(k=>k!==a&&k!==b),d=g.find(k=>k!==a&&k!==b);
  const A=l.uv[f.indexOf(a)],B=l.uv[f.indexOf(b)],C=l.uv[f.indexOf(c)],D=r.uv[g.indexOf(d)];
  const U=r.uv[g.indexOf(a)],V=r.uv[g.indexOf(b)];
  if(A[0]!==U[0]||A[1]!==U[1]||B[0]!==V[0]||B[1]!==V[1])return null;
  const x=B[0]-A[0],y=B[1]-A[1],u=C[0]-A[0],v=C[1]-A[1];
  const h=x*v-y*u,k=x*(D[1]-A[1])-y*(D[0]-A[0]);
  if(!(h*k<0))return null;
  const s=h/(h-k),t=((u+s*(D[0]-C[0]))*x+(v+s*(D[1]-C[1]))*y)/(x*x+y*y);
  return {c,d,s,t,thickness:l.material?.thickness};
}
function strainJump(row,a,b,{c,d,s,t},limit){
  const p=row[c],q=row[d];
  const x=p.x-a.x+s*(q.x-p.x)-t*(b.x-a.x);
  const y=p.y-a.y+s*(q.y-p.y)-t*(b.y-a.y);
  const z=p.z-a.z+s*(q.z-p.z)-t*(b.z-a.z);
  return !(x*x+y*y+z*z<=limit*limit);
}
function adjacency(m){
  let cached=topology.get(m.faces);
  if(cached&&cached.charts===m.faceCharts)return cached;
  const n=m.p.length,edges=new Map(),ring=Array.from({length:n},()=>new Set()),boundary=new Set();
  for(const [i,f] of m.faces.entries())for(let k=0;k<3;k++){
    const a=f[k],b=f[(k+1)%3],key=Math.min(a,b)*n+Math.max(a,b);
    ring[a].add(b);ring[b].add(a);
    const e=edges.get(key);
    if(e)e.right=i;
    else{
      const uv=m.faceCharts?.get(f)?.uv;
      const rest=uv?Math.hypot(uv[k][0]-uv[(k+1)%3][0],uv[k][1]-uv[(k+1)%3][1]):null;
      edges.set(key,{a,b,left:i,rest});
    }
  }
  for(const e of edges.values()){
    if(e.right===undefined){boundary.add(e.a);boundary.add(e.b);}
    else if(m.faceCharts)e.stencil=stencil(m,e);
  }
  cached={edges:[...edges.values()],ring,boundary,charts:m.faceCharts};
  topology.set(m.faces,cached);return cached;
}
export function expandPatch(m,ids){
  const {ring}=adjacency(m),out=new Set(ids);
  for(const i of ids)for(const j of ring[i]??[])out.add(j);
  return out;
}
// Contact and geometric error are mandatory even if gaze points elsewhere.
// Fold sag and relative displacement use actual cloth thickness as a scale.
export function protectedNodes(m,attention={},extra=[],audit){
  const {edges,boundary}=adjacency(m),out=new Set(extra);
  // Optional site attribution for checkpoint replay. Extra support excludes
  // the direct contact addresses, so a one-ring fan is measured separately.
  const reasons=audit&&new Uint8Array(m.p.length);
  let extensions=0,compressions=0;
  for(const nodes of Object.values(m.contactNodes??{}))for(const i of nodes){
    out.add(i);if(reasons)reasons[i]=1;
  }
  if(reasons)for(const i of out)if(!reasons[i])reasons[i]=2;
  for(const i of boundary){out.add(i);if(reasons)reasons[i]|=4;}
  const t=m.material?.thickness||.001;
  const {points=[],gaze}=attention??{};
  const normals=new Float64Array(m.faces.length*3);
  for(const [i,[a,b,c]] of m.faces.entries()){
    const p=m.p[a],q=m.p[b],r=m.p[c];
    const x=q.x-p.x,y=q.y-p.y,z=q.z-p.z,u=r.x-p.x,v=r.y-p.y,w=r.z-p.z;
    const nx=y*w-z*v,ny=z*u-x*w,nz=x*v-y*u,s=1/(Math.sqrt(nx*nx+ny*ny+nz*nz)||1);
    normals[3*i]=nx*s;normals[3*i+1]=ny*s;normals[3*i+2]=nz*s;
  }
  const d=gaze?.direction,g=gaze?.origin;
  for(const [i,p] of m.p.entries()){
    for(const {kind,p:q} of points){
      const x=p.x-q[0],y=p.y-q[1],z=p.z-q[2];
      const radius=kind==='construction'?.09:kind==='touch'?.05:.04;
      if(x*x+y*y+z*z<=radius*radius){out.add(i);if(reasons)reasons[i]|=8;break;}
    }
    if(d&&g){
      const x=p.x-g[0],y=p.y-g[1],z=p.z-g[2],r=x*d[0]+y*d[1]+z*d[2];
      if(r>0&&x*x+y*y+z*z-r*r<(.012+.055*r)**2){out.add(i);if(reasons)reasons[i]|=16;}
    }
  }
  for(const {a,b,left,right,rest,stencil} of edges){
    if(right===undefined)continue;
    const i=3*left,j=3*right,p=m.p[a],q=m.p[b],old=m.prev?.[a],prev=m.prev?.[b];
    const dot=normals[i]*normals[j]+normals[i+1]*normals[j+1]+normals[i+2]*normals[j+2];
    const x=p.x-q.x,y=p.y-q.y,z=p.z-q.z;
    const thickness=stencil?.thickness??t;
    const moving=old&&prev&&((x-old.x+prev.x)**2+(y-old.y+prev.y)**2+(z-old.z+prev.z)**2)>thickness*thickness;
    // Absolute extension is diagnostic. A uniformly strained panel is
    // reproduced by affine interpolation. Across a UV seam retain the
    // original length test. The cut also enforces every stitch address.
    const delta=(reasons||stencil===null)&&rest?Math.sqrt(x*x+y*y+z*z)-rest:0;
    const history=m.relaxedStrain;
    // A stationary shape can still contain a relaxation or peak-strain
    // front. Compare the dimensionless jump over one material edge.
    const front=stencil&&history&&rest*Math.max(Math.abs(history[i]-history[j]),
      Math.abs(history[i+1]-history[j+1]),Math.abs(history[i+2]-history[j+2]))>thickness*.5;
    const stretched=stencil?front||strainJump(m.p,p,q,stencil,thickness*.5):Math.abs(delta)>thickness*.5;
    const fold=(1-dot)*(x*x+y*y+z*z)>2*thickness*thickness;
    if(reasons&&rest){
      if(delta>thickness*.5)extensions++;
      if(delta< -thickness*.5)compressions++;
    }
    if(stretched||moving||fold){
      out.add(a);out.add(b);
      if(front){
        out.add(stencil.c);out.add(stencil.d);
        if(reasons){reasons[stencil.c]|=32;reasons[stencil.d]|=32;}
      }
      if(reasons){
        const mask=(stretched?32:0)|(moving?64:0)|(fold?128:0);
        reasons[a]|=mask;reasons[b]|=mask;
      }
    }
  }
  if(reasons){
    const names=['directContact','extraSupport','boundary','point','gaze','strain','relativeMotion','fold'];
    const counts=new Uint32Array(256);
    for(const mask of reasons)counts[mask]++;
    const sites={};
    for(const [k,name] of names.entries()){
      const bit=1<<k;
      let inclusive=0;
      for(let mask=bit;mask<counts.length;mask++)if(mask&bit)inclusive+=counts[mask];
      sites[name]={inclusive,only:counts[bit]};
    }
    Object.assign(audit,{required:out.size,unprotected:counts[0],sites,extensions,compressions});
  }
  return out;
}

// Coarse body-contact proxy for interactive material work. Its vertices are
// actual posed-skin cluster means, not substituted anatomy. Contract only
// connected vertices in a spatial cell, retaining the original triangle
// orientation and re-evaluating both temporal endpoints on each frame.
const interactiveSkinCache=new WeakMap();
export function interactiveSkin(skin,spacing){
 if(!(spacing>0&&Number.isFinite(spacing)))return skin;
 let plan=interactiveSkinCache.get(skin.faces);
 if(!plan||plan.spacing!==spacing){
  const n=skin.p.length,parents=Int32Array.from({length:n},(_,i)=>i),cell=skin.p.map(p=>[p.x,p.y,p.z].map(v=>Math.floor(v/spacing)).join(':'));
  function root(i){while(parents[i]!==i){parents[i]=parents[parents[i]];i=parents[i];}return i;}
  for(const f of skin.faces)for(let j=0;j<3;j++){
   const a=f[j],b=f[(j+1)%3];if(cell[a]===cell[b]){const x=root(a),y=root(b);if(x!==y)parents[y]=x;}
  }
  const byRoot=new Map(),indices=new Int32Array(n),groups=[];
  for(let i=0;i<n;i++){const k=root(i);if(!byRoot.has(k)){byRoot.set(k,groups.length);groups.push([]);}indices[i]=byRoot.get(k);groups[indices[i]].push(i);}
  const faces=[],seen=new Set();
  for(const f of skin.faces){const mapped=f.map(i=>indices[i]);if(new Set(mapped).size!==3)continue;
   const key=[...mapped].sort((a,b)=>a-b).join(':');if(!seen.has(key)){seen.add(key);faces.push(mapped);}
  }
  if(!faces.length)return skin;
  plan={spacing,groups,proxy:{id:skin.id,material:skin.material,p:groups.map(()=>new Vector3()),prev:groups.map(()=>new Vector3()),faces,kinematicSurface:true,fixedSweptGeometry:true}};
  interactiveSkinCache.set(skin.faces,plan);
 }
 const {groups,proxy}=plan;
 for(const [i,group] of groups.entries()){
  const p=proxy.p[i].set(0,0,0),q=proxy.prev[i].set(0,0,0);
  for(const k of group){p.add(skin.p[k]);q.add(skin.prev[k]);}p.divideScalar(group.length);q.divideScalar(group.length);
 }
 proxy.sweepRevision={};
 proxy.resolutionM=spacing;
 return proxy;
}

export function interactiveContactReceipt(meshes,skin,shapes,dt,{constraints,kinematicSurfaceContacts,softContacts,projectCapsules},resolutionM){
 const previous=meshes.map(m=>m.prev),saved=skin?.prev;
 let body=0,cloth=0,rigid=0,hand=0;
 try{
   for(const m of meshes)m.prev=m.p;
   if(skin){skin.prev=skin.p;skin.sweepRevision={};
     body=kinematicSurfaceContacts(meshes,constraints,skin,dt,{collectOnly:true}).witnesses.reduce((v,w)=>Math.max(v,w.depth),0);}
   cloth=softContacts(meshes,constraints,dt,null,{},null,true).witnesses.reduce((v,w)=>Math.max(v,w.depth),0);
   for(const m of meshes){
     const inv=constraints(m).inv;
     hand=projectCapsules(m,shapes??[],inv,dt,null,true).witnesses.reduce((v,w)=>Math.max(v,w.depth),hand);
     for(const point of m.p){
       rigid=Math.max(rigid,m.material.thickness*.5-point.y);
       for(const shape of shapes??[]){if(shape.segment)continue;if(shape.bounds&&!shape.bounds.containsPoint(point))continue;
         const next=point.clone();if(shape.project(next,point))rigid=Math.max(rigid,next.distanceTo(point));}
     }
   }
 }finally{for(const [i,m] of meshes.entries())m.prev=previous[i];if(skin){skin.prev=saved;skin.sweepRevision={};}}
 const maximumM=Math.max(body,cloth,rigid,hand),accepted=Number.isFinite(maximumM)&&maximumM<=resolutionM;
 return {accepted,resolutionM,bodyM:body,clothM:cloth,rigidM:rigid,handM:hand,maximumM};
}
