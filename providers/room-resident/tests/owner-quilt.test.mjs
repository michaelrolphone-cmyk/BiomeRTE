import test from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {buildBedroom} from '../web/bedroom.js';
import {buildBody} from '../web/body.js';
import {loadRig} from '../train_movement.mjs';
import {ownerFabricInput,observerCutaway,H} from '../web/room_fabric.js';
import {fabricPoint,fabricReplay} from '../web/fit.js';
const V=(...v)=>new T.Vector3(...v),ctx=new Proxy({createLinearGradient:()=>({addColorStop(){}}),createRadialGradient:()=>({addColorStop(){}})},{get:(o,k)=>o[k]||(()=>{})});
const dom={createElement:()=>({getContext:()=>ctx})};
test('dressed avatar, owner canvas picks, mobile and desktop drag, release and existing clothing grip', {skip:!process.env.PORTRAIT_PACK}, async()=>{
 let sim;
 const {gltf,kit,physics}=await loadRig(process.env.PORTRAIT_PACK);
 class Measured extends kit.Mechanics{constructor(...a){super(...a);sim=this;}}
 globalThis.document=dom;
 const scene=new T.Scene(),room=buildBedroom(scene,{domElement:{dataset:{lite:'1'}},shadowMap:{}}),body=buildBody(scene,{preview:true});
 delete globalThis.document;await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});globalThis.document=dom;room.usePrivateWardrobe('Portrait');
 let wall=0;
 const state={x:-.70,z:-.95,yaw:-Math.PI/2,posture:'standing',action:'wait',target:'',actionId:'',progress:0,outfit:'Ivory',room:{},roomRevision:'fixture',silk:true,paused:true,clock:0,hair:'HairLoose'};
 const step=n=>{for(let i=0;i<n;i++){wall+=2*H;body.update(state,state.clock);room.update(state,{wall},body.fabricBody,true);}};
 const camera=new T.PerspectiveCamera(42,1,.03,30);
 const look=(at,center)=>{camera.position.copy(at);camera.lookAt(center);camera.updateProjectionMatrix();camera.updateWorldMatrix(true,false);scene.updateMatrixWorld(true);};
 const apply=cmd=>observerCutaway(room.root,body,camera,()=>ownerFabricInput(body,room.quiltPhysics,cmd,camera,scene));
 const rect={left:21,top:40,width:390,height:580},owner='camera',rpt=[];
 const replay=fabricReplay(c=>apply({...c,width:390,height:390}),ack=>rpt.push(ack));
 let seq=0,cmds=[],id='';
 const dispatch=(phase,x,y,kind='touch')=>{
   const ndc=fabricPoint(rect.left+rect.width/2+x*rect.width/2,rect.top+rect.height/2-y*rect.width/2,rect,1,phase!=='start');
   assert.ok(ndc);cmds.push({id,phase,...ndc,pointerType:kind,observer:owner,seq:++seq});
   replay.read(cmds,owner,wall*1000);step(6);
 };
 try{
 step(14);look(V(.45,2.65,.62),V(-1.88,.6,-.86));
 const cloth=room.quiltPhysics.state(),head=cloth.at([.81,.61]),point=head.clone().project(camera);
 id='mobile';dispatch('start',point.x,point.y);
 assert.equal(rpt.at(-1).hit,true);assert.ok(cloth.viewerGrip);assert.equal(cloth.grip,null);
 const uv=cloth.viewerGrip.uv,from=cloth.at(uv).clone();
 const target=from.clone().add(V(0,.35,.02)).project(camera);
 dispatch('move',target.x,target.y);step(18);
 const lifted=cloth.at(uv).clone();assert.ok(lifted.y-from.y>.12,JSON.stringify({from,lifted,uv}));
 const pending=room.quiltPhysics.pending();assert.equal(pending.viewerHolding,true);assert.equal(pending.grip,null);
 dispatch('end',target.x,target.y);step(40);
 assert.equal(cloth.viewerGrip,null);assert.ok(cloth.at(uv).y<lifted.y-.08);
 assert.equal(room.quiltPhysics.pending().viewerHolding,false);
 const releaseHeight=cloth.at(uv).y;
 // A second independent mouse gesture picks the current folded surface.
 id='mouse';cmds=[];
 const next=cloth.at([.85,.75]).clone().project(camera);
 dispatch('start',next.x,next.y,'mouse');assert.equal(rpt.at(-1).hit,true);assert.ok(cloth.viewerGrip);
 const uv2=cloth.viewerGrip.uv,base=cloth.at(uv2).clone(),m=base.clone().add(V(.02,.35,.04)).project(camera);
 dispatch('move',m.x,m.y,'mouse');step(15);const travel=cloth.at(uv2).distanceTo(base);
 assert.ok(travel>.08,JSON.stringify({travel,base,current:cloth.at(uv2),uv2}));dispatch('end',m.x,m.y,'mouse');step(12);assert.equal(cloth.viewerGrip,null);
 // The other surface continues through the original garment solver.
 look(V(.75,.94,-.95),V(-.70,.85,-.95));
 let garmentPicked=false;
 for(const item of sim.list.filter(o=>o.o.visible&&o.cloth&&o.freeWorld)){
   const a=item.o.geometry.attributes.position;
   for(let i=2;i<a.count;i+=Math.max(3,Math.floor(a.count/16))){
     const p=V().fromBufferAttribute(a,i).applyMatrix4(item.o.matrixWorld).project(camera);
     if(Math.abs(p.x)>=1||Math.abs(p.y)>=1||Math.abs(p.z)>=1)continue;
     if(apply({id:'garment',phase:'start',x:p.x,y:p.y,width:600,height:600,pointerType:'mouse'})){
       if(body.fabricHeld){garmentPicked=true;apply({id:'garment',phase:'move',x:p.x+.02,y:p.y+.04,width:600,height:600});apply({id:'garment',phase:'end'});break;}
       apply({id:'garment',phase:'end'});
     }
   }
   if(garmentPicked)break;
 }
 assert.ok(garmentPicked,'actual garment still receives original owner gesture');
 console.log('owner fabric',JSON.stringify({touchLiftM:lifted.y-from.y,touchReleaseDropM:lifted.y-releaseHeight,mouseTravelM:travel,garmentPicked,paused:state.paused,nativeHandUntouched:cloth.grip===null}));
 }finally{room.dispose();}
});
