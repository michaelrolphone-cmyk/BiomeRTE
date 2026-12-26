// Reusable rigid tool surface contact: actual object trajectory plus native
// articulated pad/strand positions. No declared task completion or hair preset.
import * as T from 'three';
import catalog from './objects.json' with {type:'json'};
const unit=.0024;
const v=(...x)=>new T.Vector3(...x);
const finite=a=>Array.isArray(a)&&a.every(Number.isFinite);

export function toolFrame(state,sim,previous,physicalModelMatrix){
  const op=state.toolContact,grip=state.grip;
  if(!op||!grip?.contact||grip.id!==op.tool)return null;
  const def=catalog[op.tool],tool=def?.tool,patch=tool?.contact,pose=state.objects?.[op.tool];
  if(!patch||patch.kind!=='bristle'||patch.surface!=='hair'||!finite(pose)||pose.length<4)return null;
  const matrix=new T.Matrix4().compose(v(...pose.slice(0,3)),
    new T.Quaternion().setFromEuler(new T.Euler(pose[4]??0,pose[3],0,'YXZ')),v(1,1,1));
  const worldToLocal=matrix.clone().invert();
  const solverToWorld=(physicalModelMatrix??sim.root.matrixWorld).clone().multiply(new T.Matrix4().makeScale(unit,unit,unit));
  const worldToSolver=solverToWorld.clone().invert();
  const center=v(...patch.center).applyMatrix4(matrix);
  const normal=v(0,1,0).transformDirection(matrix);
  const handle=v(...tool.handle).applyMatrix4(matrix);
  // The native rigid body must still have opposing grip, and the actual
  // deformed rig's opposed fingertip pads must meet the handle.
  const side=grip.hands?.[0]?.side===1?'L':'R';
  const hand=sim.contact15?.hands?.[side];
  let gripError=null;
  if(hand?.thumb&&hand?.index){
    const thumb=hand.thumb.clone().applyMatrix4(solverToWorld);
    const index=hand.index.clone().applyMatrix4(solverToWorld);
    gripError=thumb.clone().lerp(index,.5).distanceTo(handle);
  }
  const gripVerified=Number.isFinite(gripError)&&gripError<=def.grip*.5+.025;
  const moved=previous?.tool===op.tool?center.clone().sub(previous.center):v();
  const drag=moved.clone().addScaledVector(normal,-moved.dot(normal));
  const origin=v().applyMatrix4(worldToSolver);
  const solverDrag=drag.clone().applyMatrix4(worldToSolver).sub(origin);
  return {tool:op.tool,center,patch,worldToLocal,solverToWorld,solverDrag,
          travel:drag.length(),gripError,gripVerified,contacts:0,guides:new Set(),displaced:0};
}

// Pull the guide only where its actual point intersects the bristle volume.
// Smooth penetration controls friction; native length/collider projections
// are applied after this contact, just as for the resident's fingers.
export function contactParticle(frame,guide,p,index){
  if(!frame?.gripVerified)return false;
  const local=v().fromArray(p,index).applyMatrix4(frame.solverToWorld).applyMatrix4(frame.worldToLocal)
      .sub(v(...frame.patch.center));
  const [rx,ry,rz]=frame.patch.halfExtent;
  const ellipse=(local.x/rx)**2+(local.z/rz)**2;
  if(ellipse>=1||Math.abs(local.y)>=ry)return false;
  const penetration=(1-Math.abs(local.y)/ry)*Math.sqrt(1-ellipse);
  const friction=frame.patch.friction*penetration;
  const pull=frame.solverDrag.clone().multiplyScalar(friction);
  p[index]+=pull.x;p[index+1]+=pull.y;p[index+2]+=pull.z;
  frame.contacts++;frame.guides.add(guide);
  return true;
}
