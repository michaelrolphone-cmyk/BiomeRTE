// Replace only the drawing surface. The native garment object, parent,
// skeleton and skin attributes belong to the enrolled source and return
// intact when that surface is selected again.
export function mountSolvedGeometry(o,geometry){
  const fields=['geometry','getVertexPosition','isSkinnedMesh','boundingSphere','boundingBox'];
  const before=fields.map(key=>[key,Object.getOwnPropertyDescriptor(o,key)]);
  geometry.userData.solvedGarment=true;
  o.geometry=geometry;
  // SkinnedMesh.getVertexPosition still applies bone weights even after
  // isSkinnedMesh is cleared. The solver already wrote final local points.
  o.isSkinnedMesh=false;
  o.getVertexPosition=function(i,target){return target.fromBufferAttribute(this.geometry.attributes.position,i)};
  o.boundingSphere=o.boundingBox=null;
  return ()=>{
    for(const [key,d] of before)if(d)Object.defineProperty(o,key,d);else delete o[key];
  };
}
