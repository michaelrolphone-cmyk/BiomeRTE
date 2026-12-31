import assert from 'node:assert/strict';
import {test} from 'node:test';
import * as T from 'three';
import {V,panel,pack,unpack} from '../web/textile_mesh.js';
import {capsule,box,authoredCollider,garmentSurface,collisionShapes,describeCollider,restoreCollider,H} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {softContacts,projectCapsules,exportContactOrder,importContactOrder} from '../web/textile_contact.js';
import {constraints,stepCloth} from '../web/textile_physics.js';

const wire=x=>JSON.parse(JSON.stringify(x));
function roundTrip(shape){
 const desc=describeCollider(shape);assert.ok(desc);
 const restored=restoreCollider(wire(desc));
 assert.deepEqual(describeCollider(restored),desc);
 assert.deepEqual(restored.bounds,shape.bounds);
 assert.equal(restored.id,shape.id);assert.equal(restored.supportEdge,shape.supportEdge);
 for(let i=0;i<300;i++){
   const a=V(.35*Math.sin(i*1.51),.48*Math.cos(i*.61),.39*Math.sin(i*.27));
   const b=V(.29*Math.cos(i*.47),.56*Math.sin(i*.93),.44*Math.cos(i*.13));
   if(shape.distance)assert.equal(restored.distance(a),shape.distance(a));
   if(shape.blocks)assert.equal(restored.blocks(a,b),shape.blocks(a,b));
   const p=a.clone(),q=a.clone(),x=b.clone(),y=b.clone();
   assert.equal(restored.project(p,x),shape.project(q,y));
   assert.deepEqual(p,q);assert.deepEqual(x,y);
 }
 return restored;
}
test('exact signed-zero, moving capsule, support-edge and rotated box descriptor',()=>{
 const c=capsule('shared',V(-0,.05,-.1),V(.05,.2,.1),.016,V(-.01,.04,-.1),V(.045,.18,.1));
 c.supportEdge=true;
 const b=box('shared',[0,.1,-0],[.36,.22,.19],.43);
 b.bounds.expandByScalar(.002);
 const [u,v]=[c,b].map(roundTrip);
 assert.equal(u.segment.a.x,-0);
 assert.equal(u.supportEdge,true);
 assert.equal(v.id,u.id); // no id-based deduplication
 const modified=capsule('bad',V(),V(.1,0,0),.03);
 modified.segment.b.x=.5;
 assert.equal(describeCollider(modified),null);
 const custom=box('custom',[0,0,0],[.2,.2,.2]);custom.project=()=>true;
 assert.equal(describeCollider(custom),null);
 assert.equal(describeCollider({id:'fake',bounds:b.bounds,project:()=>true}),null);
 assert.throws(()=>restoreCollider({version:2,type:'box'}));
});
test('compound retains actual authored component order, transformed disk and native projections',()=>{
 const pivot=new T.Group(),parent=new T.Group(),parts=new T.Group();
 parent.position.set(.05,.12,-.08);parent.rotation.set(.1,-.15,.11);parent.add(pivot);
 pivot.rotation.set(.1,.37,-.08);pivot.position.set(.02,.03,.04);
 pivot.scale.set(1.08,.92,1.17);pivot.add(parts);
 const cube=new T.Mesh(new T.BoxGeometry(.22,.1,.2));
 cube.position.set(-.035,.06,.02);parts.add(cube);
 const disk=new T.Mesh(new T.CircleGeometry(.13,18));
 disk.rotation.set(-1.35,.2,.1);disk.position.set(.03,.14,.01);
 disk.scale.set(.91,1.12,1);parts.add(disk);
 const shape=authoredCollider('compound',pivot,parts);
 const desc=describeCollider(shape);
 assert.deepEqual(desc.components.map(c=>c.type),['box','disk']);
 assert.equal(desc.components[1].planes.length,20);
 roundTrip(shape);
 pivot.position.x+=.036;pivot.rotation.y-=.31;shape.refresh();
 roundTrip(shape);
 assert.notDeepEqual(describeCollider(shape).matrix,desc.matrix);
});
test('known garment and quilt cover exact cells, including empty; duplicate scene colliders retained',()=>{
 const surface=garmentSurface(add=>{
   add(.001,.1,.001);add(.002,.2,.003);add(-.021,.3,.021);add(.04,.44,-.05);
 });
 surface.id='quilt';
 const restored=roundTrip(surface);
 assert.equal(restored.samples,4);
 assert.equal(describeCollider(restored).cells.length,3);
 roundTrip(garmentSurface(()=>{}));
 const catalog={bed:{center:[0,0,0],size:[1.8,1.2,2.2]},mattress:{center:[0,.2,0],size:[1.65,.2,2.2]}};
 const shapes=collisionShapes(catalog,{bed:[.1,0,.2,.19],mattress:[.1,.2,.2,.19]});
 const output=wire(shapes.map(describeCollider)).map(restoreCollider);
 assert.equal(output.length,shapes.length);
 assert.deepEqual(output.map(x=>[x.id,!!x.supportEdge]),shapes.map(x=>[x.id,!!x.supportEdge]));
 assert.deepEqual(output.map(describeCollider),shapes.map(describeCollider));
});

