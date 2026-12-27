export * from 'three';
import * as T from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {buildBody} from '../web/body.js';
import {buildBedroom} from '../web/bedroom.js';
import {observerCutaway} from '../web/room_fabric.js';
const report=x=>fetch('/result',{method:'POST',body:JSON.stringify(x)});
function expect(x,m){if(!x)throw Error(m)}
async function run(){
 const renderer=new T.WebGLRenderer({antialias:true,alpha:false});
 renderer.setSize(576,640,false);renderer.outputColorSpace=T.SRGBColorSpace;
 renderer.domElement.dataset.lite='1';document.body.append(renderer.domElement);
 const scene=new T.Scene();scene.background=new T.Color(0x35292a);
 const room=buildBedroom(scene,renderer,{observerShadows:true});const body=buildBody(scene);
 const buf=await(await fetch('/pack')).arrayBuffer();
 const pack=await new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
 const h=new DataView(pack),m=12+h.getUint32(0,true),p=m+h.getUint32(4,true);
 const url=URL.createObjectURL(new Blob([pack.slice(p)],{type:'text/javascript'})),kit=await import(url);URL.revokeObjectURL(url);
 const gltf=await new GLTFLoader().parseAsync(pack.slice(12,m),'');
 await body.loadPortrait(gltf,pack.slice(m,p),{...kit,surfaceFibres:null});room.usePrivateWardrobe('Portrait');
 const state={outfit:'Ivory',x:.13,z:.06,yaw:.3,progress:1,silk:true,action:'wait',posture:'standing',hair:'HairBraid',clock:3,lamp:true,hour:1};
 await body.updateAsync(state,3);body.root.updateMatrixWorld(true);
 const target=new T.WebGLRenderTarget(576,640,{depthBuffer:true});target.texture.colorSpace=T.SRGBColorSpace;
 const a=new Uint8Array(576*640*4),b=new Uint8Array(a.length),results=[];
 const camera=new T.PerspectiveCamera(45,576/640,.03,65);
 camera.position.set(.75,1.47,2.28);camera.lookAt(.13,.85,.06);
 const paint=()=>observerCutaway(room.root,body,camera,()=>renderer.render(scene,camera));
 const read=(arr,shadow)=>{
  renderer.setRenderTarget(target);renderer.setViewport(0,0,576,640);
  if(shadow)room.withObserverShadows(paint);else paint();
  renderer.readRenderTargetPixels(target,0,0,576,640,arr);
  renderer.setRenderTarget(null);
 };
 for(const hour of [1,14]){
  room.update({...state,hour},3,body.fabricBody,false);
  read(a,false);read(b,true);
  let dark=0,center=0,delta=0;
  for(let i=0;i<a.length;i+=4){
   const y=Math.floor(i/4/576),x=(i/4)%576;
   const diff=(a[i]+a[i+1]+a[i+2]-b[i]-b[i+1]-b[i+2])/3;
   if(diff>3){dark++;delta+=diff;if(x>190&&x<386&&y>135&&y<550)center++;}
  }
  expect(dark>500,'No appreciable room shadows at hour '+hour);
  expect(center>100,'No appreciable central subject shadow at hour '+hour);
  expect(renderer.shadowMap.enabled===false,'Lightweight lens renderer not restored');
  results.push({hour,darkenedPixels:dark,centralDarkenedPixels:center,meanDarkening:delta/dark});
 }
 report({ok:true,results});
}
run().catch(e=>report({ok:false,error:String(e.stack||e)}));
