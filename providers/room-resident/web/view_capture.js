import * as T from 'three';

const shaderVertex='varying vec2 uv0;void main(){uv0=uv;gl_Position=vec4(position.xy,0.0,1.0);}';
const shaderFragment=`
varying vec2 uv0;
uniform sampler2D depthMap;
uniform float nearPlane;
uniform float farPlane;
uniform vec2 projectionScale;
void main(){
  float z=texture2D(depthMap,uv0).x;
  float viewZ=nearPlane*farPlane/(farPlane-z*(farPlane-nearPlane));
  vec2 ray=(uv0*2.0-1.0)/projectionScale;
  float mm=floor(viewZ*sqrt(1.0+dot(ray,ray))*1000.0+0.5);
  if(z>=1.0||mm>=65535.0)mm=0.0;
  gl_FragColor=vec4(floor(mm/256.0)/255.0,mod(mm,256.0)/255.0,0.0,1.0);
}`;

function pixelsBlob(pixels,width,height,type){
  const canvas=document.createElement('canvas');canvas.width=width;canvas.height=height;
  const context=canvas.getContext('2d'),image=context.createImageData(width,height);
  for(let y=0;y<height;y++)image.data.set(pixels.subarray((height-y-1)*width*4,(height-y)*width*4),y*width*4);
  context.putImageData(image,0,0);
  return new Promise((resolve,reject)=>canvas.toBlob(x=>x?resolve(x):reject(Error('Could not encode capture')),type,.95));
}
export async function base64Blob(blob){
  return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onerror=reject;reader.onload=()=>resolve(reader.result.split(',')[1]);reader.readAsDataURL(blob)});
}

// One actual color/depth render from the same evaluated camera. Depth is
// read from the actual hardware depth texture, not estimated from RGB.
export async function captureViewBuffers(renderer,scene,camera,width,height,paint){
  const target=new T.WebGLRenderTarget(width,height,{depthBuffer:true,stencilBuffer:false});
  target.texture.colorSpace=renderer.outputColorSpace;target.depthTexture=new T.DepthTexture(width,height,T.UnsignedIntType);
  const packed=new T.WebGLRenderTarget(width,height,{depthBuffer:false,stencilBuffer:false});
  const mat=new T.ShaderMaterial({vertexShader:shaderVertex,fragmentShader:shaderFragment,toneMapped:false,depthTest:false,depthWrite:false,uniforms:{
    depthMap:{value:target.depthTexture},nearPlane:{value:camera.near},farPlane:{value:camera.far},projectionScale:{value:new T.Vector2(camera.projectionMatrix.elements[0],camera.projectionMatrix.elements[5])}}});
  const geometry=new T.PlaneGeometry(2,2),mesh=new T.Mesh(geometry,mat);
  const depthScene=new T.Scene();depthScene.add(mesh);
  const previous=renderer.getRenderTarget(),viewport=renderer.getViewport(new T.Vector4()),scissor=renderer.getScissor(new T.Vector4()),scissorTest=renderer.getScissorTest();
  const rgb=new Uint8Array(width*height*4),depth=new Uint8Array(width*height*4);
  try{
    renderer.setRenderTarget(target);renderer.setViewport(0,0,width,height);renderer.setScissorTest(false);renderer.clear();
    paint(()=>renderer.render(scene,camera));
    renderer.readRenderTargetPixels(target,0,0,width,height,rgb);
    renderer.setRenderTarget(packed);renderer.setViewport(0,0,width,height);renderer.clear();
    renderer.render(depthScene,new T.Camera());renderer.readRenderTargetPixels(packed,0,0,width,height,depth);
  }finally{
    renderer.setRenderTarget(previous);renderer.setViewport(viewport);renderer.setScissor(scissor);renderer.setScissorTest(scissorTest);
    target.dispose();target.depthTexture?.dispose();packed.dispose();mat.dispose();geometry.dispose();
  }
  const [jpeg,depthPng]=await Promise.all([pixelsBlob(rgb,width,height,'image/jpeg'),pixelsBlob(depth,width,height,'image/png')]);
  return {jpeg:await base64Blob(jpeg),depth:await base64Blob(depthPng)};
}

// Exact observer camera from the accepted source's immutable anatomical
// base. Owner orbit changes affect this camera only, not the body clock.
export function captureCameraFromSource(source,which,view,width,height){
  const bases=source?.cameraBases,base=bases?.[which];
  if(!base)throw Error('Accepted camera source unavailable');
  const aspect=width/height,c=new T.PerspectiveCamera(base.fov,aspect,base.near,base.far);
  if(which==='eyes'||which==='phone'){
    c.matrixAutoUpdate=false;c.matrix.fromArray(base.matrix);
    c.matrix.decompose(c.position,c.quaternion,c.scale);c.updateMatrixWorld(true);
  }else{
    const target=new T.Vector3(...base.target);
    c.position.fromArray(which==='room'?[-.67,2.88,Math.max(5.95,7.12/aspect)]:base.position);
    const delta=c.position.clone().sub(target),polar=new T.Spherical().setFromVector3(delta),clamp=T.MathUtils.clamp;
    polar.theta+=view.yaw||0;polar.phi=clamp(polar.phi-(view.pitch||0),base.minPolar,base.maxPolar);polar.makeSafe();
    polar.radius=clamp(Math.min(base.maxDistance,polar.radius)/(view.zoom||1),base.minDistance,base.maxDistance);
    c.position.copy(target).add(delta.setFromSpherical(polar));c.lookAt(target);c.updateMatrixWorld(true);
    if(view.panX||view.panY){
      const height=2*c.position.distanceTo(target)*Math.tan(T.MathUtils.degToRad(c.fov/2));
      const right=new T.Vector3().setFromMatrixColumn(c.matrixWorld,0),up=new T.Vector3().setFromMatrixColumn(c.matrixWorld,1);
      const offset=right.multiplyScalar((view.panX||0)*height*aspect).addScaledVector(up,(view.panY||0)*height);
      c.position.add(offset);target.add(offset);c.lookAt(target);c.updateMatrixWorld(true);
    }
  }
  const focus=Math.max(c.near,c.position.distanceTo(new T.Vector3(...bases.eyePosition)));
  return {matrix:c.matrixWorld.toArray(),fov:c.fov,near:c.near,far:c.far,aspect,focus};
}

