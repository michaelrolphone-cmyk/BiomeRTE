export * from 'three';
import * as T from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {buildBody} from '../web/body.js';
import {buildBedroom} from '../web/bedroom.js';
import {observerCutaway} from '../web/room_fabric.js';
import {modelNodes,readPose,posePlayer,prepareObserverMaterials} from '../web/observer_scene.js';
const report=x=>fetch('/result',{method:'POST',body:JSON.stringify(x)});
function expect(condition,msg){if(!condition)throw Error(msg)}
async function run(){
 const renderer=new T.WebGLRenderer({antialias:true,alpha:false});renderer.setSize(720,1280,false);renderer.outputColorSpace=T.SRGBColorSpace;document.body.append(renderer.domElement);
 const buf=await (await fetch('/pack')).arrayBuffer(),stream=new Blob([buf]).stream().pipeThrough(new DecompressionStream('gzip'));
 const pack=await new Response(stream).arrayBuffer(),h=new DataView(pack),m=12+h.getUint32(0,true),p=m+h.getUint32(4,true);
 const url=URL.createObjectURL(new Blob([pack.slice(p)],{type:'text/javascript'})),kit=await import(url);URL.revokeObjectURL(url);
 const state={outfit:'Ivory',x:.13,z:.06,yaw:.3,progress:1,silk:true,action:'wait',posture:'standing',hair:'HairBraid',clock:3};
 async function actor(full){
  const scene=new T.Scene();scene.background=new T.Color(0x35292a);
  const room=buildBedroom(scene,renderer),body=buildBody(scene);
  const gltf=await new GLTFLoader().parseAsync(pack.slice(12,m),'');
  await body.loadPortrait(gltf,pack.slice(m,p),full?kit:{...kit,surfaceFibres:null});
  room.usePrivateWardrobe('Portrait');prepareObserverMaterials(body.root,renderer,new T.PerspectiveCamera(39,9/16,.03,65),scene);return{scene,room,body};
 }
 const a=await actor(false),b=await actor(true);
 await a.body.updateAsync(state,3);a.room.update(state,3,a.body.fabricBody,true);
 a.body.root.updateMatrixWorld(true);
 const source=modelNodes(a.body.root),dest=modelNodes(b.body.root),frame=structuredClone({...readPose(source),identity:'orbit'});
 expect(source.length===dest.length,'topology differs');
 const faceA=a.body.root.getObjectByName('Expression'),faceB=b.body.root.getObjectByName('Expression');
 expect(faceA&&!faceA.matrixAutoUpdate&&faceB,'actual browser face absent');
 const skin=(root)=>{let found;root.traverse(o=>{if(o.material?.name==='Silk face.png')found=o});return found};
 const skinA=skin(faceA),skinB=skin(faceB);
 expect(skinA&&skinB,'refined face skin missing');
 function configure(actor){actor.room.update(state,3,null,false);actor.body.root.updateMatrixWorld(true);actor.body.refreshPresentation()}
 function same(a,b){return a.every((v,i)=>Math.abs(v-b[i])<1e-9)}
 const player=posePlayer(b.body.root,()=>b.body.refreshPresentation());
 const target=new T.WebGLRenderTarget(720,1280,{depthBuffer:true});target.texture.colorSpace=T.SRGBColorSpace;
 const full=new Uint8Array(720*1280*4),masked=new Uint8Array(full.length);
 function measure(actor,camera,items){
  renderer.setRenderTarget(target);renderer.setViewport(0,0,720,1280);
  const paint=()=>renderer.render(actor.scene,camera);
  observerCutaway(actor.room.root,actor.body,camera,paint);
  renderer.readRenderTargetPixels(target,0,0,720,1280,full);
  const changed=items.filter(o=>o.visible);for(const o of changed)o.visible=false;
  try{observerCutaway(actor.room.root,actor.body,camera,paint);renderer.readRenderTargetPixels(target,0,0,720,1280,masked)}
  finally{for(const o of changed)o.visible=true;renderer.setRenderTarget(null);}
  let n=0;const R=[],G=[],B=[];
  for(let i=0;i<full.length;i+=4)if(Math.abs(full[i]-masked[i])+Math.abs(full[i+1]-masked[i+1])+Math.abs(full[i+2]-masked[i+2])>12){
   n++;R.push(full[i]);G.push(full[i+1]);B.push(full[i+2]);
  }
  const med=a=>a.length?a.sort((x,y)=>x-y)[a.length>>1]:null;
  return {pixels:n,median:[med(R),med(G),med(B)]};
 }
 function camera(actor,lens,yaw,pitch){
  const aspect=9/16,c=new T.PerspectiveCamera(lens==='follow'?39:43,aspect,.03,65),at=new T.Vector3(0,1.08,-.25);
  if(lens==='follow'){actor.body.eyes.getWorldPosition(at);at.y-=.43;c.position.set(Math.sin(state.yaw),.13,Math.cos(state.yaw)).multiplyScalar(2.2).add(at)}
  else c.position.set(-.67,2.88,Math.max(5.95,7.12/aspect));
  const orb=new T.Spherical().setFromVector3(c.position.sub(at));orb.theta+=yaw;orb.phi=T.MathUtils.clamp(orb.phi-pitch,.012,Math.PI-.012);
  orb.radius=T.MathUtils.clamp(Math.min(lens==='follow'?5:11,orb.radius)/(lens==='room'?1.7:1),lens==='follow'?.52:1.5,lens==='follow'?5:11);
  c.position.setFromSpherical(orb).add(at);c.lookAt(at);c.updateMatrixWorld(true);return c;
 }
 function hairs(actor){const list=[];actor.body.root.traverse(o=>{if(o.geometry?.attributes.roomHairPigment)list.push(o)});expect(list.length>0,'calibrated hair geometry absent');return list}
 const hairA=hairs(a),hairB=hairs(b);const fibreB=b.body.root.getObjectByName('Portrait hair detail');
 const poses=[['room',0,0],['room',.7,.18],['room',-.7,-.15],['follow',0,0],['follow',.7,.2],['follow',-.8,-.25]];
 const rows=[];
 function sample(actor,skin,hs,lens,yaw,pitch){
  const c=camera(actor,lens,yaw,pitch);
  return {face:measure(actor,c,[skin]),hair:measure(actor,c,hs)};
 }
 configure(a);
 for(const [lens,yaw,pitch] of poses)rows.push({lens,yaw,pitch,source:sample(a,skinA,hairA,lens,yaw,pitch)});
 // Reproduce exactly how the old packet omitted matrix-driven nodes.
 const broken=structuredClone(frame);delete broken.manual;
 player.accept(broken,1000);player.present(1000);configure(b);
 const lost=faceB.matrix.elements.slice();
 expect(!same(faceA.matrix.elements,lost),'old packet unexpectedly preserved face');
 if(fibreB)fibreB.visible=false;
 for(const row of rows)row.broken=sample(b,skinB,hairB,row.lens,row.yaw,row.pitch);
 player.accept({...frame,immediate:true},2000);player.present(2000);configure(b);
 expect(same(faceA.matrix.elements,faceB.matrix.elements),'manual face transform not exact');
 const worldDiff=Math.max(...faceA.matrixWorld.elements.map((v,i)=>Math.abs(v-faceB.matrixWorld.elements[i])));expect(worldDiff<1e-6,'world face transform difference '+worldDiff);
 if(fibreB)fibreB.visible=false;
 for(const row of rows)row.corrected=sample(b,skinB,hairB,row.lens,row.yaw,row.pitch);
 const visible=rows.filter(r=>r.source.face.pixels>10);
 expect(visible.length>=3,'source views did not expose facial skin');
 expect(visible.every(r=>r.corrected.face.pixels>=r.source.face.pixels*.8),'face visibility not restored: '+JSON.stringify(rows));
 expect(visible.some(r=>r.broken.face.pixels<r.source.face.pixels*.1),'did not reproduce missing face');
 // Identical calibrated ribbon pigment/material and orientation should preserve optics.
 expect(rows.filter(r=>r.source.hair.pixels>20).every(r=>r.corrected.hair.pixels>0&&r.corrected.hair.median.every((v,i)=>Math.abs(v-r.source.hair.median[i])<20)),'hair optics differ: '+JSON.stringify(rows));
 if(fibreB)fibreB.visible=true;
 const fullHair=measure(b,camera(b,'follow',0,0),[...hairB,...(fibreB?.children||[])]);
 await report({ok:true,worldDiff,manual:frame.manual.length,sourceMatrix:faceA.matrix.elements,brokenMatrix:lost,correctedMatrix:faceB.matrix.elements,sourceHairMeshes:hairA.length,correctedHairMeshes:hairB.length,fullHair,rows});
}
setTimeout(()=>run().catch(e=>report({error:String(e),stack:e.stack})),0);
