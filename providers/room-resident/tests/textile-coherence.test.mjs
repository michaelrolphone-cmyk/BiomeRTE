// Persistent broad phase and trial-local witness invariants.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {PRESETS} from '../web/textile_presets.js';
import {softContacts,projectCapsules} from '../web/textile_contact.js';
import {capsule,H} from '../web/room_fabric.js';

const V=(...xyz)=>new Vector3(...xyz);
const fixed={...PRESETS.cotton,thickness:.002};
function body(id,p,faces=[],inverse=1){
 return {id,p,prev:p.map(q=>q.clone()),faces,inv:p.map(()=>inverse),contacts:{},material:fixed};
}
const plane=()=>body('table',[V(-1,0,-1),V(1,0,-1),V(0,0,1)],[[0,1,2]],0);
const solve=(meshes,trial)=>softContacts(meshes,m=>m,H,undefined,trial);
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-10,a+' vs '+b);

test('fat bounds admit no false touch, then catch a new contact within padding and after a distant refit',()=>{
 const face=plane(),q=body('q',[V(0,.003,0)]);
 const trial={};
 assert.equal(solve([q,face],trial).vertexFace,0);
 q.p[0].y=.0015;
 assert.equal(solve([q,face],trial).vertexFace,1);
 near(q.p[0].y,.002);
 for(const x of [...face.p,...face.prev])x.x+=4;
 q.p[0].y=-.1;
 assert.equal(solve([q,face],{}).vertexFace,0);
 q.p[0].x=q.prev[0].x=4;
 assert.equal(solve([q,face],{}).vertexFace,1);
 near(q.p[0].y,.002);
});

test('a separating vertex-face query can turn into a hit within the same trial',()=>{
 // Tilt the plane to overlap the point AABB even at t=0.
 const f=plane(),q=body('sample',[V(0,.003,0)]);
 for(const v of [...f.p,...f.prev])v.y=v.x*.2;
 const trial={};
 q.p[0].y=.0032;
 assert.equal(solve([q,f],trial).vertexFace,0);
 q.p[0].y=.0018;
 const fresh=body('sample',[q.prev[0].clone()]);
 fresh.p[0].copy(q.p[0]);
 const hit=solve([q,f],trial),expected=solve([fresh,f]);
 assert.equal(hit.vertexFace,1);
 assert.deepEqual(q.p,fresh.p);
 assert.equal(hit.normalImpulseNs,expected.normalImpulseNs);
 // A new trial can begin on the opposite side, inside the old bounds.
 q.prev[0].y=-.0021;q.p[0].set(0,-.0018,0);
 assert.equal(solve([q,f],{}).vertexFace,1);
 assert.ok(q.p[0].y<-.0018);
});

test('owner order reversal preserves exactly one edge pair and a replaced topology is not queried',()=>{
 const a=body('a',[V(-.1,.003,0),V(.1,.003,0)]),b=body('b',[V(0,0,-.1),V(0,0,.1)]);
 a.edges=b.edges=[{a:0,b:1}];
 for(const meshes of [[a,b],[b,a],[a,b]]){
   a.p.forEach(v=>v.y=.001);b.p.forEach(v=>v.y=0);
   assert.equal(solve(meshes,{}).edgeEdge,1);
   near(a.p[0].y-b.p[0].y,.002);
 }
 a.faces=[];a.edges=[];a.p.forEach(v=>v.y=.001);
 assert.equal(solve([a,b],{}).edgeEdge,0);
});

test('exceeding sparse pair storage streams every dense candidate exactly once',()=>{
 const f=plane(),q=body('points',Array.from({length:3},()=>V(0,.002,0)));
 f.faces=Array.from({length:128},()=>[0,1,2]);
 q.p.forEach(v=>v.y=.001);
 const r=solve([q,f],{});
 assert.equal(r.vertexFace,3);
 for(const v of q.p)near(v.y,.002);
 // Only the last triangle actually covers the point. Its bounds overlap
 // like the others, so a truncated list would miss the only true contact.
 const offset=[V(-1,0,-1),V(1,0,-1),V(1,0,.5)];
 f.p.push(...offset);f.prev.push(...offset.map(p=>p.clone()));f.inv.push(0,0,0);
 f.faces=[...Array.from({length:127},()=>[3,4,5]),[0,1,2]];
 q.p.forEach(v=>v.y=.001);
 assert.equal(solve([q,f],{}).vertexFace,3);
});

test('capsule projection on a second mesh cannot overwrite the first mesh broad phase',()=>{
 const a=plane(),b=plane(),probe=body('sample',[V(0,.003,0)]);
 solve([probe,a],{});
 const s=capsule('arm',V(0,.01,0),V(.1,.01,0),.02);
 projectCapsules(a,[s],a.inv,H);projectCapsules(b,[s],b.inv,H);
 probe.p[0].y=-.003;
 assert.equal(solve([probe,a],{}).vertexFace,1);
 near(probe.p[0].y,.002);
});

test('streamed dense traversal rechecks trial motion and can return to sparse contact',()=>{
 const face=plane(),q=body('probe',[V(0,.003,0)]);
 // A distant high-resolution owner changes only the storage path.
 const far=plane();far.id='far';
 for(const v of [...far.p,...far.prev])v.x+=10;
 far.faces=Array.from({length:1024},()=>[0,1,2]);
 assert.equal(solve([q,face],{}).vertexFace,0);
 for(const [start,end] of [[.0018,.0016],[.003,.001],[.003,.0031],[-.003,-.001]]){
   const trial={};
   q.prev[0].y=start;
   for(let pass=0;pass<3;pass++){
     q.p[0].set(0,end,0);
     const fresh=body('probe',[V(0,start,0)]);fresh.p[0].y=end;
     const expected=solve([fresh,plane()],{});
     const r=solve([q,face,far],pass?trial:undefined);
     assert.deepEqual(q.p,fresh.p);
     assert.equal(r.normalImpulseNs,expected.normalImpulseNs);
   }
 }
 q.prev[0].y=q.p[0].y=.001;
 assert.equal(solve([q,face],{}).vertexFace,1);
});

test('retained edge planes recheck both live endpoints before rejecting a closing sweep',()=>{
 // Non-parallel edges overlap in the three slabs but miss by > thickness.
 // Subsequent movement is below the cover pad, so the slot stays valid.
 function pair(){
   const a=body('a',[V(-.01,.0005,0),V(.01,.0045,0)]);
   const b=body('b',[V(0,0,-.01),V(0,0,.01)]);
   a.edges=b.edges=[{a:0,b:1}];
   return [a,b];
 }
 for(let side=0;side<2;side++)for(let vertex=0;vertex<2;vertex++){
   const meshes=pair(),trial={},fresh=pair();
   const query=(ms,t)=>softContacts(ms,m=>m,H,undefined,t,undefined,true,true);
   assert.equal(query(meshes,trial).witnesses.length,0);
   for(const step of [.0001,.0016]){
     for(const ms of [meshes,fresh]){
       const m=ms[side];
       m.p[vertex].y=m.prev[vertex].y+(side?step:-step);
     }
     const observed=query(meshes,trial),expected=query(fresh,{});
     assert.deepEqual(observed.witnesses,expected.witnesses);
     assert.equal(observed.witnesses.length,step<.001?0:1);
   }
   const w=query(meshes,trial).witnesses[0];
   assert.ok(w.toi>0&&w.toi<1);
   assert.deepEqual(w.aIds,[0,1]);assert.deepEqual(w.bIds,[0,1]);
 }
});
