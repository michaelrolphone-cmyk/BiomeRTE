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

export function bodyMeasurements(triangles,midline=0){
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
  return {triangles,section};
}

export function surfaceTriangles(surface,{coreOnly=false}={}){
  const points=surface.p.map(v=>v.toArray());
  if(!coreOnly)return surface.faces.map(f=>f.map(i=>points[i]));
  const triangles=[];
  for(const {it,ix,off} of surface.skinTopology){
    if(/^(Arms|Hand|Finger|Head|Face|Eye|Hair)/i.test(it.k))continue;
    for(let i=0;i<ix.length;i+=3)
      triangles.push([0,1,2].map(j=>points[surface.global.get(off+ix[i+j])]));
  }
  return triangles;
}
