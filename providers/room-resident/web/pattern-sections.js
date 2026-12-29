// Material patterns are drafted on the neutral rig, never re-cut from the
// current posture during animation. Coordinates are metres in the rig frame.
const turn=(a,b,c)=>(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
function hull(points){
  const half=xs=>{
    const out=[];
    for(const p of xs){
      while(out.length>1&&turn(out.at(-2),out.at(-1),p)<=0)out.pop();
      out.push(p);
    }
    out.pop();
    return out;
  };
  points.sort((a,b)=>a[0]-b[0]||a[1]-b[1]);
  return [...half(points),...half(points.reverse())];
}

// A taut tape bridges hollows. Intersect the triangles with the actual
// measurement plane, including both edges of each open contour.
export function tapeSection(points,y){
  const ring=hull(points);
  if(ring.length<3)throw RangeError('No closed cross section at '+y);
  const xs=ring.map(p=>p[0]),zs=ring.map(p=>p[1]);
  const rx=(Math.max(...xs)-Math.min(...xs))/2,rz=(Math.max(...zs)-Math.min(...zs))/2;
  let x=Math.min(...xs)+rx,z=Math.min(...zs)+rz;
  let circumference=0;
  const edges=ring.map(([a,b],i)=>{
    const [c,d]=ring[(i+1)%ring.length],l=Math.hypot(c-a,d-b);
    circumference+=l;
    const u=(d-b)/l,v=(a-c)/l;
    return [u,v,u*a+v*b];
  });
  if(edges.some(([u,v,k])=>u*x+v*z>=k)){
    x=xs.reduce((a,b)=>a+b)/xs.length;
    z=zs.reduce((a,b)=>a+b)/zs.length;
  }
  function point(angle,clearance=0){
    const dx=rx*Math.sin(angle),dz=rz*Math.cos(angle);
    let t=Infinity;
    for(const [u,v,k] of edges){
      const dot=u*dx+v*dz;
      if(dot>0)t=Math.min(t,(k+clearance-u*x-v*z)/dot);
    }
    if(!Number.isFinite(t)||t<=0)throw RangeError('Invalid material clearance');
    return [x+t*dx,y,z+t*dz];
  }
  return {x,z,rx,rz,point,circumference,ring};
}

export function bodyMeasurements(triangles,midline=0,obstacles=[]){
  // Bucket by Y once. A section query typically visits only one percent
  // of the enrolled surface. Retain every straddling face in that bucket.
  const bins=new Map(),cuts=new Map(),sections=new Map();
  const bin=y=>Math.floor(100*y);
  for(const f of triangles){
    const y=f.map(p=>bin(p[1])),last=Math.max(...y);
    for(let k=Math.min(...y);k<=last;k++){
      if(!bins.has(k))bins.set(k,[]);
      bins.get(k).push(f);
    }
  }
  function cut(y){
    if(cuts.has(y))return cuts.get(y);
    const samples=[];
    for(const f of bins.get(bin(y))??[]){
      for(let j=0;j<3;j++){
        const a=f[j],b=f[(j+1)%3];
        if((a[1]>y)===(b[1]>y))continue;
        const t=(y-a[1])/(b[1]-a[1]);
        samples.push([a[0]+t*(b[0]-a[0]),a[2]+t*(b[2]-a[2])]);
      }
    }
    cuts.set(y,samples);return samples;
  }
  function section(y,region){
    const key=region+':'+y;
    if(!sections.has(key)){
      let points=cut(y);
      if(region==='left'||region==='right'){
        const side=region==='left'?-1:1;
        points=points.filter(p=>side*(p[0]-midline)>=0);
      }else if(region!=='torso'&&region!=='hip')throw RangeError('Unknown tape location');
      sections.set(key,tapeSection(points.slice(),y));
    }
    return sections.get(key);
  }
  // Exact posed limb cross-section segments, independent from the torso
  // measuring tape. They constrain the initial air gap, not the flat cut.
  const obstaclesByY=new Map(),obstacleSlices=new Map();
  for(const f of obstacles){
    const lo=bin(Math.min(...f.map(v=>v[1]))),hi=bin(Math.max(...f.map(v=>v[1])));
    for(let k=lo;k<=hi;k++){if(!obstaclesByY.has(k))obstaclesByY.set(k,[]);obstaclesByY.get(k).push(f);}
  }
  function obstacleSlice(y){
    if(obstacleSlices.has(y))return obstacleSlices.get(y);
    const out=[];
    for(const f of obstaclesByY.get(bin(y))??[]){
      const points=[];
      for(let j=0;j<3;j++){const a=f[j],b=f[(j+1)%3];if((a[1]>y)===(b[1]>y))continue;
        const t=(y-a[1])/(b[1]-a[1]);points.push([a[0]+t*(b[0]-a[0]),a[2]+t*(b[2]-a[2])]);}
      if(points.length===2)out.push(points);
    }
    obstacleSlices.set(y,out);return out;
  }
  function dressingPoint(p,thickness){
    if(!obstacles.length)return p;
    const sec=section(p[1],'torso'),dx=p[0]-sec.x,dz=p[2]-sec.z,r=Math.hypot(dx,dz);
    if(!r)return p;
    const u=dx/r,v=dz/r,theta=Math.atan2(dx/sec.rx,dz/sec.rz);
    const core=sec.point(theta,0),lower=Math.hypot(core[0]-sec.x,core[2]-sec.z);
    let limit=r;
    for(const [a,b] of obstacleSlice(p[1])){
      const x=a[0]-sec.x,z=a[1]-sec.z,e=b[0]-a[0],f=b[1]-a[1],det=u*f-v*e;
      if(Math.abs(det)<=Number.EPSILON*Math.hypot(e,f))continue;
      const t=(x*f-z*e)/det,s=(x*v-z*u)/det;
      if(s<0||s>1||t<=lower)continue;
      // One material thickness from the measured limb boundary leaves
      // the half-thickness contact margin plus loft interpolation room.
      const normal=Math.abs(det)/Math.hypot(e,f),safe=t-thickness/normal;
      if(safe<limit)limit=safe;
    }
    if(limit===r)return p;
    // A feasible radial gap is required; do not shrink the body's mesh,
    // change the cut's rest metric, or conceal an impossible contact.
    if(limit<lower+thickness/2)return p;
    return [sec.x+limit*u,p[1],sec.z+limit*v];
  }
  return {triangles,section,dressingPoint};
}

export function surfaceTriangles(surface,{coreOnly=false,armsOnly=false}={}){
  const points=surface.p.map(v=>v.toArray());
  if(!coreOnly&&!armsOnly)return surface.faces.map(f=>f.map(i=>points[i]));
  const triangles=[];
  for(const {it,ix,off} of surface.skinTopology){
    if(armsOnly?!/^(Arms|Hand|Finger)/i.test(it.k):/^(Arms|Hand|Finger|Head|Face|Eye|Hair)/i.test(it.k))continue;
    for(let i=0;i<ix.length;i+=3)
      triangles.push([0,1,2].map(j=>points[surface.global.get(off+ix[i+j])]));
  }
  return triangles;
}


// Length grading for bifurcated articles is measured from the fixed authored
// crotch/rise to each opening. It must not grade the waistband or pelvis.
// The construction owns the actual turnback allowance; no global scale cap.
export function gradeBifurcatedInseam({rise,hem,scale,turnback=0}){
  if(![rise,hem,scale,turnback].every(Number.isFinite)||rise<=hem||scale<=0||turnback<0)
    throw RangeError('Invalid bifurcated pattern inseam grade');
  const inseam=(rise-hem)*scale;
  if(!(inseam>turnback))
    throw RangeError('Requested inseam '+(inseam*1000).toFixed(2)+' mm cannot enclose the '+(turnback*1000).toFixed(2)+' mm turned hem construction');
  return {rise,hem:scale===1?hem:rise-inseam,inseam};
}
