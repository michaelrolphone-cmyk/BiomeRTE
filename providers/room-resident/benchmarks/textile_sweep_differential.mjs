// From candidate provider: node benchmarks/textile_sweep_differential.mjs /path/to/reference
// Exercise revision invalidation as well as repeated projection onto a fixed
// sweep. Compare the complete mutable state and both ordered witness reports.
import assert from 'node:assert/strict';
import {PRESETS} from '../web/textile_presets.js';
import {panel,V} from '../web/textile_mesh.js';
import {H} from '../web/room_fabric.js';
import * as opt from '../web/textile_contact.js';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
if(!process.argv[2])throw Error('Expected reference provider path');
const ref=await import(pathToFileURL(resolve(process.argv[2],'web/textile_contact.js')));
assert.notEqual(opt.kinematicSurfaceContacts,ref.kinematicSurfaceContacts);
let seed=65401;
const rand=()=>((seed=Math.imul(1664525,seed)+1013904223>>>0)/2**32-.5);
const make=i=>{
 const m=panel({id:'L'+i,material:PRESETS.jersey,width:.15,length:.15,center:[0,.13+i*.00031,0],pitch:.017});
 m.inv=m.p.map(()=>1);m.contacts={};m.contactNodes={};
 return m;
};
const sets=[0,1].map(()=>[make(0),Object.assign(make(1),{kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:0})]);
let n=0,hit=0;
for(let frame=0;frame<18;frame++){
 const move=frame%3===0;
 for(let i=0;i<(move?2:1);i++)for(let j=0;j<sets[0][i].p.length;j++){
   const d=V(rand()*.0004,rand()*.0006,rand()*.0004);
   for(const set of sets){
     set[i].prev[j].copy(set[i].p[j]);set[i].p[j].add(d);
   }
 }
 if(move)sets.forEach(set=>set[1].sweepRevision++);
 for(const collectOnly of [true,false]){
   const reports=sets.map(([m,b],j)=>(j?opt:ref).kinematicSurfaceContacts([m],x=>x,b,H,{collectOnly,collectActive:true}));
   assert.deepEqual(reports[0],reports[1]);assert.deepEqual(sets[0],sets[1]);
   n++;hit+=reports[0].vertexFace+reports[0].edgeEdge;
 }
}
assert.ok(hit>0);
console.log(JSON.stringify({calls:n,contacts:hit,revisions:sets[0][1].sweepRevision}));

// Alternate a single wide axis, a small sphere, and a multi-axis query.
// Building the first tree in capsule contact must not reorder a later
// soft self or interlayer solve. Include both shorter and longer sweeps.
const {capsule}=await import('../web/room_fabric.js');
const cloth=[0,1].map(()=>[make(0),make(1)]);
let matched=0;
for(let i=0;i<32;i++){
 const a=V(.012*Math.cos(i),.13,-.11),b=i%3===1?a.clone():V(0,.13,.11);
 const shape=capsule('axis',a,b,i%2?.006:.061,a.clone().add(V(0,.03,0)),b.clone().add(V(0,.03,0)));
 const shapes=i%4?[shape]:[shape,capsule('other',V(.03,.12,0),V(.04,.12,0),.012)];
 const reports=cloth.map((ms,j)=>{
   const lib=j?opt:ref,m=ms[0];
   for(const x of ms)for(let k=0;k<x.p.length;k++){
     x.prev[k].copy(x.p[k]);x.p[k].x+=.0001*Math.sin(i+k);
   }
   const combined=lib.projectCapsules(m,shapes,m.inv,H,undefined,i%5===0);
   const soft=lib.softContacts(ms,x=>x,H,null,{},undefined,i%7===0);
   return [combined,soft];
 });
 assert.deepEqual(reports[0],reports[1]);assert.deepEqual(cloth[0],cloth[1]);matched++;
}
console.log(JSON.stringify({mixedSweeps:matched}));
