import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
const path=process.env.PORTRAIT_PACK;
test('native long top open hem measured against material rows and lower body',{skip:!path},async()=>{
 const {gltf,kit,physics}=await loadRig(path);const body=buildBody(new T.Scene());let sim,clock=1;
 class Observed extends kit.Mechanics{constructor(...args){super(...args);sim=this}}
 await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
 const outfit='Custom~OrchidCropJeans~CourtTennisSkirt';
 const fit={topAxes:{OrchidCropJeans:{width:.5,length:2,depth:.5}},bottom:{CourtTennisSkirt:.8},bodyAnchoring:false};
 const step=f=>body.update({outfit,silk:true,posture:'standing',action:'wait',wardrobeFitScales:f},clock+=1/30);
 function hem(){
  const p=sim.weave.upper.P,g=sim.weave.upper.active;
  const count=g.openHemMaterial?.topology?.width??32;
  const mean=(v)=>{let y=0;for(let i=0;i<count;i++)y+=v[i*3+1]/count;return y*.0024};
  return {actual:mean(p),relaxedReference:mean(g.rest),pelvis:sim.joints.Pelvis.getWorldPosition(new T.Vector3()).y};
 }
 for(let i=0;i<15;i++)step({bodyAnchoring:false});const base=hem();
 for(let i=0;i<25;i++)step(fit);const scaled=hem();console.log('actual owner-style top hem',base,scaled);
 assert.ok(scaled.actual<scaled.pelvis,'tight lengthened hem must hang below hips');
 assert.ok(scaled.actual<base.actual-.20,'native hem failed to release compressed material');
 assert.ok(scaled.actual>scaled.relaxedReference-.08&&scaled.actual<scaled.relaxedReference+.12,'actual hem much shorter than requested material');

});