function mesh(id,x=0,y=0){
 const m=panel({id,width:.16,length:.16,pitch:.031,center:[x,y,0],material:PRESETS.cotton});
 m.contacts={};m.contactNodes={};
 return m;
}
const copy=m=>unpack(wire(pack(m)));
function motion(m,i){
 // Change the sweep geometry and its spatial order drastically.
 for(let j=0;j<m.p.length;j++){
   const u=m.uv[j][0]-.08,v=m.uv[j][1]-.08;
   const sign=m.id==='a'?1:-1;
   m.prev[j].set(sign*v,.004+sign*.004*Math.sin(u*45+i),u);
   m.p[j].copy(m.prev[j]);
   m.p[j].y+=sign*.0025*Math.cos(j+i);
 }
 m.contacts={};m.contactNodes={};
}
const report=r=>{const {trial,...rest}=r;return rest;};
test('midstream exact hierarchy order survives fresh-process handover and repeated native contact',()=>{
 const a=mesh('a',0,.01),b=mesh('b',.007,0);
 // The first tree orders are fixed by this original layout.
 assert.equal(exportContactOrder(a),null);
 softContacts([a,b],constraints,H,null,{});
 const old=[a,b].map(exportContactOrder);
 assert.ok(old.every(o=>o.triangles.length&&o.edges.length));
 [a,b].forEach(m=>motion(m,1));
 const fresh=[a,b].map(copy);
 // A fresh hierarchy built on the new shape would not be the same order.
 const independent=[a,b].map(copy);softContacts(independent,constraints,H,null,{},undefined,true);
 assert.ok(independent.some((m,i)=>JSON.stringify(exportContactOrder(m).triangles)!==JSON.stringify(old[i].triangles)));
 old.forEach((order,i)=>importContactOrder(fresh[i],constraints,wire(order)));
 assert.deepEqual(fresh.map(exportContactOrder),old);
 let contacts=0;
 for(let i=0;i<5;i++){
   for(const m of [...[a,b],...fresh])motion(m,i+2);
   const x=softContacts([a,b],constraints,H,null,{});
   const y=softContacts(fresh,constraints,H,null,{});
   assert.deepEqual(report(x),report(y));contacts+=x.vertexFace+x.edgeEdge;
   assert.deepEqual(fresh.map(m=>m.p),[a,b].map(m=>m.p));
   assert.deepEqual(fresh.map(m=>m.contactNodes),[a,b].map(m=>m.contactNodes));
   assert.deepEqual(fresh.map(exportContactOrder),[a,b].map(exportContactOrder));
 }
 assert.ok(contacts>0);
 const bad=wire(old[0]);bad.triangles[1]=bad.triangles[0];
 assert.throws(()=>importContactOrder(a,constraints,bad),/topology/);
 assert.deepEqual(exportContactOrder(a),old[0]);
 const wrong=mesh('a');wrong.faces=wrong.faces.slice().reverse();
 assert.throws(()=>importContactOrder(wrong,constraints,old[0]),/topology/);
 importContactOrder(a,constraints,null);assert.equal(exportContactOrder(a),null);
});
test('capsule-only first tree and full ordered cloth step transfer preserve mechanics',()=>{
 const a=panel({id:'panel',width:.24,length:.24,pitch:.025,center:[0,.2,0],material:PRESETS.jersey});
 const support=capsule('edge',V(-.12,.19,0),V(.12,.19,0),.012);support.supportEdge=true;
 projectCapsules(a,[support],constraints(a).inv,H);
 const order=exportContactOrder(a);
 assert.ok(order.triangles.length&&order.edges.length);
 const b=copy(a);importContactOrder(b,constraints,wire(order));
 const terrain=[support,box('floor',[0,.08,0],[.4,.1,.4],.02)];
 const received=wire(terrain.map(describeCollider)).map(restoreCollider);
 // Fixed-step physical equality is tested without a renderer or live room.
 const x=stepCloth([a],terrain,[],[],{adaptive:false});
 const y=stepCloth([b],received,[],[],{adaptive:false});
 assert.deepEqual(x,y);assert.deepEqual(a.p,b.p);assert.deepEqual(a.prev,b.prev);
 assert.deepEqual(exportContactOrder(a),exportContactOrder(b));
});
