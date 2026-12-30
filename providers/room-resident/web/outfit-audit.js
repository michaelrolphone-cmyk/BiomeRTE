// Independent static surface audit in metres. Test every triangle pair whose
// boxes overlap, including neighbors and seams. A point or edge shared only
// at the boundaries is contact. An edge cutting the other face, a segment
// across both interiors, or a positive-area coplanar overlap is a crossing.
// This does not certify thickness, containment or the sweep between frames.

// Filter determinant signs in binary64. For near cancellation, integer(x)
// is the exact coefficient of 2^-1074 in the supplied double. The fallback
// only uses addition and multiplication, never a geometric tolerance.
const bits=new DataView(new ArrayBuffer(8));
const fraction=(1n<<52n)-1n;
function integer(x){
  bits.setFloat64(0,x);
  const u=bits.getBigUint64(0),e=(u>>52n)&2047n;
  const v=e?((u&fraction)|(1n<<52n))<<(e-1n):u&fraction;
  return x<0?-v:v;
}
const sign=x=>x>0?1:x<0?-1:0;
function turn(a,b,c,i,j){
  const p=(a[i]-c[i])*(b[j]-c[j]),q=(a[j]-c[j])*(b[i]-c[i]);
  if(Math.abs(p-q)>8*Number.EPSILON*(Math.abs(p)+Math.abs(q))+1e-300)return sign(p-q);
  if((a[i]===c[i]||b[j]===c[j])&&(a[j]===c[j]||b[i]===c[i]))return 0;
  const x=integer(c[i]),y=integer(c[j]);
  return sign((integer(a[i])-x)*(integer(b[j])-y)-(integer(a[j])-y)*(integer(b[i])-x));
}
// A shared power of two keeps the exact fallback compact when all
// coordinates can be represented with the same smaller denominator.
const compact=p=>Number.isInteger(p[0]*2**96)&&Number.isInteger(p[1]*2**96)&&Number.isInteger(p[2]*2**96);
const scaled=x=>BigInt(x*2**96);
function side(a,b,c,d){
  if(d===a||d===b||d===c||a===b||a===c||b===c)return 0;
  const x=a[0]-d[0],y=a[1]-d[1],z=a[2]-d[2],
        u=b[0]-d[0],v=b[1]-d[1],w=b[2]-d[2],
        l=c[0]-d[0],m=c[1]-d[1],n=c[2]-d[2];
  if((x===0&&u===0&&l===0)||(y===0&&v===0&&m===0)||(z===0&&w===0&&n===0))return 0;
  const p=v*n,q=w*m,r=w*l,s=u*n,t=u*m,h=v*l;
  const det=x*(p-q)+y*(r-s)+z*(t-h);
  const scale=Math.abs(x)*(Math.abs(p)+Math.abs(q))+Math.abs(y)*(Math.abs(r)+Math.abs(s))+
              Math.abs(z)*(Math.abs(t)+Math.abs(h));
  if(Math.abs(det)>32*Number.EPSILON*scale+1e-300)return sign(det);
  const exact=compact(a)&&compact(b)&&compact(c)&&compact(d)?scaled:integer;
  const diff=p=>[exact(p[0])-exact(d[0]),exact(p[1])-exact(d[1]),exact(p[2])-exact(d[2])];
  const [X,Y,Z]=diff(a),[U,V,W]=diff(b),[L,M,N]=diff(c);
  return sign(X*(V*N-W*M)+Y*(W*L-U*N)+Z*(U*M-V*L));
}
function projection([a,b,c]){
  for(let i=0;i<3;i++)if(turn(a,b,c,i,(i+1)%3))return i;
  return -1;
}
function separated(a,b,i,j){
  const orientation=turn(a[0],a[1],a[2],i,j);
  for(let k=0;k<3;k++){
    const p=a[k],q=a[(k+1)%3];
    if(turn(p,q,b[0],i,j)!==orientation&&turn(p,q,b[1],i,j)!==orientation&&
       turn(p,q,b[2],i,j)!==orientation)return true;
  }
  return false;
}
// p--q crosses the plane of triangle b. Test the three oriented wedges
// around the line, avoiding division by a near-zero plane distance.
function endpoint(p,q,b){
  const x=side(p,q,b[0],b[1]),y=side(p,q,b[1],b[2]),z=side(p,q,b[2],b[0]);
  if(Math.min(x,y,z)<0&&Math.max(x,y,z)>0)return 0;
  return x&&y&&z?2:1; // interior or boundary
}
function cut(a,b,dist){
  let score=0;
  for(let i=0;i<3;i++){
    const j=(i+1)%3;
    // Count a vertex on the other plane once, never once per incident edge.
    if(!dist[i])score+=endpoint(a[i],a[dist[j]?j:(i+2)%3],b);
    else if(dist[i]*dist[j]<0)score+=endpoint(a[i],a[j],b);
  }
  return score>=2;
}
function crossing(a,b,axis){
  const x=side(...b,a[0]),y=side(...b,a[1]),z=side(...b,a[2]);
  if(Math.abs(x+y+z)>=2)return false; // strictly apart or isolated tangency
  if(!x&&!y&&!z){
    const j=(axis+1)%3;
    return !separated(a,b,axis,j)&&!separated(b,a,axis,j);
  }
  const u=side(...a,b[0]),v=side(...a,b[1]),w=side(...a,b[2]);
  if(Math.abs(u+v+w)>=2)return false;
  // Both triangle cuts are boundary edges. Neither cuts the other face.
  if(x*y===0&&y*z===0&&z*x===0&&u*v===0&&v*w===0&&w*u===0)return false;
  // Two line intervals overlap in positive length iff one endpoint is
  // strictly inside the other interval, or both endpoints coincide.
  return cut(a,b,[x,y,z])||cut(b,a,[u,v,w]);
}

