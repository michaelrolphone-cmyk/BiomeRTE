import test from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {measureTactile} from '../web/body_tactile.js';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
const V=(...a)=>new T.Vector3(...a);
test('geometric measurement follows posed triangle, radius, unknown and nonuniform uncertainty',()=>{
 const root=new T.Group(),parent=new T.Group();parent.add(root);
 const g=new T.BufferGeometry();g.setAttribute('position',new T.Float32BufferAttribute([-1,0,-1,1,0,-1,0,0,1],3));
 const mesh=new T.Mesh(g,new T.MeshBasicMaterial());mesh.name='neutral-surface';root.add(mesh);
 const probe={p:V(0,2,0),r:3,tip:true,name:'Finger0.L'};
 const sim={root,list:[{o:mesh,id:'other-surface',labels:[['test plane',1]]}],contact15:{hands:{L:{probes:[probe]},R:{probes:[]}}}};
 let r=measureTactile(sim,{},parent);assert.equal(r.status,'measured');
 assert.equal(r.contacts.length,1);assert.equal(r.contacts[0].triangle,0);
 assert.equal(r.contacts[0].status,'proxy-overlap');assert.ok(Math.abs(r.contacts[0].clearanceM+.0024)<1e-9);
 assert.deepEqual(r.contacts[0].point,[0,0,0]);assert.ok(Math.abs(Math.abs(r.contacts[0].normal[1])-1)<1e-6);assert.equal(r.force,null);
 // No stale BVH: actual triangle position changes after the last query.
 mesh.position.y=-.04;r=measureTactile(sim,{},parent);
 assert.equal(r.contacts.length,0);assert.ok(r.hands.left.closest.clearanceM>.03);
 mesh.position.y=0;parent.scale.set(2,1,1);
 // Centre distance is between min/max native probe radii.
 probe.p.y=4;r=measureTactile(sim,{},parent);assert.equal(r.contacts[0].status,'uncertain-overlap');
 mesh.visible=false;r=measureTactile(sim,{},parent);assert.equal(r.status,'unavailable');
 assert.equal(measureTactile(null).status,'unavailable');
});
test('actual enrolled hand probes distinguish neutral, face, clothed back, missed reach and release', {skip:!process.env.PORTRAIT_PACK}, async()=>{
 let sim;const {gltf,kit,physics}=await loadRig(process.env.PORTRAIT_PACK);
 class Measured extends kit.Mechanics{constructor(...a){super(...a);sim=this}}
 const body=buildBody(new T.Scene());await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
 let time=0,s={x:0,z:0,yaw:0,posture:'standing',action:'wait',outfit:'Ivory',hair:'HairBraid',silk:true,clock:0,progress:1};
 const tick=()=>{time+=.1;s.clock=time;body.update(s,time)};
 for(let i=0;i<8;i++)tick();
 const initial=measureTactile(sim);assert.equal(initial.status,'measured');
 for(const h of Object.values(initial.hands)){assert.equal(h.probeCount,29);assert.equal(h.measured,29);assert.equal(Object.keys(h.regions).length,6);}
 assert.ok(!initial.contacts.some(x=>/Face|Ivory tank/.test(x.label||'')),'neutral is not a face/back touch');
 const measure=()=>{const start=performance.now(),r=measureTactile(sim);return {r,ms:performance.now()-start}};
 const face=sim.list.find(i=>i.o.name==='Surface_Expression'),top=sim.list.find(i=>i.k==='Ivory');
 function target(item,ref){
  let p=V(),best=Infinity,pt;
  for(let i=0;i<item.o.geometry.attributes.position.count;i++){
    item.o.getVertexPosition(i,p).applyMatrix4(item.o.matrixWorld);const d=p.distanceToSquared(ref);
    if(d<best){best=d;pt=p.clone()}
  }
  return pt;
 }
 const point=(key,offset)=>sim.joints[key].localToWorld(V(...offset));
 function aim(p,axis=V(1,0,0),row=V(0,-1,0)){
   const thumb=p.clone().addScaledVector(axis,.012),index=p.clone().addScaledVector(axis,-.012);
   s.grip={id:'test neutral reach',contact:true,held:1,pitch:0,hands:[{side:-1,center:p.toArray(),axis:axis.toArray(),thumb:thumb.toArray(),fingers:Array.from({length:4},(_,i)=>index.clone().addScaledVector(row,-i*.016).toArray()),close:.6,weight:1,force:0}]};
 }
 const reach=(item,ref,axis,row)=>{
   for(let i=0;i<4;i++){aim(target(item,ref()),axis,row);tick()}
   return measure();
 };
 const f=reach(face,()=>point('Head',[-.065,.05,.10]));
 const faces=f.r.contacts.filter(x=>x.hand==='right'&&x.label==='Face');assert.ok(faces.length,JSON.stringify(f.r.hands.right.closest));
 // Move the arm back along the *normal* reach path. Do not modify its
 // native contact probes, bones, or fake a receipt.
 let backs=[],timeMs=0;
 const orientations=[[V(1,0,0),V(0,-1,0)],[V(0,0,-1),V(0,-1,0)],[V(0,1,0),V(0,0,1)],[V(1,0,0),V(0,0,1)]];
 for(const [axis,row] of orientations){
   const b=reach(top,()=>point('Chest',[-.09,-.035,-.11]),axis,row);
   timeMs=b.ms;backs=b.r.contacts.filter(x=>x.hand==='right'&&x.kind==='clothing'&&x.receiverRelativeToChest?.[2]<-.04);
   if(backs.length)break;
 }
 assert.ok(backs.length,'no actual contact on rear cloth');
 const absent=V(-3,2.3,2.1);for(let i=0;i<5;i++){aim(absent);tick()}
 const miss=measureTactile(sim);assert.ok(!miss.contacts.some(x=>x.hand==='right'&&(/Face|Ivory tank/.test(x.label||''))),JSON.stringify(miss.contacts.map(x=>[x.label,x.clearanceM])));
 // Native solve does not teleport the contact sensors to a requested goal.
 assert.ok(V(...miss.hands.right.closest.probeCenter).distanceTo(absent)>.7);
 delete s.grip;for(let i=0;i<12;i++)tick();
 const released=measureTactile(sim);assert.ok(!released.contacts.some(x=>/Face|Ivory tank/.test(x.label||'')));
 console.log('enrolled tactile',JSON.stringify({nativeProbes:58,neutralFaceOrBack:0,faceContacts:faces.length,faceClearanceMm:faces[0].clearanceM*1000,rearClothContacts:backs.length,clothingClearanceMm:backs[0].clearanceM*1000,rearLocalZ:backs[0].receiverRelativeToChest[2],missedTargetDistance:V(...miss.hands.right.closest.probeCenter).distanceTo(absent),releasedFaceOrBack:0,approxSensorMs:[f.ms,timeMs]}));
});
