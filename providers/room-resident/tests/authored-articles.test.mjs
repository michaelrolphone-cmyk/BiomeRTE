import {test} from 'node:test';
import catalog from '../web/objects.json' with {type:'json'};
import {Workshop} from '../web/textile_shop.js';
import assert from 'node:assert/strict';
import {Sheet,initialSheet,H,collisionShapes,capsule} from '../web/room_fabric.js';
import {V,cut,mass,pack,unpack} from '../web/textile_mesh.js';
import {makeShell,shellEnergy} from '../web/textile_shell.js';
import {softContacts} from '../web/textile_contact.js';
import {stepCloth,constraints} from '../web/textile_physics.js';

const near=(a,b,eps=1e-10)=>assert.ok(Math.abs(a-b)<=eps,`${a} != ${b}`);
const kg=s=>s.inv.reduce((m,k)=>m+1/k,0);
function quilt(){
 const {id,material,uv,faces,p,prev}=new Sheet();
 return {id,root:id,material,uv,faces,p,prev,referenceP:initialSheet(),revision:0};
}
test('authored quilt fringe has no self-contact impulse at its reference pose',()=>{
 const m=quilt(),s=constraints(m),prior=structuredClone(pack(m));
 const report=softContacts([m],constraints,H);
 assert.equal(report.normalImpulseNs,0);
 assert.deepEqual(pack(m),prior);
 near(shellEnergy(s,H).membraneJ,0);
 for(let i=0;i<4;i++){
   const r=stepCloth([m],[],[],[]);
   assert.equal(r.unresolvedJ,0);
   const e=shellEnergy(s,m.stepSeconds);
   near(e.membraneJ+e.bendingJ,0);
 }
});
test('preloaded material cannot close further, and reopening restores the full barrier',()=>{
 const {material}=quilt(),r=material.thickness;
 const p=[V(0,r/2,0),V(-1,0,-1),V(1,0,-1),V(0,0,1)];
 const m={id:'test',material,p,prev:p.map(v=>v.clone()),referenceP:p.map(v=>v.clone()),faces:[[1,2,3]]};
 const state=()=>({inv:[1,0,0,0]});
 for(const y of [r/2,2*r]){
   m.prev[0].y=y;m.p[0].y=-r;
   assert.equal(softContacts([m],state,H).vertexFace,1);
   near(m.p[0].y,Math.min(y,r));
 }
 // Starting with the same gap but a different reference surface still
 // enforces the full barrier, even at zero initial speed.
 m.referenceP[0].y=2*r;
 m.p[0].y=m.prev[0].y=r/2;
 assert.equal(softContacts([m],state,H).vertexFace,1);
 near(m.p[0].y,r);
});
test('isometric mass, velocity and relaxed strain survive authored cuts and JSON reload',()=>{
 const m=quilt(),velocity=V(.02,-.015,.01);
 m.stepSeconds=H/4;
 for(let i=0;i<m.p.length;i++)m.prev[i].addScaledVector(velocity,-m.stepSeconds);
 const s=makeShell(m);
 near(kg(s),mass(m));
 const styled={...m,fit:{width:.55,length:2,scale:1.2,anchoring:false}};
 const resized=makeShell(styled);
 near(kg(resized),mass(m));
 near(resized.tris[0].A,s.tris[0].A*.55*2*1.2**2);
 m.relaxedStrain.fill(.013);
 const before=structuredClone(pack(m));
 const parts=cut(m,V(-3,.6,-.98),V(-.7,.6,-.98),V(0,1,0),.5,()=>'scrap');
 assert.equal(parts.length,2);
 assert.deepEqual(pack(m),before);
 near(parts.reduce((n,q)=>n+mass(q),0),mass(m));
 for(const a of parts){
   const child=unpack(JSON.parse(JSON.stringify(pack(a)))),shell=makeShell(child);
   near(kg(shell),mass(child));
   assert.ok(shell.tris.every(f=>f.q.every(q=>q===.013)));
   assert.equal(child.referenceP.length,child.p.length);
   for(let i=0;i<child.p.length;i++){
     near(child.p[i].distanceTo(child.referenceP[i]),0);
     near(child.p[i].clone().sub(child.prev[i]).divideScalar(child.stepSeconds).distanceTo(velocity),0);
   }
 }
});


test('migration diagnoses incompatible bed supports and defers legacy grabs without moving articles',()=>{
 const s=new Sheet(),prior=s.p.map(v=>v.toArray());
 const candidate=s.workshopCandidate('cloth-3',collisionShapes(catalog,{}));
 near(candidate.energy.membraneJ+candidate.energy.bendingJ,0);
 assert.equal(candidate.piece,null);
 assert.ok(candidate.overlaps.mattress.nodes>0&&candidate.overlaps.pillow.nodes>0);
 const point=s.p[17];
 assert.equal(s.workshopCandidate('cloth-3',[capsule('resident',point,point,.01)]).piece,null);
 assert.ok(s.grab([.45,.27],s.at([.45,.27])));
 const held=s.grip;
 const waiting=s.workshopCandidate('cloth-3',[]);
 assert.deepEqual(waiting.issues,['active-grip']);
 assert.equal(waiting.piece,null);
 assert.equal(s.grip,held);
 assert.deepEqual(s.p.map(v=>v.toArray()),prior);
});

test('a compatible detached article is a Workshop mesh with its original geometry and history',()=>{
 const s=new Sheet();
 for(const v of s.prev)v.y+=.0001;
 const {piece,massKg,issues}=s.workshopCandidate('cloth-8',[]);
 assert.deepEqual(issues,[]);
 const w=new Workshop({epoch:'q',seq:0,serial:8,pieces:[piece],tools:[],holds:{},seams:[],events:[]});
 const m=w.piece('cloth-8');
 near(kg(constraints(m)),massKg);
 assert.deepEqual(m.p,s.p);assert.deepEqual(m.prev,s.prev);
 assert.deepEqual(m.faces,s.faces);assert.deepEqual(m.uv,s.uv);
 w.step({},[],null,0,'');
 assert.ok(m.p[0].y<s.p[0].y);
 assert.ok(w.observation.integration.checked);
 assert.equal(w.observation.integration.unresolvedJ,0);
 assert.deepEqual(s.p,initialSheet());
});

test('the authored fringe survives floor impact without ratcheting open its short local edges',()=>{
 const m=quilt(),s=constraints(m),release=shellEnergy(s,H).totalJ;
 let touches=0;
 for(let i=0;i<12;i++){
   const report=stepCloth([m],[],[],[]);
   assert.equal(report.checked,true);
   if(m.contacts.floor)touches++;
   assert.ok(shellEnergy(s,m.stepSeconds).totalJ<=release);
 }
 assert.ok(touches>0);
});