function box(t){
  const [a,b,c]=t;
  return [Math.min(a[0],b[0],c[0]),Math.min(a[1],b[1],c[1]),Math.min(a[2],b[2],c[2]),
          Math.max(a[0],b[0],c[0]),Math.max(a[1],b[1],c[1]),Math.max(a[2],b[2],c[2])];
}
function overlap(a,b){
  return a[0]<=b[3]&&a[1]<=b[4]&&a[2]<=b[5]&&a[3]>=b[0]&&a[4]>=b[1]&&a[5]>=b[2];
}
function tree(rows,depth=0){
  const bounds=rows[0].bounds.slice();
  for(const {bounds:q} of rows)for(let k=0;k<3;k++){
    bounds[k]=Math.min(bounds[k],q[k]);
    bounds[k+3]=Math.max(bounds[k+3],q[k+3]);
  }
  if(rows.length<=8)return {bounds,rows};
  let i=0;
  for(let j=1;j<3;j++)if(bounds[j+3]-bounds[j]>bounds[i+3]-bounds[i])i=j;
  const split=bounds[i+3]+bounds[i],left=[],right=[];
  for(const r of rows)(r.bounds[i]+r.bounds[i+3]<split?left:right).push(r);
  if(!left.length||!right.length||depth>=32){
    const mid=rows.length>>1;
    return {bounds,l:tree(rows.slice(0,mid),depth+1),r:tree(rows.slice(mid),depth+1)};
  }
  return {bounds,l:tree(left,depth+1),r:tree(right,depth+1)};
}
function valid(x){
  return x?.length===3&&Number.isFinite(x[0])&&Number.isFinite(x[1])&&Number.isFinite(x[2]);
}
function joined(a,b,seams){
  const on=(point,f)=>point.id===f.id&&point.binding?.f.every(i=>f.indices.includes(i));
  return seams.some(s=>s.boundaryJoin&&((on(s.a,a)&&on(s.b,b))||(on(s.a,b)&&on(s.b,a))));
}

