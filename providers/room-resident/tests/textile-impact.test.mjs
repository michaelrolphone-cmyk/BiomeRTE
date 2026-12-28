import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {Group,Mesh,CircleGeometry} from 'three';
import {unpack,V} from '../web/textile_mesh.js';
import {constraints,stepCloth} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';
import {box,authoredCollider} from '../web/room_fabric.js';

function disk(){
 const pivot=new Group(),g=new CircleGeometry(1,96).scale(1.84,1.425,1),part=new Mesh(g);
 part.rotation.x=-Math.PI/2;
 part.position.set(.21,.009,.68);pivot.add(part);
 return {pivot,shape:authoredCollider('support',pivot,pivot)};
}
test('a swept disk uses both flat faces and the authored rim, leaving corners clear',()=>{
 const {pivot,shape}=disk();
 const a=V(1.84,-.2,1.80),b=a.clone().setY(.2);
 assert.ok(shape.distance(a.clone().setY(.009))>.1);
 assert.equal(shape.project(a,b),false);
 for(const direction of [-1,1]){
   const p=V(.21,.009-.1*direction,.68),prev=V(.21,.009+.1*direction,.68);
   assert.ok(shape.project(p,prev));
   assert.ok(Math.abs(p.y-.009-direction*.009)<1e-12);
 }
 const p=V(1.9,.009,.68);
 assert.ok(shape.project(p,V(2.2,.009,.68)));
 assert.ok(Math.abs(shape.distance(p))<1e-12);
 assert.ok(Math.abs(p.z-.68)<1e-10);
 assert.ok(Math.abs(p.x-2.059)<.0001);
 pivot.position.set(-1,1,2);pivot.rotation.y=.7;shape.refresh();
 const origin=V(.21,.009,.68).applyMatrix4(pivot.matrixWorld);
 assert.ok(shape.distance(origin)<-.0089);
 assert.ok(shape.distance(V(.21,.009,.68))>0);
});
test('a cut fragment can resolve the recorded narrow-face impact with or without the box support',()=>{
 // Only the material state from the isolated M2 failure at step 1233.
 const state=JSON.parse(readFileSync(new URL('./fixtures/cut-impact.json',import.meta.url)));
 const {shape}=disk();
 const plane=box('plane',[.21,.009,.68],[3.68,6.38378239159465e-16,2.85]);
 for(const obstacle of [plane,shape]){
   const m=unpack(structuredClone(state)),s=constraints(m);
   const before=shellEnergy(s,m.stepSeconds).totalJ;
   assert.ok(m.p.every(p=>shape.distance(p)>.1));
   const report=stepCloth([m],[obstacle],[],[]);
   assert.ok(report.restartedFrom.gain>before);
   // Refinement must improve on the failed schedule, not satisfy an arbitrary
   // subdivision count when a different convergent sweep is more efficient.
   assert.ok(report.substeps>report.restartedFrom.substeps);
   assert.ok(report.netWorkResidualJ<=report.workToleranceJ);
   assert.equal(m.refinement,7);
   assert.ok(m.stepSeconds<1/(45*128));
   assert.ok(report.unresolvedJ<1e-6);
   assert.equal(report.workBoundJ,0);
   assert.ok(shellEnergy(s,m.stepSeconds).totalJ<before);
   assert.ok(m.tension<.1);
   assert.equal(Boolean(m.contacts.plane),obstacle===plane);
   assert.ok(!m.contacts.support);
 }
});

test('a saved fragment stays passive beyond the first recovered impact',()=>{
 const state=JSON.parse(readFileSync(new URL('./fixtures/cut-impact.json',import.meta.url)));
 const plane=box('plane',[.21,.009,.68],[3.68,6.38378239159465e-16,2.85]);
 for(const support of [disk().shape,plane]){
   const m=unpack(structuredClone(state)),s=constraints(m);
   let previous=shellEnergy(s,m.stepSeconds).totalJ,refined=0;
   for(let i=0;i<5;i++){
     const report=stepCloth([m],[support],[],[]);
     const energy=shellEnergy(s,m.stepSeconds).totalJ;
     assert.ok(energy<=previous+1e-8, support.id+' gained energy at '+i);
     assert.equal(report.workBoundJ,0);
     if(report.driftRetry){
       assert.ok(report.unresolvedJ<=1e-8);
       assert.ok(report.driftRetry.revised<=1e-8);
       refined++;
     }
     assert.ok(m.p.every(p=>support.distance(p)>=-1e-8));
     previous=energy;
   }
   assert.ok(refined>0);
 }
});
