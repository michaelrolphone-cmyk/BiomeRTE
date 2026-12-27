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
 const camera=new T.PerspectiveCamera(42,400/600,.03,30);
 camera.position.set(.64,1.05,1.7);camera.lookAt(.13,.94,.06);camera.updateMatrixWorld(true);
 const ray=new T.Raycaster(),candidate=[];
 body.root.traverseVisible(o=>{if(o.isMesh&&/^Arms(?:_ArmR)?$/.test(o.name))candidate.push(o)});
 expect(candidate.length>0,'No actual native exposed arms');
 let pick,arm,vertex;
 for(const o of candidate){
  const idx=o.geometry.index,a=o.geometry.attributes.position;
  for(let k=0;k<idx.count;k+=90){
   const ids=[idx.getX(k),idx.getX(k+1),idx.getX(k+2)];
   const point=ids.map(i=>o.localToWorld(o.getVertexPosition(i,new T.Vector3())))
      .reduce((x,y)=>x.add(y),new T.Vector3()).divideScalar(3);
   const projected=point.clone().project(camera);
   if(Math.abs(projected.x)>.8||Math.abs(projected.y)>.8||projected.z>1)continue;
   const cmd={id:'owner-dermis',phase:'start',x:projected.x,y:projected.y};
   // Require this actual arm as the nearest visible surface.
   const meshes=[];scene.traverseVisible(x=>{if(x.isMesh){if(x.isSkinnedMesh){x.boundingSphere=null;x.boundingBox=null;}meshes.push(x);}});
   ray.setFromCamera({x:cmd.x,y:cmd.y},camera);
   const front=ray.intersectObjects(meshes,false)[0];
   if(front?.object!==o)continue;
   if(body.dermis(cmd,camera,scene)){pick=cmd;arm=o;vertex=front.face.a;break;}
  }
  if(pick)break;
 }
 expect(pick,'Actual arm surface cannot be picked');
 const arr=arm.geometry.attributes.position.array,initial=arr.slice(),joints=body.posePoints(false);
 function displacements(before,after){let max=0;for(let k=0;k<before.length;k+=3)max=Math.max(max,Math.hypot(after[k]-before[k],after[k+1]-before[k+1],after[k+2]-before[k+2]));return max*1000;}
 body.dermis({...pick,phase:'move',y:pick.y+.18},camera,scene);
 await step(12);
 const pull=body.dermisEvidence(),pulled=arr.slice(),pullMesh=displacements(initial,pulled);
 expect(pull?.dermis.normalMm>.25,'Native pull did not move outer tissue: '+JSON.stringify(pull));
 body.dermis({...pick,phase:'move',y:pick.y-.18},camera,scene);
 await step(12);
 const push=body.dermisEvidence(),pressed=arr.slice(),pushMesh=displacements(pulled,pressed);
 expect(push?.dermis.normalMm<-.25,'Native push did not move outer tissue: '+JSON.stringify(push));
 expect(pullMesh>.1&&pushMesh>.1,'Actual visible mesh did not deform');
 body.dermis({...pick,phase:'end'},camera,scene);
 await step(30);
 const recovered=arr.slice(),recovery=displacements(initial,recovered);
 expect(recovery<Math.max(pullMesh,pushMesh)*.85,'Tissue did not recover: '+recovery);
 expect(!body.dermisEvidence(),'Owner grip persisted after release');
 const finalJoints=body.posePoints(false);
 const jointChange=Math.max(...Object.keys(joints).map(k=>Math.hypot(...joints[k].map((n,i)=>n-finalJoints[k][i]))))*1000;
 // The resident frame remains fixed aside from ordinary native micro-motion.
 expect(jointChange<3,'The actor moved rather than tissue: '+jointChange);

 const gains=[];
 for(const strength of [1,4]){
   const command={...pick,id:'gain-'+strength,phase:'start',strength};
   expect(body.dermis(command,camera,scene),'Could not pick tissue for multiplier test');
   body.dermis({...command,phase:'move',y:pick.y+0.003},camera,scene);
   await step(20);
   gains.push(body.dermisEvidence()?.dermis.normalMm);
   body.dermis({...command,phase:'end'},camera,scene);
   await step(50);
 }
 expect(gains[0]>.05&&gains[1]>gains[0]*1.4,'Native load multiplier failed: '+JSON.stringify(gains));
 // Obstruction at the real picked point cannot access hidden dermis.
 ray.setFromCamera({x:pick.x,y:pick.y},camera);
 const blocker=new T.Mesh(new T.SphereGeometry(.025,12,12),new T.MeshStandardMaterial({color:0x008000}));
 blocker.position.copy(ray.ray.at(.5,new T.Vector3()));scene.add(blocker);scene.updateMatrixWorld(true);
 expect(!body.dermis({...pick,id:'covered',phase:'start'},camera,scene),'Picked through a foreground object');
 scene.remove(blocker);
 const target=new T.WebGLRenderTarget(400,600,{depthBuffer:true});target.texture.colorSpace=T.SRGBColorSpace;
 const a=new Uint8Array(400*600*4),b=new Uint8Array(a.length),c=new Uint8Array(a.length);
 function draw(bytes,inspection){
  renderer.setRenderTarget(target);
  body.inspectDermis(inspection,()=>renderer.render(scene,camera));
  renderer.readRenderTargetPixels(target,0,0,400,600,bytes);
  renderer.setRenderTarget(null);
 }
 draw(a,false);draw(b,true);draw(c,false);
 let changed=0,restored=0;
 for(let i=0;i<a.length;i+=4){
  if(Math.abs(a[i]-b[i])+Math.abs(a[i+1]-b[i+1])+Math.abs(a[i+2]-b[i+2])>5)changed++;
  if(a[i]!==c[i]||a[i+1]!==c[i+1]||a[i+2]!==c[i+2])restored++;
 }
 expect(changed>500,'Skin contrast did not change live lit geometry: '+changed);
 expect(restored===0,'Normal inspection-off frame changed: '+restored);
 report({ok:true,gains,pull:pull.dermis,push:push.dermis,pullMesh,pushMesh,recovery,jointChange,changed,restored});
}
run().catch(e=>report({ok:false,error:String(e.stack||e)}));