export function auditOutfit(meshes,seams,triangles,{collectSites=false}={}){
  const result={body:0,self:0,between:0,examples:{body:[],self:[],between:[]},degenerateSkin:0};
  const faces=[];
  const sites=collectSites?new Map():null,materialFaces=collectSites?new Map():null;
  const record=f=>{if(!sites||f.skin)return;const ids=sites.get(f.id)??new Set();for(const i of f.indices)ids.add(i);sites.set(f.id,ids);
    const rows=materialFaces.get(f.id)??new Set();rows.add(f.index);materialFaces.set(f.id,rows);};
  if(sites){result.materialSites=sites;result.materialFaces=materialFaces;}
  for(const {id,p,faces:fs} of meshes){
    const vertices=p.map(point=>Array.isArray(point)?point:[point.x,point.y,point.z]);
    if(!vertices.every(valid))throw RangeError('Invalid garment coordinates in '+id);
    for(const [index,indices] of fs.entries()){
      const t=Array.from(indices,i=>vertices[i]);
      if(t.length!==3||!t.every(valid))throw RangeError('Invalid garment face '+id+' '+index);
      const axis=projection(t);
      if(axis<0){
        if(!sites)throw RangeError('Collapsed garment face '+id+' '+index);
        record({id,index,indices});continue;
      }
      faces.push({id,index,indices,t,axis,bounds:box(t),order:faces.length});
    }
  }
  if(!faces.length){if(sites?.size)return result;throw RangeError('No garment triangles to audit');}
  const root=tree(faces);
  function visit(node,b){
    if(!overlap(node.bounds,b.bounds))return;
    if(!node.rows){visit(node.l,b);visit(node.r,b);return;}
    for(const a of node.rows){
      if(a.order>=b.order||!overlap(a.bounds,b.bounds)||!crossing(a.t,b.t,a.axis))continue;
      const key=b.skin?'body':a.id===b.id?'self':'between';
      result[key]++;record(a);record(b);
      const out=result.examples[key];
      if(out.length<5)out.push({a:[a.id,a.index],b:[b.id,b.index],sewn:!b.skin&&joined(a,b,seams)});
    }
  }
  for(const f of faces)visit(root,f);
  for(const [index,t] of triangles.entries()){
    if(t.length!==3||!t.every(valid))throw RangeError('Invalid body triangle '+index);
    if(projection(t)<0){result.degenerateSkin++;continue;}
    visit(root,{id:'skin',index,t,bounds:box(t),skin:true,order:Infinity});
  }
  return result;
}


// Exact endpoint receipt for the same live material transaction. A
// constitutive/velocity update may not require a second geometric audit;
// any change of actual geometry or topology requires a fresh audit.
export function retainAuditEndpoint(meshes,audit){
  if(audit.body||audit.self||audit.between||audit.materialSites?.size)return null;
  return {audit,rows:meshes.map(m=>{
    const xyz=new Float64Array(m.p.length*3);
    for(let i=0;i<m.p.length;i++)m.p[i].toArray(xyz,i*3);
    const indices=new Float64Array(m.faces.length*3);
    for(let i=0;i<m.faces.length;i++){const f=m.faces[i];if(f.length!==3)return null;indices.set(f,i*3);}
    return {mesh:m,faces:m.faces,id:m.id,revision:m.revision,material:m.material,xyz,indices};
  })};
}
export function unchangedAuditEndpoint(receipt,meshes){
  if(!receipt||receipt.rows.length!==meshes.length)return false;
  for(let j=0;j<meshes.length;j++){
    const m=meshes[j],r=receipt.rows[j];
    if(!r||m!==r.mesh||m.faces!==r.faces||m.id!==r.id||m.revision!==r.revision||m.material!==r.material||
       m.p.length*3!==r.xyz.length||m.faces.length*3!==r.indices.length)return false;
    for(let i=0;i<m.faces.length;i++){
      const f=m.faces[i],k=i*3;
      if(f.length!==3||!Object.is(f[0],r.indices[k])||!Object.is(f[1],r.indices[k+1])||!Object.is(f[2],r.indices[k+2]))return false;
    }
    for(let i=0;i<m.p.length;i++){
      const p=m.p[i],k=i*3;
      if(!Object.is(p.x,r.xyz[k])||!Object.is(p.y,r.xyz[k+1])||!Object.is(p.z,r.xyz[k+2]))return false;
    }
  }
  return true;
}
