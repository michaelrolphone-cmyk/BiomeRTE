import {Vector3} from 'three';
// Only the exact original sampled skin closure can enter the numerical
// device path; arbitrary or modified projectors keep their own behavior.
const registry=new WeakMap();
export function bindDeviceOccupancy(obstacle,barrier){
 if(typeof barrier.deviceOccupancy==='function')registry.set(obstacle,{barrier,project:obstacle.project,trial:obstacle.projectTrial,descriptor:barrier.deviceOccupancy,particle:barrier.projectParticle});
 return obstacle;
}
export function deviceOccupancy(obstacle){
 const entry=registry.get(obstacle);
 if(!entry||obstacle.project!==entry.project||obstacle.projectTrial!==entry.trial||entry.barrier.deviceOccupancy!==entry.descriptor||entry.barrier.projectParticle!==entry.particle)return null;
 const grid=entry.descriptor();if(!grid)return null;
 const {nx,ny,nz,scale,ox,oy,oz}=grid;
 return {id:obstacle.id,type:'occupancy',grid,
   bounds:[-ox/scale,-oy/scale,-oz/scale,(nx-1-ox)/scale,(ny-1-oy)/scale,(nz-1-oz)/scale]};
}

// Shared original sampled skin law. Both the enrolled renderer and the
// colocated worker use the same float operations and sweep lattice.
export function relativeOccupancyStart(arms,moving,from,to){
    if(!moving)return false;
    let best,score=Infinity;
    for(const a of arms){
      if(!a.active||from.x<a.x&&to.x<a.x||from.x>a.X&&to.x>a.X||
          from.y<a.y&&to.y<a.y||from.y>a.Y&&to.y>a.Y||
          from.z<a.z&&to.z<a.z||from.z>a.Z&&to.z>a.Z)continue;
      // A broad swept box also includes cloth the arm is moving away
      // from. Reject receding and tangential misses in the moving frame.
      const x=from.x-a.cx,y=from.y-a.cy,z=from.z-a.cz;
      const u=a.dx+from.x-to.x,v=a.dy+from.y-to.y,w=a.dz+from.z-to.z;
      const approach=x*u+y*v+z*w;
      if(approach<=0)continue;
      const t=Math.min(1,approach/(u*u+v*v+w*w));
      const d=(x-t*u)**2+(y-t*v)**2+(z-t*w)**2;
      if(d<a.r2&&d<score){best=a;score=d}
    }
    if(!best)return false;
    from.x+=best.dx;from.y+=best.dy;from.z+=best.dz;
    return true;
  }
export function sampleOccupancy(field,nx,ny,nz,slab,x,y,z){
    const i=Math.floor(x),j=Math.floor(y),k=Math.floor(z);
    if(i<0||i>=nx-1||j<0||j>=ny-1||k<0||k>=nz-1)return 0;
    const a=i+j*nx+k*slab,b=a+nx,c=a+slab,d=b+slab;
    const u=x-i,v=y-j,w=z-k;
    return (1-w)*((1-v)*((1-u)*field[a]+u*field[a+1])+v*((1-u)*field[b]+u*field[b+1]))+
      w*((1-v)*((1-u)*field[c]+u*field[c+1])+v*((1-u)*field[d]+u*field[d+1]));
  }
