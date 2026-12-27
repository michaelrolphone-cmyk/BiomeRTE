import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Group,Vector3} from 'three';
import {projectCapsules} from '../web/textile_contact.js';
import catalog from '../web/objects.json' with {type:'json'};
import {Sheet,initialSheet,H,capsule,collisionShapes,quiltController,saveDynamics,quant,vectors} from '../web/room_fabric.js';
import {binding,constraints,stepCloth} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';
import {mass} from '../web/textile_mesh.js';

test('live quilt uses the persistent shell and the same off-grid grip through load',()=>{
 const item=new Sheet(),u=[.613,.473],q=item.at(u),old=initialSheet();
 assert.equal(item.shell,constraints(item.mesh));
 assert.equal(item.shell.tris.length,576);
 assert.ok(Math.abs(mass(item.mesh)-2.131654)<1e-6);
 assert.ok(item.grab(u,q));
 const {handles:[h]}=item.prepare([],q);
 assert.equal(h.binding.w.length,4);
 assert.deepEqual(binding([item.mesh],h).p,item.at(u));
 const step=item.step([],q);
 assert.ok(step.checked);
 assert.ok(item.handles[0].forceEstimateN>0);
 assert.deepEqual(item.mesh.referenceP,old);
 assert.notDeepEqual(item.mesh.p,old);
 const m=item.mesh;
 m.stepSeconds=H/8;m.refinement=3;m.refinementPhase=1;
 m.relaxedStrain[0]=.008;
 const checkpoint=JSON.parse(JSON.stringify(saveDynamics(m)));
 const loaded=new Sheet(vectors(quant(item.p)),vectors(quant(item.prev)),item.material,null,checkpoint);
 assert.equal(loaded.shell.tris[0].q[0],.008);
 assert.deepEqual(loaded.p,item.p);assert.deepEqual(loaded.prev,item.prev);
 assert.deepEqual(saveDynamics(loaded.mesh),checkpoint);
});

test('incompatible authored solids receive an explicit import correction, then a work-checked solve',()=>{
 const q=new Sheet(),bed=collisionShapes(catalog,{}),before=shellEnergy(q.shell,H);
 const first=q.step(bed,null);
 assert.ok(q.placement.overlapM>0);
 assert.ok(q.placement.maximumCorrectionM<.025);
 assert.ok(Math.abs(q.placement.energyChangeJ)<.05);
 assert.equal(first.checked,true);
 assert.ok(first.unresolvedJ<1e-8);
 assert.ok(shellEnergy(q.shell,q.mesh.stepSeconds).totalJ<=before.totalJ+q.placement.energyChangeJ+1e-8);
 assert.ok(q.contacts.mattress?.size>0);
 assert.deepEqual(q.mesh.referenceP,initialSheet());
});

test('source hands the measured mesh to the scene once, replay remains read-only',()=>{
 const pivot=new Group();pivot.position.fromArray(catalog.quilt.center);
 const items=new Map([['quilt',{pivot}]]);
 const controller=quiltController(pivot,catalog,items);
 const state={textiles:{},roomRevision:'test'};
 let count=0;
 const advance=(surfaces,...args)=>{
   assert.equal(surfaces[0],controller.sheet.mesh);
   count++;
   return stepCloth(surfaces,...args);
 };
 controller.update(state,null,true,0,advance);
 assert.equal(count,1);
 const packet=controller.read();
 assert.ok(Buffer.byteLength(JSON.stringify(packet))<65536);
 assert.ok(packet.mechanics.checked);
 assert.equal(packet.mechanics.material,'quilt');
 assert.equal(packet.mechanics.estimatedSupportN,0);
 controller.update({...state,quiltSurface:packet},null,false,H,advance);
 assert.equal(count,1);
});

test('standalone pad sweep, article contacts and rejection stay visible without a false grip',()=>{
 const pivot=new Group();pivot.position.fromArray(catalog.quilt.center);
 const controller=quiltController(pivot,catalog,new Map([['quilt',{pivot}]]));
 const state={textiles:{},roomRevision:'sample'};
 const pose={pads:{left:{thumb:[0,1,0],index:[0,1,.02]}}};
 controller.update(state,()=>pose,true,0,([m],shapes)=>{
   assert.equal(shapes.filter(o=>o.id==='finger').length,2);
   m.contactNodes['wardrobe/top/1/0']=new Set([0,1]);
   m.contactNodes['wardrobe/skirt/1/0']=new Set([0,2]);
   return {checked:true};
 });
 assert.equal(controller.read().contacts.clothing,3);
 pose.pads.left.index[2]=.04;
 const sheet=controller.sheet;
 assert.ok(sheet.grab([.5,.5],sheet.at([.5,.5])));
 state.fabricHold={hand:'left',uv:[.5,.5]};
 controller.update(state,()=>pose,true,H,(_,shapes)=>{
   assert.ok(shapes.some(o=>o.id==='finger'&&o.segment.oldA.z===.02&&o.segment.a.z===.04));
   throw Object.assign(new RangeError('Unresolved cloth energy'),{detail:{gain:1}});
 });
 const q=controller.read();
 assert.equal(q.mechanics.accepted,false);
 assert.equal(q.mechanics.unresolvedJ,1);
 assert.equal(q.outcome,'lost-contact');
 assert.equal(q.grip,null);
});

test('swept capsule endpoints match individual sphere sweeps at either end of a long rail',()=>{
 const v=(x,y,z)=>new Vector3(x,y,z),source=new Sheet();
 const make=()=>({
   id:'patch',material:source.material,
   p:[v(-.2,0,-.2),v(.2,0,-.2),v(0,0,.4)],
   prev:[v(-.2,0,-.2),v(.2,0,-.2),v(0,0,.4)],
   faces:[[0,1,2]],contacts:{},contactNodes:{}
 });
 for(const reversed of [false,true]){
   // The first endpoint traverses the triangle interior. The axis
   // extends along the normal, so no edge can reach the capsule.
   const a=v(0,.12,0),old=v(0,-.12,0),far=v(0,-2,0);
   const rod=reversed?capsule('probe',far,a,.01,far,old):capsule('probe',a,far,.01,old,far);
   const sphere=capsule('probe',a,a,.01,old,old),x=make(),y=make();
   const run=(m,shape)=>projectCapsules(m,[shape],[1,1,1],H);
   const ref=run(x,sphere);
   assert.equal(ref.vertexFace,1);
   assert.deepEqual(run(y,rod),ref);
   assert.deepEqual(y.p,x.p);
   assert.deepEqual(y.contactNodes,x.contactNodes);
   // The second endpoint was out of range at the initial tree refit.
   // The preceding moving sphere now pushes the face into its sweep.
   const second=capsule('other',far,a,.01),z=make();
   const both=projectCapsules(z,[sphere,second],[1,1,1],H);
   assert.equal(both.vertexFace,2);
   assert.equal(z.contactNodes.other.size,3);
   assert.ok(z.p.every(p=>Math.abs(p.y-.10)<1e-9));
 }
});
