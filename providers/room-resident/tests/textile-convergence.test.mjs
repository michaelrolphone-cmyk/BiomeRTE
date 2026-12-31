import assert from 'node:assert/strict';
import {test} from 'node:test';
import {panel,V} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth,constraints} from '../web/textile_physics.js';
import {staticSelfIntersections} from '../web/textile_static_contact.js';
import {projectCapsules} from '../web/textile_contact.js';
import {H,capsule} from '../web/room_fabric.js';

const swatch=()=>panel({id:'p',material:PRESETS.jersey,width:.08,length:.08,center:[0,.5,0]});
test('prescribed loading and unloading have opposite work and distinct safety bounds',()=>{
 for(const unload of [true,false]){
   const m=swatch(),q=m.p[0].clone(),g=q.clone().add(V(.001,0,0));
   const handle={id:m.id,binding:{f:[0],w:[1]},origin:unload?g:q,goal:unload?q:g,stiffnessNPerM:10};
   const r=stepCloth([m],[],[],[handle],{adaptive:false,gravity:0});
   assert.ok(Math.abs(r.handleWorkJ-(unload?-1:1)*5e-6)<1e-12);
   assert.equal(r.workBoundJ,Math.max(0,r.handleWorkJ));
   assert.equal(r.capsuleWorkJ,0);
 }
});

test('swept obstacle work is measured once separately from the conservative bound',()=>{
 const m=swatch(),s=constraints(m),a=V(.003,.502,.007),b=V(.003,.53,.007);
 const obstacle=capsule('pad',a,a,.006,b,b);
 const r=projectCapsules(m,[obstacle],s.inv,H);
 assert.ok(r.signedWorkJ>0&&r.normalImpulseNs>0);
 const speed=a.distanceTo(b)/H;
 const cone=r.normalImpulseNs*Math.hypot(1,s.r.staticFriction)*speed;
 assert.ok(Math.abs(r.workBoundJ-cone)<1e-12);
 assert.ok(r.signedWorkJ<=cone);
});

function crossed(){
 const p=[V(-.11,.5,-.05),V(.11,.5,-.05),V(0,.5,.07),V(-.02,.46,0),V(.02,.54,0),V(.03,.54,.024)];
 return {id:'trial',material:PRESETS.jersey,faces:[[0,1,2],[3,4,5]],
   uv:[[0,0],[.05,0],[0,.05],[.2,0],[.25,0],[.2,.05]],p,prev:p.map(v=>v.clone())};
}
test('inverse endpoint has no physical substep credit and reports its energy defect',()=>{
 const m=crossed(),metric=structuredClone(m.uv);
 assert.ok(staticSelfIntersections([{...m}]).proper>0);
 const r=stepCloth([m],[],[],[],{reconstruct:true});
 assert.equal(r.reconstructed,true);
 assert.equal(r.substeps,0);
 assert.equal(r.workBoundJ,0);
 assert.equal(staticSelfIntersections([{...m}]).proper,0);
 assert.deepEqual(m.uv,metric);
 assert.ok(r.recovery.startCrossings>0);
 assert.equal(r.recovery.endCrossings,0);
 assert.ok(r.recovery.momentumResidualNs<1e-9);
 assert.ok(Number.isFinite(r.recovery.workResidualJ));
 assert.ok(r.recovery.remainingBalanceJ<=1e-8);
});

test('an interrupted inverse solve cannot publish provisional coordinates or strain',()=>{
 const m=crossed(),s=constraints(m);
 const snapshot=()=>JSON.stringify([m.p,m.prev,m.relaxedStrain,s.tris.map(t=>t.q),m.stepSeconds,m.contacts,m.contactNodes,m.requireClearance]);
 const initial=snapshot();
 assert.throws(()=>stepCloth([m],[],[],[],{reconstruct:true,trace:e=>{
   if(e.decision==='restoration')throw new Error('interrupted');
 }}),/interrupted/);
 assert.equal(snapshot(),initial);
});
