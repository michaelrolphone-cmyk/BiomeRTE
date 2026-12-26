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
 const source=modelNodes(a.body.root),dest=modelNodes(b.body.root);
 expect(source.length===dest.length,'topology differs');
 const faceA=a.body.root.getObjectByName('Expression'),faceB=b.body.root.getObjectByName('Expression');
 const eyes=root=>root.children.filter(o=>/globe/i.test(o.name));
 const globesA=eyes(faceA),globesB=eyes(faceB);
 expect(globesA.length===2&&globesB.length===2,'native globe meshes not matched '+JSON.stringify(faceA.children.map(o=>o.name)));
 expect(globesA.every(o=>!o.material.map&&o.material.vertexColors),'globe texture provenance unexpected');
 const player=posePlayer(b.body.root,()=>b.body.refreshPresentation());
 function configure(actor,current){actor.room.update(current,current.clock,null,false);actor.body.root.updateMatrixWorld(true);actor.body.refreshPresentation()}
 function same(a,b){return JSON.stringify(a)===JSON.stringify(b)}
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
 function camera(actor,yaw,pitch){
  const c=new T.PerspectiveCamera(39,9/16,.03,65),at=actor.body.eyes.getWorldPosition(new T.Vector3());
  const orbit=new T.Spherical(.66,Math.PI/2-pitch,state.yaw+yaw);
  c.position.setFromSpherical(orbit).add(at);c.lookAt(at);c.updateMatrixWorld(true);return c;
 }
 const poses=[
  {name:'forward',channels:{gazeX:0,gazeY:0},yaw:0,pitch:0},
  {name:'look left',channels:{gazeX:-.75,gazeY:.2},yaw:.2,pitch:.04},
  {name:'look right/up',channels:{gazeX:.65,gazeY:.55},yaw:-.25,pitch:.06},
  {name:'blink',channels:{blinkL:1,blinkR:1},yaw:0,pitch:0},
  {name:'wink',channels:{blinkR:1,blinkL:.1,gazeX:.35},yaw:.1,pitch:-.06}
 ];
 const sample=(actor,globes,pose)=>globes.map(o=>measure(actor,camera(actor,pose.yaw,pose.pitch),[o]));
 const frames=[],rows=[];
 configure(a,state);
 for(let i=0;i<poses.length;i++){
  const pose=poses[i],current={...state,clock:3+i*.14,faceChannels:pose.channels};
  await a.body.updateAsync(current,current.clock);a.room.update(current,current.clock,a.body.fabricBody,true);configure(a,current);
  const packet=structuredClone({...readPose(source),identity:'eye'});
  const optics=globesA.map(o=>packet.shapes.find(v=>source[v.i]===o)?.uniforms);
  expect(optics.every(v=>v?.up24?.length===18&&v?.lo24?.length===18&&v?.eye24?.length===9),'native shader inputs missing '+JSON.stringify(optics));
  expect(optics.every(v=>v.up24.some(x=>x!==0)&&v.lo24.some(x=>x!==0)),'native contours zero');
  frames.push({packet,current,optics});rows.push({name:pose.name,source:sample(a,globesA,pose)});
  const legacy=structuredClone(packet);for(const s of legacy.shapes)delete s.uniforms;
  player.accept({...legacy,immediate:true},1000+i*100);player.present(1000+i*100);configure(b,current);
  rows[i].broken=sample(b,globesB,pose);
 }
 expect(!same(frames[0].optics[0].eye24,frames[1].optics[0].eye24),'gaze input never changed');
 expect(!same(frames[0].optics[0].up24,frames[3].optics[0].up24),'blink contour never changed');
 for(let i=0;i<poses.length;i++){
  const {packet,current,optics}=frames[i];
  player.accept({...packet,immediate:true},2000+i*100);player.present(2000+i*100);configure(b,current);
  const actual=readPose(dest),restored=globesB.map(o=>actual.shapes.find(v=>dest[v.i]===o)?.uniforms);
  expect(optics.every((v,j)=>['up24','lo24','eye24'].every(k=>same(v[k],restored[j][k]))),'restored shader input differs');
  rows[i].corrected=sample(b,globesB,poses[i]);
 }
 const visible=rows.slice(0,3).flatMap(r=>r.source.map((s,i)=>({s,b:r.broken[i],c:r.corrected[i]}))).filter(x=>x.s.pixels>12);
 expect(visible.length>=4,'not enough visible native eyes '+JSON.stringify(rows));
 const error=(a,b)=>a.reduce((n,x,i)=>n+Math.abs(x-b[i]),0);
 expect(visible.some(({s,b})=>error(s.median,b.median)>15),'old black eye did not reproduce '+JSON.stringify(rows));
 expect(visible.every(({s,c})=>c.pixels>=s.pixels*.8&&error(s.median,c.median)<15),'actual native eye parity failed '+JSON.stringify(rows));
 await report({ok:true,rows,uniformBytes:JSON.stringify(frames[0].packet.shapes.map(s=>s.uniforms)).length,eyeNames:globesA.map(o=>o.name)});
}
setTimeout(()=>run().catch(e=>report({error:String(e),stack:e.stack})),0);
