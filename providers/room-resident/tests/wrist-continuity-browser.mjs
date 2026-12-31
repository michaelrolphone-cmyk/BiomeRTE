export * from 'three';
import * as T from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {fitResidentHands,wristInfluence} from '../web/articulation.js';
import {buildBody} from '../web/body.js';
const report=x=>fetch('/result',{method:'POST',body:JSON.stringify(x)});
const expect=(x,m)=>{if(!x)throw Error(m)};
const V=()=>new T.Vector3(),mm=x=>x*1000;
async function run(){
 const buf=await(await fetch('/pack')).arrayBuffer();
 const pack=await new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
 const h=new DataView(pack),m=12+h.getUint32(0,true),p=m+h.getUint32(4,true);
 const url=URL.createObjectURL(new Blob([pack.slice(p)],{type:'text/javascript'})),kit=await import(url);URL.revokeObjectURL(url);
 const gltf=await new GLTFLoader().parseAsync(pack.slice(12,m),'');
 const model=gltf.scene,list=kit.parts(model);model.updateMatrixWorld(true);
 const sim=new kit.Mechanics(model,list,pack.slice(m,p));sim.skel.update();
 const sideData=[];
 for(const side of ['L','R']){
  const hand=sim.joints['Hand'+side],fore=sim.joints['Forearm'+side];
  const handMesh=list.find(it=>it.id==='Surface_Hand'+side+'|0').o;
  const armMesh=list.find(it=>it.k==='Arms'&&it.labels.some(l=>l[0]==='Arm.'+side)).o;
  const wrist=hand.getWorldPosition(V()),axis=wrist.clone().sub(fore.getWorldPosition(V())).normalize();
  const srcH=handMesh.geometry.attributes.position,srcA=armMesh.geometry.attributes.position;
  const hR=Array.from({length:srcH.count},(_,i)=>V().fromBufferAttribute(srcH,i).applyMatrix4(handMesh.matrixWorld));
  const aR=Array.from({length:srcA.count},(_,i)=>V().fromBufferAttribute(srcA,i).applyMatrix4(armMesh.matrixWorld));
  const signed=v=>v.clone().sub(wrist).dot(axis);
  const end=Math.max(...aR.map(signed)),candidates=hR.map((v,i)=>({i,p:v,t:signed(v)})).filter(v=>Math.abs(v.t-end)<.004);
  const pairs=[];
  for(let i=0;i<aR.length;i++)if(Math.abs(signed(aR[i])-end)<.0001){
   let near=null,best=Infinity;for(const u of candidates){const d=aR[i].distanceToSquared(u.p);if(d<best){best=d;near=u.i;}}
   if(near!=null)pairs.push([i,near]);
  }
  expect(pairs.length>=20,'actual wrist overlap not found '+side);
  const rest=hand.quaternion.clone();
  const pose=angle=>{hand.quaternion.copy(rest).multiply(new T.Quaternion().setFromAxisAngle(V().set(0,0,1),angle));model.updateMatrixWorld(true);sim.skel.update()};
  const point=(mesh,i)=>mesh.getVertexPosition(i,V()).applyMatrix4(mesh.matrixWorld);
  const measure=angle=>{pose(angle);const distances=pairs.map(([a,b])=>point(armMesh,a).distanceTo(point(handMesh,b)));
   return {mean:mm(distances.reduce((a,b)=>a+b,0)/distances.length),max:mm(Math.max(...distances))};};
  const length=()=>{pose(0);let d=0;for(let i=0;i<srcH.count;i++)d=Math.max(d,signed(point(handMesh,i)));return mm(d)};
  const weightAt=()=>{
   const attrs=handMesh.geometry.attributes,hi=handMesh.skeleton.bones.indexOf(hand);
   const sums=[0,0,0],counts=[0,0,0];
   for(let i=0;i<hR.length;i++){
    const t=signed(hR[i]);const n=[-.006,0,.006].findIndex(x=>Math.abs(t-x)<.0025);
    if(n<0)continue;
    const ids=attrs.skinIndex.array,w=attrs.skinWeight.array;
    for(let k=0;k<4;k++)if(ids[i*4+k]===hi)sums[n]+=w[i*4+k];
    counts[n]++;
   }
   return sums.map((v,i)=>counts[i]?v/counts[i]:null);
  }
  const seamWeights=()=>{
    const value=(mesh,i)=>{let n=0;const a=mesh.geometry.attributes,hi=mesh.skeleton.bones.indexOf(hand);for(let k=0;k<4;k++)if(a.skinIndex.array[i*4+k]===hi)n+=a.skinWeight.array[i*4+k];return n};
    return {a:armMesh.name,h:handMesh.name,indices:armMesh.skeleton.bones.indexOf(hand),fi:armMesh.skeleton.bones.indexOf(fore),raw:[...armMesh.geometry.attributes.skinIndex.array.slice(pairs[0][0]*4,pairs[0][0]*4+4)],rawWeight:[...armMesh.geometry.attributes.skinWeight.array.slice(pairs[0][0]*4,pairs[0][0]*4+4)],arm: pairs.slice(0,4).map(([i,j])=>value(armMesh,i)),hand:pairs.slice(0,4).map(([i,j])=>value(handMesh,j))};
  };
  const before={seam:seamWeights(),length:length(),neutral:measure(0),bend:measure(Math.PI/3),reverse:measure(-Math.PI/3),wristWeights:weightAt()};
  pose(0);sideData.push({side,hand,rest,measure,length,weightAt,seamWeights,before,pairs:pairs.length});
 }
 const stats=fitResidentHands(sim);
 expect(stats.length===2&&stats.every(x=>x.vertices>0),'native surface not retargeted');
 const results=sideData.map(d=>{
  const after={seam:d.seamWeights(),length:d.length(),neutral:d.measure(0),bend:d.measure(Math.PI/3),reverse:d.measure(-Math.PI/3),wristWeights:d.weightAt()};
  d.hand.quaternion.copy(d.rest);
  expect(after.length/d.before.length>1.13&&after.length/d.before.length<1.15,'hand length increase not realized '+d.side);
  // The original pair is already close at rest; verify that the resized
  // surfaces stay within the same submillimeter overlap and do not diverge
  // with flexion. Independently prove actual weighting at the anatomical joint.
  expect(after.neutral.mean<.8&&after.bend.mean-after.neutral.mean<.15&&after.reverse.mean-after.neutral.mean<.15,
    'resized wrist overlap diverges in flexion '+d.side+' '+JSON.stringify({before:d.before,after,stats}));
  expect(d.before.wristWeights[1]<.05&&after.wristWeights[1]>.5&&after.wristWeights[1]<.9&&after.wristWeights[0]<after.wristWeights[1]&&after.wristWeights[1]<after.wristWeights[2],
    'actual wrist weights did not transition around anatomical joint '+d.side+' '+JSON.stringify(after));
  return {side:d.side,pairs:d.pairs,before:d.before,after};
 });
 const gltf2=await new GLTFLoader().parseAsync(pack.slice(12,m),'');
 const scene=new T.Scene(),body=buildBody(scene);
 await body.loadPortrait(gltf2,pack.slice(m,p),{...kit,surfaceFibres:null});
 const state={outfit:'Ivory',x:.13,z:.06,yaw:.3,progress:1,silk:true,action:'wait',posture:'standing',hair:'HairBraid',clock:3,directArticulation:true,jointOffsets:{HandL:[35,0,0],HandR:[-35,0,0]}};
 await body.updateAsync(state,3);
 const sense=body.articulationSense(state,[]);
 expect(sense&&sense.tactile,'live geometry tactile reading absent');
 let fit=[];body.root.traverse(o=>{if(o.isBone&&['HandL','HandR'].includes(o.name))fit.push(o.scale.x)});
 expect(fit.length===2&&fit.every(x=>Math.abs(x-(kit.roomHandFitProfile?.scale??1))<.00001),'live runtime hand targeting not applied');
 const geometry=body.posePoints();
 expect(Object.values(geometry).flat().every(Number.isFinite),'nonfinite articulated pose');
 const held={...state,directArticulation:false,jointOffsets:{},phoneHeld:true,action:'wait',grip:null};
 await body.updateAsync(held,4);
 const heldSense=body.articulationSense(held,[]);
 expect(heldSense?.tactile&&body.phone.getWorldPosition(V()).toArray().every(Number.isFinite),'held-phone geometry invalid');
 report({ok:true,results,stats,tactile:!!sense.tactile,liveScale:fit,heldPhoneTactile:!!heldSense.tactile});
}
run().catch(e=>report({ok:false,error:String(e.stack||e)}));
