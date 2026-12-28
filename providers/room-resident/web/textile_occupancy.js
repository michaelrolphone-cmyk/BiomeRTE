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
