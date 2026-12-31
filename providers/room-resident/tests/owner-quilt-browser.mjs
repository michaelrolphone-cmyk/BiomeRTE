
import * as T from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {buildBedroom} from './web/bedroom.js';
import {buildBody} from './web/body.js';
import {mountFit,fabricReplay} from './web/fit.js';
import {H,ownerFabricInput,observerCutaway} from './web/room_fabric.js';
const V=(...p)=>new T.Vector3(...p);
(async()=>{
 const canvas=document.querySelector('#view');document.querySelector('#home').hidden=false;
 const world=document.querySelector('#world');
 const state=await fetch('/fixture-state').then(r=>r.json()),scene=new T.Scene();
 const renderer=new T.WebGLRenderer({canvas,antialias:false,preserveDrawingBuffer:true});canvas.dataset.lite='1';renderer.setSize(400,400,false);
 const room=buildBedroom(scene,renderer),body=buildBody(scene);
 const r=await fetch('/fixture-rig.gz');if(!r.ok)throw new Error('Enrolled rig required');
 const pack=await new Response(r.body.pipeThrough(new DecompressionStream('gzip'))).arrayBuffer(),header=new DataView(pack);
 const m=12+header.getUint32(0,true),p=m+header.getUint32(4,true);
 const script=URL.createObjectURL(new Blob([pack.slice(p)],{type:'text/javascript'}));
 const [gltf,kit]=await Promise.all([new GLTFLoader().parseAsync(pack.slice(12,m),''),import(script)]);
 await body.loadPortrait(gltf,pack.slice(m,p),{...kit,surfaceFibres:null});URL.revokeObjectURL(script);
 room.usePrivateWardrobe('Portrait');
 const cam=new T.PerspectiveCamera(42,1,.03,30);cam.position.set(.45,2.65,.62);cam.lookAt(-1.88,.6,-.86);cam.updateWorldMatrix(true,false);
 body.update(state,state.clock);
 let time=0,seq=0,queue=[],fit,acked=[],moves=0,base,point,pixels;
 const paint=()=>observerCutaway(room.root,body,cam,()=>renderer.render(scene,cam));
 const snap=()=>{paint();const gl=renderer.getContext(),b=new Uint8Array(400*400*4);gl.readPixels(0,0,400,400,gl.RGBA,gl.UNSIGNED_BYTE,b);return b;};
 const difference=(a,b)=>{let n=0;for(let i=0;i<a.length;i+=4)if(a[i]!==b[i]||a[i+1]!==b[i+1]||a[i+2]!==b[i+2])n++;return n;};
 const replay=fabricReplay(cmd=>observerCutaway(room.root,body,cam,()=>ownerFabricInput(body,room.quiltPhysics,{...cmd,width:400,height:400},cam,scene)),message=>{state.fabricHit=message;acked.push(message);});
 const pose=[0,0,1,1],owner='fixture';
 fit=mountFit(async(path,opt)=>{
   if(path!=='/api/fabric')throw Error(path);
   const c=JSON.parse(opt.body);if(c.phase==='start')queue=[];
   if(c.phase==='move')moves++;
   queue.push({...c,seq:++seq});return {};
 },()=>state,()=>'room');
 function step(n=4){
   for(let i=0;i<n;i++){time+=H;room.update(state,{wall:time},body.fabricBody,true);replay.read(queue,owner,performance.now());fit.refresh();}
 }
 function screen(p){
   const q=p.clone().project(cam),rect=document.querySelector('#fabric-plane').getBoundingClientRect(),w=Math.min(rect.width,rect.height);
   return [rect.left+rect.width/2+q.x*w/2,rect.top+rect.height/2-q.y*w/2];
 }
 fit.stream(owner,JSON.stringify(pose),1,()=>pose);document.querySelector('#fabric-toggle').click();step(25);paint();
 window.fixture={
  prepare(uv){step(4);base=null;point=null;pixels=snap();return screen(room.quiltPhysics.state().at(uv));},
  start(){step(4);const sheet=room.quiltPhysics.state(),g=sheet.viewerGrip;if(!g)return {ok:false,ack:acked.at(-1),hint:document.querySelector('#fabric-status').textContent};
   point=g.uv;base=sheet.at(point).clone();return {ok:true,target:screen(base.clone().add(V(0,.4,.03))),uv:point,ack:acked.at(-1)};},
  drag(){step(40);const sheet=room.quiltPhysics.state(),p=sheet.at(point);return {held:!!sheet.viewerGrip,lift:p.y-base.y,changedPixels:difference(pixels,snap()),nativeGrip:!!sheet.grip,moves};},
  end(){step(55);const sheet=room.quiltPhysics.state();return {held:!!sheet.viewerGrip,height:sheet.at(point).y-base.y,changedPixels:difference(pixels,snap()),viewerHolding:room.quiltPhysics.pending()?.viewerHolding,paused:state.paused};},
  ready:true,
 };
 document.documentElement.dataset.ready='true';
})().catch(e=>{document.documentElement.dataset.error=String(e.stack||e);});