export function limitOccupancy(scale,unit,nx,ny,nz,ox,oy,oz,sample,point,invalid,from,to){
    const s=scale*unit;
    if(!(s>0))return;
    const n=Math.ceil(2*s*from.distanceTo(to));
    if(!Number.isSafeInteger(n))throw invalid('Skin sweep cannot resolve this displacement');
    let first=1,last=n;
    // Skin occupancy is identically zero outside this field. Clip long
    // sweeps to its slabs, retaining the original sample lattice and its
    // predecessor for first entry. A diverging trial must not scan metres
    // of empty space before it reaches the posed body.
    if(n>2*(nx+ny+nz)){
      for(let axis=0;axis<3;axis++){
        const offset=axis===0?ox:axis===1?oy:oz,extent=(axis===0?nx:axis===1?ny:nz)-1;
        const p=from.getComponent(axis)*s+offset,d=(to.getComponent(axis)-from.getComponent(axis))*s;
        if(!d){if(p<0||p>=extent)return;continue;}
        const a=(-p/d)*n,b=((extent-p)/d)*n;
        first=Math.max(first,Math.floor(Math.min(a,b))-1);
        last=Math.min(last,Math.ceil(Math.max(a,b))+1);
        if(first>last)return;
      }
    }
    for(let i=first;i<=last;i++){
      point.lerpVectors(from,to,i/n);
      if(sample(point.x*s+ox,point.y*s+oy,point.z*s+oz)<=.38)continue;
      to.lerpVectors(from,to,(i-1)/n);
      break;
    }
}
export function occupancyParticleProjector(get,relativeStart,sample,limit){
 const candidate=new Vector3(),from=new Vector3(),normal=new Vector3(),original=new Vector3(),intended=new Vector3();
  return (p,i,delta,prior,relative=false,armsOnly=false)=>{
    const {scale,unit,ox,oy,oz,moving}=get();
    const s=scale*unit,depth=v=>sample(v.x*s+ox,v.y*s+oy,v.z*s+oz);
    original.fromArray(p,i);candidate.copy(original).add(delta);intended.copy(candidate);from.fromArray(prior,i);normal.set(0,0,0);
    let arm=false;
    if(relative&&moving){
      from.multiplyScalar(unit);candidate.multiplyScalar(unit);
      arm=relativeStart(from,candidate);
      if(armsOnly&&!arm)return null;
      from.divideScalar(unit);candidate.copy(intended);
    }
    const entry=depth(from);
    if(arm&&entry>=.24&&entry<1.5)candidate.copy(from);
    else if(entry<.24&&from.distanceToSquared(candidate)>1e-6){
      // Analytic occupancy sweep in the same grid as the mesh oracle.
      limit(from,candidate);
    }
    let touched=candidate.distanceToSquared(intended)>1e-8;
    for(let j=0;j<16;j++){
      const d=depth(candidate);if(d<=.20)break;
      const x=candidate.x*s+ox,y=candidate.y*s+oy,z=candidate.z*s+oz,h=d>1?Math.min(d,3):.92;
      normal.set(sample(x-h,y,z)-sample(x+h,y,z),sample(x,y-h,z)-sample(x,y+h,z),sample(x,y,z-h)-sample(x,y,z+h));
      if(normal.lengthSq()<1e-8)break;
      candidate.addScaledVector(normal.normalize(),Math.min(2,(d-.12)*1.05)/s);touched=true;
    }
    if(!touched)return null;
    delta.copy(candidate.sub(original));
    return normal.lengthSq()>.5?normal:null;
  };
}
export function sampledSkinObstacle(barrier,unit){
 const p=new Float64Array(3),previous=new Float64Array(3),d=new Vector3();
 function project(q,old,relative=old!==q){
   for(let j=0;j<3;j++){p[j]=q.getComponent(j)/unit;previous[j]=old.getComponent(j)/unit;}
   d.set(0,0,0);
   barrier.projectParticle(p,0,d,previous,relative);
   if(!d.lengthSq())return false;
   q.addScaledVector(d,unit);
   return true;
 }
 const obstacle={id:"resident",project,projectTrial(q,old){return project(q,old,false);}};
 return bindDeviceOccupancy(obstacle,barrier);
}
export function encodeOccupancy(row){
 const g=row.grid,b=g.field;let raw='';
 for(let i=0;i<b.length;i+=8192)raw+=String.fromCharCode(...b.subarray(i,i+8192));
 return {id:row.id,type:'occupancy',grid:{...g,revision:undefined,field:btoa(raw)}};
}
export function restoreOccupancy(row){
 const g=row.grid??{}, {nx,ny,nz,scale,unit,ox,oy,oz}=g,slab=nx*ny;
 if(![nx,ny,nz].every(n=>Number.isSafeInteger(n)&&n>1)||!Number.isSafeInteger(slab*nz)||
    ![scale,unit,ox,oy,oz].every(Number.isFinite)||scale<=0||unit<=0||typeof g.field!=='string'||
    !Array.isArray(g.arms)||g.arms.some(a=>!Array.isArray(a)||a.length!==13||!a.every(Number.isFinite)))throw Error('Invalid sampled skin occupancy');
 const field=Uint8Array.from(atob(g.field),c=>c.charCodeAt(0));
 if(field.length!==slab*nz)throw Error('Incomplete sampled skin occupancy');
 const arms=g.arms.map(([dx,dy,dz,cx,cy,cz,r2,x,y,z,X,Y,Z])=>({active:true,dx,dy,dz,cx,cy,cz,r2,x,y,z,X,Y,Z}));
 const moving=!!arms.length,point=new Vector3(),sample=(x,y,z)=>sampleOccupancy(field,nx,ny,nz,slab,x,y,z);
 const relative=(from,to)=>relativeOccupancyStart(arms,moving,from,to);
 const limit=(from,to)=>limitOccupancy(scale,unit,nx,ny,nz,ox,oy,oz,sample,point,m=>new RangeError(m),from,to);
 const barrier={deviceOccupancy:()=>({...g,field,revision:row}),projectParticle:occupancyParticleProjector(()=>({scale,unit,ox,oy,oz,moving}),relative,sample,limit)};
 const obstacle=sampledSkinObstacle(barrier,unit);obstacle.id=row.id;return obstacle;
}