// The owner camera alone cuts away actual foreground obstructions. Use
// measured anatomical landmarks and arbitrary articulated segment positions,
// not a single vertical line through a standing root. The same immutable
// visibility mask is used for owner pixels, depth and ray inventory.
export function observerCutawayMask(roomRoot,body,camera){
  roomRoot.updateWorldMatrix(true,true);body.root.updateWorldMatrix(true,true);
  camera.updateWorldMatrix(true,false);
  const eye=body.eyes.getWorldPosition(new T.Vector3()),base=body.root.getWorldPosition(new T.Vector3());
  const points=[eye,eye.clone().lerp(base,.35),eye.clone().lerp(base,.65)];
  const joints=Object.fromEntries(Object.entries(body.posePoints?.(false)??{}).filter(([name,v])=>
    /^(Pelvis|Spine[0-9]*|Chest|Neck|Head|Nose|Eye[LR]|UpperArm[LR]|Forearm[LR]|Hand[LR]|Thigh[LR]|Shin[LR]|Foot[LR]|Toe[LR])$/.test(name)&&Array.isArray(v)&&v.length===3&&v.every(Number.isFinite))
    .map(([name,v])=>[name,new T.Vector3(...v)]));
  points.push(...Object.values(joints));
  const pairs=[['Head','Neck'],['Neck','Spine'],['Spine','Pelvis'],['UpperArmL','UpperArmR'],['ThighL','ThighR']];
  for(const side of ['L','R'])pairs.push(['Neck','UpperArm'+side],['Spine','UpperArm'+side],['UpperArm'+side,'Forearm'+side],
    ['Forearm'+side,'Hand'+side],['Pelvis','Thigh'+side],['Thigh'+side,'Shin'+side],['Shin'+side,'Foot'+side],['Foot'+side,'Toe'+side]);
  for(const [a,b] of pairs)if(joints[a]&&joints[b])points.push(joints[a].clone().lerp(joints[b],.5));
  const fabric=o=>!!(o.userData.roomFabric||o.userData.workshop||o.userData.textileId);
  const protectedMesh=o=>{for(let p=o;p&&p!==roomRoot;p=p.parent)if(fabric(p))return true;return false;};
  const opaque=m=>m&&m.visible!==false&&(!m.transparent||m.opacity>=.3);
  const meshes=[];
  roomRoot.traverseVisible(o=>{
    if(o.isMesh&&!protectedMesh(o)&&(Array.isArray(o.material)?o.material:[o.material]).some(opaque))meshes.push(o);
  });
  function assembly(mesh){
    for(let p=mesh;p&&p!==roomRoot;p=p.parent){
      if(!p.userData.observerStructure&&!p.userData.roomObject)continue;
      // Do not remove the textile content alongside its obstructing rigid
      // support. Keep the actual contact/manipulation surface visible.
      let textile=false;p.traverse(o=>{if(fabric(o))textile=true;});
      return textile?mesh:p;
    }
    return mesh;
  }
  const hidden=new Set(),ray=new T.Raycaster(),origin=camera.getWorldPosition(new T.Vector3()),tested=[];
  for(const p of points){
    if(tested.some(v=>v.distanceToSquared(p)<1e-10))continue;
    tested.push(p);
    const clip=p.clone().project(camera);
    if(Math.abs(clip.x)>1||Math.abs(clip.y)>1||clip.z< -1||clip.z>1)continue;
    const direction=p.clone().sub(origin),distance=direction.length();
    if(distance<=camera.near)continue;
    ray.set(origin,direction.normalize());
    ray.near=camera.near;ray.far=distance-Math.max(1e-5,distance*1e-6);
    // Raycaster uses the same material sidedness as the draw. A double
    // sided solid surrounding the camera hits its outgoing face; an object
    // entirely before the near plane or behind the resident cannot hide.
    for(const hit of ray.intersectObjects(meshes,false)){
      const mat=Array.isArray(hit.object.material)?hit.object.material[hit.face?.materialIndex??0]:hit.object.material;
      if(opaque(mat))hidden.add(assembly(hit.object));
    }
  }
  return [...hidden].filter(o=>o.visible);
}
export function withObserverCutaway(mask,paint){
  const original=mask.map(o=>[o,o.visible]);
  for(const [o] of original)o.visible=false;
  try{return paint()}finally{for(const [o,visible] of original)o.visible=visible;}
}
export function observerCutaway(roomRoot,body,camera,paint){
  return withObserverCutaway(observerCutawayMask(roomRoot,body,camera),paint);
}
