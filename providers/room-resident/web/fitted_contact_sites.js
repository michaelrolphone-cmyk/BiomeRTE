// Passive contact sampling changes the number of material/skin contact
// queries, never the authored garment or its final dense endpoint audit.
// Connected material islands keep different layers separate, even when
// their spatial cells overlap. Current physical cell membership owns cache.
const plans=new WeakMap();
function planFor(mesh,neighbors,spacing){
  const p=mesh.prev,n=p.length,cells=new Int32Array(3*n);
  for(let i=0;i<n;i++){
    const v=p[i];if(!Number.isFinite(v.x+v.y+v.z))throw RangeError('Invalid fitted support position');
    cells[3*i]=Math.floor(v.x/spacing);cells[3*i+1]=Math.floor(v.y/spacing);cells[3*i+2]=Math.floor(v.z/spacing);
  }
  const prior=plans.get(mesh);
  if(prior?.spacing===spacing&&prior.neighbors===neighbors&&prior.cells.length===cells.length&&cells.every((x,i)=>x===prior.cells[i]))return {...prior,reused:true};
  const seen=new Uint8Array(n),patches=[];
  const same=(i,j)=>cells[3*i]===cells[3*j]&&cells[3*i+1]===cells[3*j+1]&&cells[3*i+2]===cells[3*j+2];
  for(let i=0;i<n;i++){
    if(seen[i])continue;
    const patch=[i];seen[i]=1;
    for(let j=0;j<patch.length;j++)for(const k of neighbors[patch[j]])if(!seen[k]&&same(i,k)){seen[k]=1;patch.push(k);}
    patches.push(patch);
  }
  const row={neighbors,spacing,cells,patches};plans.set(mesh,row);return {...row,reused:false};
}
// Same physical-area cue radii and viewing cone used by protectedNodes.
// Attention refines real contact sites; it is not evidence of a contact.
function attended(p,{points=[],gaze}){
  for(const {kind,p:q} of points){
    const x=p.x-q[0],y=p.y-q[1],z=p.z-q[2],r=kind==='construction'?.09:kind==='touch'?.05:.04;
    if(x*x+y*y+z*z<=r*r)return true;
  }
  const d=gaze?.direction,g=gaze?.origin;
  if(d&&g){
    const x=p.x-g[0],y=p.y-g[1],z=p.z-g[2],r=x*d[0]+y*d[1]+z*d[2];
    if(r>0&&x*x+y*y+z*z-r*r<(.012+.055*r)**2)return true;
  }
  return false;
}
function cellAt(p,spacing){return [Math.floor(p.x/spacing),Math.floor(p.y/spacing),Math.floor(p.z/spacing)];}
function identity(mesh,spacing,row){
  return !!row&&row.id===mesh.id&&row.nodes===mesh.p.length&&row.faces===mesh.faces.length&&row.spacing===spacing;
}
function matchesCell(p,spacing,row){
  const cell=cellAt(p,spacing);return row[1]===cell[0]&&row[2]===cell[1]&&row[3]===cell[2];
}
// Actual failed body contact witnesses from the complete endpoint audit, not
// invented material pins. Mixed self/body audits identify body faces only
// when the caller explicitly retained the complete body example list.
export function fittedBodyWitnesses(meshes,audit,completeBodyExamples,out){
  if(!audit.body)return;
  if(!audit.self&&!audit.between){
    for(const m of meshes)for(const i of audit.materialSites?.get(m.id)??[])out.get(m)?.add(i);
  }else if(completeBodyExamples){
    for(const {a:[id,face]} of audit.examples.body){
      const m=meshes.find(x=>x.id===id);if(m)for(const i of m.faces[face])out.get(m)?.add(i);
    }
  }
}
// Store actual material addresses and their accepted cell membership. A
// previous refinement remains relevant only while its material cell is
// unchanged at the next accepted boundary; no timer or retry count.
export function fittedRefinementReceipt(mesh,spacing,prior,observed){
  const rows=new Map();
  if(identity(mesh,spacing,prior))for(const row of prior.sites??[]){
    const i=row[0];if(Number.isInteger(i)&&i>=0&&i<mesh.p.length&&matchesCell(mesh.p[i],spacing,row))rows.set(i,row);
  }
  for(const i of observed??[])if(Number.isInteger(i)&&i>=0&&i<mesh.p.length)rows.set(i,[i,...cellAt(mesh.p[i],spacing)]);
  return {id:mesh.id,nodes:mesh.p.length,faces:mesh.faces.length,spacing,sites:[...rows.values()].sort((a,b)=>a[0]-b[0])};
}
export function fittedContactSites(mesh,neighbors,priorSupport,spacing,attention={},refinement=null){
  if(!(spacing>0&&Number.isFinite(spacing)))throw RangeError('Invalid fitted support resolution');
  const plan=planFor(mesh,neighbors,spacing),p=mesh.prev,sites=new Set(),refined=new Set();let detailed=0,refinedNodes=0,refinedPatches=0,retainedSupportNodes=0;
  if(identity(mesh,spacing,refinement))for(const row of refinement.sites??[]){
    const i=row[0];if(Number.isInteger(i)&&i>=0&&i<p.length&&matchesCell(p[i],spacing,row))refined.add(i);
  }
  for(const patch of plan.patches){
    for(const i of patch)if(priorSupport.has(i))retainedSupportNodes++;
    if(patch.some(i=>refined.has(i))){
      for(const i of patch)sites.add(i);refinedPatches++;refinedNodes+=patch.length;continue;
    }
    // Prefer a previously measured supported node, never invent support
    // from a focus or nearest geometric point. The current kernel must
    // actually acquire contact at every selected site.
    let best=patch[0],x=0,y=0,z=0;
    for(const i of patch){x+=p[i].x;y+=p[i].y;z+=p[i].z;}
    x/=patch.length;y/=patch.length;z/=patch.length;
    const dist=i=>(p[i].x-x)**2+(p[i].y-y)**2+(p[i].z-z)**2;
    for(const i of patch){
      if((priorSupport.has(i)&&!priorSupport.has(best))||(priorSupport.has(i)===priorSupport.has(best)&&dist(i)<dist(best)))best=i;
      if(attended(p[i],attention)||attended(mesh.p[i],attention)){sites.add(i);detailed++;}
    }
    sites.add(best);
    // Retain every previously measured support site for current skin
    // remeasurement. A single representative cannot preserve spatially
    // varying body displacement on an already supported curved patch.
    // The contact kernel decides whether support still exists.
    for(const i of patch)if(priorSupport.has(i))sites.add(i);
  }
  return {sites,patches:plan.patches.length,selected:sites.size,total:p.length,detailed,reused:plan.reused,refinedNodes,refinedPatches,retainedWitnesses:refined.size,retainedSupportNodes};
}
export function isFittedContactFailure(error){
  return error?.fittedFallback===true||/Interactive endpoint outside measured contact resolution/.test(error?.message??'');
}
// The numerical integrator owns rollback before a failed attempt returns.
// Escalate only an actual failed approximate contact proposal to the same
// original fully sampled fitted solver, without advancing any clock twice.
export function* fittedContactTrial(useSparse,attempt,failed){
  if(useSparse){
    try{return yield* attempt(true);}
    catch(error){if(!isFittedContactFailure(error))throw error;failed(error);}
  }
  return yield* attempt(false);
}
