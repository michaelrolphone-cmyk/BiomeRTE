// Differential checks against the existing threaded broad phase and the
// full trial-witness CCD path. No independent approximation of contact.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {V,panel} from '../web/textile_mesh.js';
import {capsule,H} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {projectCapsules,softContacts} from '../web/textile_contact.js';

test('swept masks retain exact face/edge order across moving, reordered and rolled-back sweeps',()=>{
 const make=()=>{
   const m=panel({id:'sheet',width:.24,length:.24,pitch:.025,center:[0,1,0],material:PRESETS.jersey});
   m.inv=m.p.map(()=>1);m.contacts={};m.contactNodes={};
   return m;
 };
 const a=make(),b=make();
 // Non-segment colliders have no capsule response. Padding the input
 // exceeds the cache budget and forces the original tree traversal.
 const padding=new Array(512).fill({});
 const sphere=capsule('tip',V(.011,1,.011),V(.011,1,.011),.012);
 const shaft=x=>capsule('arm',V(x,1.02,-.14),V(x,1.02,.14),.017,
   V(x-.016,.96,-.14),V(x-.016,.96,.14));
 const reference=make();
 let hits=0,witnesses=0;
 for(const [i,shapes] of [[sphere,{}],[sphere,shaft(0)],[shaft(0),sphere],
   [shaft(0),sphere],[shaft(.08),shaft(-.06)],[shaft(.9),sphere],[sphere,shaft(0)]].entries()){
   for(const m of [a,b]){
     if(i===5)m.faces=m.faces.slice().reverse();
     for(let j=0;j<m.p.length;j++){
       m.prev[j].copy(reference.p[j]);
       m.p[j].copy(m.prev[j]);m.p[j].y+=.012*Math.sin(j+i);
     }
   }
   // Frozen sweeps repeat the same mask while the narrow phase must
   // still use the current endpoint positions and live displacements.
   for(const collect of [true,true,false]){
     const run=(m,list)=>{
       const touches=[];
       const report=projectCapsules(m,list,m.inv,H,(id,other)=>touches.push([id,other]),collect);
       return {report,touches};
     };
     const got=run(a,shapes),expected=run(b,shapes.concat(padding));
     assert.deepEqual(got,expected);assert.deepEqual(a,b);
     hits+=got.touches.length;witnesses+=got.report.witnesses.length;
   }
   const follow=m=>softContacts([m],x=>x,H);
   assert.deepEqual(follow(a),follow(b));assert.deepEqual(a,b);
 }
 assert.ok(hits>0&&witnesses>0);
});

test('uncached edge CCD agrees with the complete trial witness on closing, grazing and degenerate pairs',()=>{
 const mesh=(id,p)=>({id,p,prev:p.map(v=>v.clone()),inv:[1,1],edges:[{a:0,b:1}],faces:[],material:PRESETS.cotton});
 let hits=0,misses=0;
 for(const height of [.08,.002,0])for(const end of [.05,.0001,-.025])for(const skew of [.1,1e-10,0]){
   const run=trial=>{
     const a=mesh('a',[V(-.1,height,0),V(.1,height,0)]);
     const b=mesh('b',[V(0,0,-skew),V(0,0,skew)]);
     a.p[0].y=a.p[1].y=end;
     const report=softContacts([a,b],x=>x,H,null,trial);
     delete report.trial;
     return {a,b,report};
   };
   const got=run();
   assert.deepEqual(got,run({}));
   if(got.report.edgeEdge)hits++;else misses++;
 }
 assert.ok(hits&&misses);
});
