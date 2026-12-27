export * from 'three';
import * as T from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {buildBody} from '../web/body.js';
const report=x=>fetch('/result',{method:'POST',body:JSON.stringify(x)});
function expect(ok,message){if(!ok)throw Error(message)}
async function run(){
 const renderer=new T.WebGLRenderer({antialias:false,alpha:false});
 renderer.setSize(400,600,false);renderer.outputColorSpace=T.SRGBColorSpace;
 const scene=new T.Scene();scene.background=new T.Color(0x35292a);
 scene.add(new T.HemisphereLight(0xffffff,0x51494a,1.4));
 const light=new T.DirectionalLight(0xfff7e8,2);light.position.set(-1,2,1);scene.add(light);
 const body=buildBody(scene);
 const buf=await(await fetch('/pack')).arrayBuffer();
 const pack=await new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
 const h=new DataView(pack),m=12+h.getUint32(0,true),p=m+h.getUint32(4,true);
 const url=URL.createObjectURL(new Blob([pack.slice(p)],{type:'text/javascript'})),kit=await import(url);URL.revokeObjectURL(url);
 const gltf=await new GLTFLoader().parseAsync(pack.slice(12,m),'');
 await body.loadPortrait(gltf,pack.slice(m,p),{...kit,surfaceFibres:null});
 const state={outfit:'Ivory',x:.13,z:.06,yaw:.3,progress:1,silk:true,action:'wait',posture:'standing',hair:'HairBraid',clock:3,paused:true};
 async function step(n){for(let i=0;i<n;i++){await body.updateAsync(state,3);body.root.updateMatrixWorld(true);}}
 await step(3);

 let face;body.root.traverseVisible(o=>{if(o.isMesh&&o.material?.name==='Silk face.png')face=o});expect(face,'Missing refined visible face');
 const arr=face.geometry.attributes.position.array;
 const camera=new T.PerspectiveCamera(38,400/600,.015,30);
 const center=new T.Box3().setFromObject(face).getCenter(new T.Vector3());
 camera.position.copy(center).add(new T.Vector3(.12,.01,.36));camera.lookAt(center);camera.updateMatrixWorld(true);
 const ray=new T.Raycaster();let pick,vertex,normal,point;
 const meshes=[];scene.traverseVisible(x=>{if(x.isMesh){if(x.isSkinnedMesh){x.boundingSphere=null;x.boundingBox=null;}meshes.push(x);}});
 // Choose exposed cheek triangles, not mouth/eyelid or another surface.
 for(let k=0;k<face.geometry.index.count;k+=33){
  const idx=face.geometry.index,ids=[idx.getX(k),idx.getX(k+1),idx.getX(k+2)];
  const local=ids.map(i=>face.getVertexPosition(i,new T.Vector3())).reduce((a,b)=>a.add(b),new T.Vector3()).divideScalar(3);
  if(Math.abs(local.x)<14||Math.abs(local.x)>25||local.y<599||local.y>620||local.z<12)continue;
  const world=face.localToWorld(local),projected=world.clone().project(camera);
  if(Math.abs(projected.x)>.8||Math.abs(projected.y)>.8||projected.z>1)continue;
  ray.setFromCamera({x:projected.x,y:projected.y},camera);
  const hit=ray.intersectObjects(meshes,false)[0];
  if(hit?.object!==face)continue;
  const cmd={id:'face-grip',phase:'start',x:projected.x,y:projected.y};
  if(body.dermis(cmd,camera,scene)){pick=cmd;vertex=hit.face.a;normal=hit.face.normal.clone().normalize();point=hit.point;break;}
 }
 expect(pick,'Exposed refined facial tissue is not mapped');
 const initial=arr.slice(),joints=body.posePoints(false);
 const scale=face.getWorldScale(new T.Vector3()).x*1000;
 const delta=(a,b)=>Math.hypot(...[0,1,2].map(d=>(b[3*vertex+d]-a[3*vertex+d])*scale));
 function maxDelta(a,b){let max=0;for(let i=0;i<a.length;i+=3)max=Math.max(max,Math.hypot((a[i]-b[i])*scale,(a[i+1]-b[i+1])*scale,(a[i+2]-b[i+2])*scale));return max;}

 body.dermis({...pick,phase:'end'},camera,scene);
 const strong={...pick,id:'pull-vector',phase:'start',strength:4,mode:'pull'};
 expect(body.dermis(strong,camera,scene),'Could not start directional pull');
 const cameraRight=new T.Vector3().setFromMatrixColumn(camera.matrixWorld,0).normalize(),cameraUp=new T.Vector3().setFromMatrixColumn(camera.matrixWorld,1).normalize();
 const actual=()=>face.localToWorld(face.getVertexPosition(vertex,new T.Vector3()));
 const atStart=actual();
 body.dermis({...strong,phase:'move',x:pick.x+0.24},camera,scene);
 await step(12);
 const horizontal=body.dermisEvidence(),rightMotion=actual().sub(atStart).dot(cameraRight)*1000;
 expect(horizontal?.dermis.dragXmm>.05,'Native rightward shear did not follow pointer: '+JSON.stringify(horizontal));
 expect(rightMotion>.05,'Visible picked skin did not follow rightward drag: '+rightMotion);
 body.dermis({...strong,phase:'move',y:pick.y+0.24},camera,scene);
 await step(12);
 const pull=body.dermisEvidence(),upMotion=actual().sub(atStart).dot(cameraUp)*1000,pulled=arr.slice();
 expect(pull?.dermis.dragYmm>.05,'Native upward shear did not follow pointer: '+JSON.stringify(pull));
 expect(upMotion>.05,'Visible picked skin did not follow upward drag: '+upMotion);
 expect(pull?.dermis.normalMm>.25,'Native pull did not create outward traction');
 body.dermis({...strong,phase:'end'},camera,scene);
 await step(65);
 const press={...pick,id:'push-vector',phase:'start',strength:4,mode:'push'};
 expect(body.dermis(press,camera,scene),'Could not start directional push');
 const pressStart=actual();
 body.dermis({...press,phase:'move',x:pick.x-0.24},camera,scene);
 await step(16);
 const push=body.dermisEvidence(),leftMotion=actual().sub(pressStart).dot(cameraRight)*1000,pressed=arr.slice();
 expect(push?.dermis.normalMm<-.25&&push.dermis.dragXmm<-.05,'Native push failed pressure+leftward drag: '+JSON.stringify(push));
 expect(leftMotion<-.05,'Visible picked skin did not follow leftward push: '+leftMotion);
 body.dermis({...press,phase:'end'},camera,scene);
 expect(delta(initial,pulled)>.15&&delta(pulled,pressed)>.35,'Refined skin did not deform');

 await step(100);
 const recovered=arr.slice(),dist=delta(initial,recovered);
 expect(dist<.25,'Elastic recovery failed: '+dist);
 expect(!body.dermisEvidence(),'Grip survived release');
 const finalJoints=body.posePoints(false);
 const jointChange=Math.max(...Object.keys(joints).map(k=>Math.hypot(...joints[k].map((n,i)=>n-finalJoints[k][i]))))*1000;
 expect(jointChange<3,'Head or actor moved under dermis load');
 // Confirm expression layer is still functional, and no residual owner
 // displacement survives returning to the original facial state.
 state.expression='Smile';state.expressionStrength=1;state.faceChannels={smileL:.8,smileR:.8};
 await step(3);
 const smile=arr.slice();expect(maxDelta(recovered,smile)>.25,'Expression deformation lost');
 state.expression='Rest';state.faceChannels={};
 await step(3);const neutral=arr.slice();
 expect(maxDelta(initial,neutral)<.25,'Rest face drifted after expression and owner load');

 const gains=[],visibleGains=[],pointerTravel=[];
 for(const strength of [1,4,100]){
   const command={...pick,id:'gain-'+strength,phase:'start',strength,mode:'pull'};
   expect(body.dermis(command,camera,scene),'Could not pick tissue for multiplier test');const before=actual();
   const viewHalf=-before.clone().applyMatrix4(camera.matrixWorldInverse).z*Math.tan(camera.fov*Math.PI/360)/camera.zoom;
   const dy=0.025/viewHalf;pointerTravel.push(dy*viewHalf*1000);
   body.dermis({...command,phase:'move',y:pick.y+dy},camera,scene);
   await step(15);
   const load=body.dermisEvidence()?.dermis;gains.push(load);visibleGains.push(actual().sub(before).dot(cameraUp)*1000);
   body.dermis({...command,phase:'end'},camera,scene);
   await step(45);
 }
 expect(visibleGains[0]>5&&visibleGains[1]>visibleGains[0]*1.15&&visibleGains[2]>visibleGains[1]*1.15,'Visible extended tissue multiplier failed: '+JSON.stringify({gains,visibleGains,pointerTravel}));
 // A foreground obstruction must reject the same visible face pick.
 ray.setFromCamera({x:pick.x,y:pick.y},camera);
 const blocker=new T.Mesh(new T.SphereGeometry(.015,12,12),new T.MeshStandardMaterial({color:0x008000}));
 blocker.position.copy(ray.ray.at(.10,new T.Vector3()));scene.add(blocker);scene.updateMatrixWorld(true);
 expect(!body.dermis({...pick,id:'covered',phase:'start'},camera,scene),'Picked through a foreground object');
 scene.remove(blocker);
 const target=new T.WebGLRenderTarget(400,600,{depthBuffer:true});target.texture.colorSpace=T.SRGBColorSpace;
 const a=new Uint8Array(400*600*4),b=new Uint8Array(a.length),c=new Uint8Array(a.length);
 function draw(bytes,inspection){
  renderer.setRenderTarget(target);body.inspectDermis(inspection,()=>renderer.render(scene,camera));
  renderer.readRenderTargetPixels(target,0,0,400,600,bytes);renderer.setRenderTarget(null);
 }
 const hide=[];
 scene.traverseVisible(o=>{if(o.isMesh&&o!==face&&o.parent!==face.parent){hide.push(o);o.visible=false;}});
 draw(a,false);draw(b,true);draw(c,false);
 hide.forEach(o=>o.visible=true);
 let changed=0,restored=0;
 for(let i=0;i<a.length;i+=4){
  if(Math.abs(a[i]-b[i])+Math.abs(a[i+1]-b[i+1])+Math.abs(a[i+2]-b[i+2])>5)changed++;
  if(a[i]!==c[i]||a[i+1]!==c[i+1]||a[i+2]!==c[i+2])restored++;
 }
 expect(changed===0&&restored===0,'Face shading changed under body-only contrast: '+changed+'/'+restored);
 report({ok:true,gains,visibleGains,pointerTravel,rightMotion,upMotion,leftMotion,pull:pull.dermis,push:push.dermis,visiblePull:delta(initial,pulled),visiblePush:delta(pulled,pressed),recovery:dist,restDrift:maxDelta(initial,neutral),expression:maxDelta(recovered,smile),jointChange,changed,restored});
}
run().catch(e=>report({ok:false,error:String(e.stack||e)}));