test('length-only anchored top and open skirt lengthen, preserve open circumference and actual capture geometry',{skip:!path},async()=>{
 const {gltf,kit,physics}=await loadRig(path),scene=new T.Scene(),body=buildBody(scene);let sim,t=1;
 class Observed extends kit.Mechanics{constructor(...a){super(...a);sim=this}}
 await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
 const outfit='Custom~OrchidCropJeans~CourtTennisSkirt';
 const step=(fit,look=outfit)=>body.update({outfit:look,silk:true,posture:'standing',action:'wait',wardrobeFitScales:fit},t+=1/30);
 function winding(points,x,z){
   let sum=0;for(let i=0;i<points.length;i++){const a=points[i],b=points[(i+1)%points.length];sum+=Math.atan2((a[0]-x)*(b[1]-z)-(a[1]-z)*(b[0]-x),(a[0]-x)*(b[0]-x)+(a[1]-z)*(b[1]-z));}return sum/(2*Math.PI);
 }
 function legCenters(y){
   const sums={L:[0,0,0],R:[0,0,0]};let offset=0;
   for(const [it,n] of sim.fabric.base){
    let first=0;
    for(const [label,,count] of it.labels){const side=/^(?:Skin|Pelvic foundation)\.([LR])(?: upper)?$/.exec(label)?.[1];
      if(side){const sum=sums[side];for(let i=first;i<first+count;i++){const a=12*(offset+i);if(Math.abs(sim.fabric.B[a+1]*.0024-y)>.015)continue;sum[0]+=sim.fabric.B[a]*.0024;sum[1]+=sim.fabric.B[a+2]*.0024;sum[2]++;}}
      first+=count;
    }
    offset+=n;
   }
   return Object.values(sums).filter(v=>v[2]).map(([x,z,n])=>[x/n,z/n]);
 }
 function stats(){
   const p=sim.weave.upper.P,g=sim.weave.upper.active,skirt=gltf.scene.getObjectByName('Pleated overskirt');
   const top=p.slice(0,32*3),skirtP=skirt.geometry.attributes.position.array;
   const mean=(v)=>{let s=0;for(let i=1;i<v.length;i+=3)s+=v[i];return s/(v.length/3)};
   const topY=mean(top)*.0024,hem=skirtP.slice((12*73)*3,(13*73)*3),skirtY=mean(hem);
   const waistY=mean(skirtP.slice(0,73*3));
   let x0=Infinity,x1=-Infinity,z0=Infinity,z1=-Infinity;
   for(let i=0;i<hem.length;i+=3){x0=Math.min(x0,hem[i]);x1=Math.max(x1,hem[i]);z0=Math.min(z0,hem[i+2]);z1=Math.max(z1,hem[i+2])}
   const retained=skirt.geometry.index.count/(skirt.geometry.userData.garmentPattern?.length??skirt.geometry.index.array.length);
   const topRing=Array.from({length:32},(_,i)=>[top[3*i]*.0024,top[3*i+2]*.0024]);
   const skirtRing=Array.from({length:72},(_,i)=>[hem[3*i],hem[3*i+2]]);
   return {topY,skirtY,waistY,skirtWidth:x1-x0,skirtDepth:z1-z0,retained,topNodes:g.rest.length/3,
     topWinding:legCenters(topY).map(([x,z])=>winding(topRing,x,z)),skirtWinding:legCenters(skirtY).map(([x,z])=>winding(skirtRing,x,z))};
 }
 for(let i=0;i<20;i++)step({});const neutral=stats();console.log('neutral',neutral);
 const fit={topAxes:{OrchidCropJeans:{length:2}},bottomAxes:{CourtTennisSkirt:{length:2}},bodyAnchoring:true};
 step(fit);console.log('first anchored lengthened',stats());
 for(let i=0;i<25;i++)step(fit);const long=stats();console.log('settled anchored',long);
 const pelvis=sim.joints.Pelvis.getWorldPosition(new T.Vector3()).y;
 assert.ok(long.topY<neutral.topY-.12,'top actual hem did not lengthen');
 assert.ok(long.skirtY<neutral.skirtY-.1,'skirt actual hem did not lengthen');
 assert.ok(long.topY<pelvis,'closed top tube failed to extend below pelvis');
 assert.ok(long.skirtWidth>.18&&long.skirtDepth>.08,'skirt open ring collapsed');
 assert.ok(long.retained>.95,'skirt lost visible material');
 assert.ok(long.topWinding.length===2&&long.topWinding.every(w=>Math.abs(w)>.9),'top ring did not enclose both legs');
 assert.ok(long.skirtWinding.length===2&&long.skirtWinding.every(w=>Math.abs(w)>.9),'skirt ring did not enclose both legs');
 const unanchored={...fit,bodyAnchoring:false};
 for(let i=0;i<15;i++)step(unanchored);const off=stats();console.log('settled unanchored',off);
 assert.ok(off.topY<neutral.topY-.12&&off.skirtY<neutral.skirtY-.1);
 const skirt=gltf.scene.getObjectByName('Pleated overskirt'),geometry=skirt.geometry;
 const {encode,bakeVertices,garmentCorners}=await import('../web/film.js');
 scene.updateMatrixWorld(true);const camera=new T.PerspectiveCamera(83,.6,.012,35);camera.updateMatrixWorld(true);
 const raw=Buffer.from(await(await encode(0,camera,1,{parts:[{id:0,mesh:skirt,name:'open skirt',character:true,mat:skirt.material,group:null}],lights:[],video:false},'rear')).arrayBuffer());
 const start=4+raw.readUInt32LE(0),meta=JSON.parse(raw.toString('utf8',4,start)),m=meta.meshes[0];
 const actual=new Float32Array(raw.buffer.slice(raw.byteOffset+start+m.position[0],raw.byteOffset+start+m.position[0]+m.position[1]));
 assert.deepEqual(actual,garmentCorners(geometry,bakeVertices(skirt).position,3,true));
 // Anatomy/material topology of genuine fitted trousers remains per-leg.
 for(let i=0;i<5;i++)step({bodyAnchoring:true},'HarborTankJeans');
 assert.equal(skirt.visible,false);
 assert.ok(sim.weave.pants.current.nl>0);
});
