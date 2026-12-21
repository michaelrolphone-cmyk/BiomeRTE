import {Euler, MathUtils, Quaternion, Vector3} from 'three';

const front=new Vector3(0,.067,.0052);
const rear=new Vector3(-.023,.057,-.008);
const portraitFov=76;
const eyeLine=Math.atan(.30*Math.tan(MathUtils.degToRad(portraitFov/2)));

// Turn the handset in her hand. Account for the height of the front lens
// above her grip, so a change of wrist pitch moves the lens as well.
export function selfieAim(center,eyes){
  const d=eyes.clone().sub(center);
  const offset=front.y*Math.cos(eyeLine)-front.z*Math.sin(eyeLine);
  const pitch=eyeLine+Math.asin(offset/Math.max(d.length(),.10))-Math.atan2(d.y,Math.hypot(d.x,d.z));
  return new Quaternion().setFromEuler(new Euler(pitch,Math.atan2(d.x,d.z),0,'YXZ'));
}

function rearFocus(origin,direction,eyes){
  // The lens must focus beyond the glass, at her virtual image. Check the
  // central ray against each actual mirror aperture before reflecting.
  if(direction.x>0){
    const t=(2.90-origin.x)/direction.x;
    const z=origin.z+t*direction.z-.48,y=origin.y+t*direction.y-.065;
    if(t>0 && y>=0 && Math.hypot(z,Math.max(0,y-1.59))<=.51){
      eyes.x=5.80-eyes.x;
      return eyes.sub(origin).dot(direction);
    }
  }
  if(direction.z<0){
    const t=(-2.335-origin.z)/direction.z;
    if(t>0 && Math.hypot(origin.x+t*direction.x-.15,origin.y+t*direction.y-1.432)<=.465){
      eyes.z=-4.67-eyes.z;
      return eyes.sub(origin).dot(direction);
    }
  }
  return 2.5;
}

// Both preview and final photography use the same physical lenses. No
// mirroring of the image or independent orbit adjustments in the final.
export function setLens(camera,body,state){
  const selfie=state.lens==='front'||(!state.lens&&state.ringLight?.mounted);
  if(camera.parent!==body.phone)body.phone.add(camera);
  camera.position.copy(selfie?front:rear);
  camera.rotation.set(0,selfie?Math.PI:0,0);
  camera.aspect=9/16;
  camera.fov=selfie?portraitFov:83;
  camera.near=.012;
  camera.far=35;
  camera.updateProjectionMatrix();
  camera.updateWorldMatrix(true,false);
  const origin=camera.getWorldPosition(new Vector3());
  const direction=camera.getWorldDirection(new Vector3());
  const eyes=body.eyes.localToWorld(new Vector3(0,0,body.eyes.userData.eyeRelief??0));
  camera.focus=Math.max(.10,selfie?eyes.sub(origin).dot(direction):rearFocus(origin,direction,eyes));
  return camera.focus;
}
