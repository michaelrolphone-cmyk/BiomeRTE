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
export function fittedContactSites(mesh,neighbors,priorSupport,spacing,attention={}){
  if(!(spacing>0&&Number.isFinite(spacing)))throw RangeError('Invalid fitted support resolution');
  const plan=planFor(mesh,neighbors,spacing),p=mesh.prev,sites=new Set();let detailed=0;
  for(const patch of plan.patches){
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
  }
  return {sites,patches:plan.patches.length,selected:sites.size,total:p.length,detailed,reused:plan.reused};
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
