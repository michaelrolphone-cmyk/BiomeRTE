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
  const mode=requests.get(owner)||p.mode==='full'?'full':p.mode==='legacy'?'legacy':'adaptive';
  const spacingM=Number.isFinite(p.spacingM)&&p.spacingM>0?p.spacingM:.06;
  return {mode,spacingM};
}
export function inspectPhysicalLOD(owner){
  return structuredClone(diagnostics.get(owner)??null);
}
export function recordLOD(owner,report,articles){
  const rows=articles.map(a=>({id:a.m.id,physicalFaces:a.m.faces.length,visualFaces:a.dense.faces.length,
    protectedNodes:a.lod?.required.size??0,physicalNodes:a.m.p.length,visualNodes:a.dense.p.length}));
  report.resolution=rows;
  diagnostics.set(owner,{...report.lod,articles:rows,accepted:report.accepted,elapsedMs:report.elapsedMs,
    full:rows.every(r=>r.visualFaces===r.physicalFaces),changes:report.adaptive.map(({id,reason,faces})=>({id,reason,faces}))});
}

function adjacency(m){
  let cached=topology.get(m.faces);
  if(cached)return cached;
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
  for(const {a,b,right} of edges.values())if(right===undefined){boundary.add(a);boundary.add(b);}
  cached={edges:[...edges.values()],ring,boundary};
  topology.set(m.faces,cached);return cached;
}
export function expandPatch(m,ids){
  const {ring}=adjacency(m),out=new Set(ids);
  for(const i of ids)for(const j of ring[i]??[])out.add(j);
  return out;
}
// Contact and geometric error are mandatory even if gaze points elsewhere.
// Fold sag and relative displacement use actual cloth thickness as a scale.
export function protectedNodes(m,attention={},extra=[]){
  const {edges,boundary}=adjacency(m),out=new Set(extra);
  for(const nodes of Object.values(m.contactNodes??{}))for(const i of nodes)out.add(i);
  for(const i of boundary)out.add(i);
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
      if(x*x+y*y+z*z<=radius*radius){out.add(i);break;}
    }
    if(d&&g){
      const x=p.x-g[0],y=p.y-g[1],z=p.z-g[2],r=x*d[0]+y*d[1]+z*d[2];
      if(r>0&&x*x+y*y+z*z-r*r<(.012+.055*r)**2)out.add(i);
    }
  }
  for(const {a,b,left,right,rest} of edges){
    if(right===undefined)continue;
    const i=3*left,j=3*right,p=m.p[a],q=m.p[b],old=m.prev?.[a],prev=m.prev?.[b];
    const dot=normals[i]*normals[j]+normals[i+1]*normals[j+1]+normals[i+2]*normals[j+2];
    const x=p.x-q.x,y=p.y-q.y,z=p.z-q.z;
    const moving=old&&prev&&((x-old.x+prev.x)**2+(y-old.y+prev.y)**2+(z-old.z+prev.z)**2)>t*t;
    const stretched=rest&&Math.abs(Math.sqrt(x*x+y*y+z*z)-rest)>t*.5;
    if(stretched||moving||(1-dot)*(x*x+y*y+z*z)>2*t*t){out.add(a);out.add(b);}
  }
  return out;
}
