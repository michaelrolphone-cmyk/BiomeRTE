// Run from the candidate provider directory with the reference provider as argv[2].
// Keep all inputs, including Vector3 prototypes, in one runtime.
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import assert from 'node:assert/strict';
import {PRESETS} from '../web/textile_presets.js';
import {panel,V} from '../web/textile_mesh.js';
import {H,capsule} from '../web/room_fabric.js';
import * as opt from '../web/textile_contact.js';
if(!process.argv[2])throw Error('Expected reference provider directory');
const old=await import(pathToFileURL(resolve(process.argv[2],'web/textile_contact.js')));
if(old.softContacts===opt.softContacts)throw Error('Supply a separate reference');
let seed=65401;
const rand=()=>((seed=Math.imul(1664525,seed)+1013904223>>>0)/2**32-.5);
const make=i=>{
 const m=panel({id:'L'+i,material:PRESETS.jersey,width:.15,length:.15,center:[0,.13+i*.001,0],pitch:.017});
 m.inv=m.p.map(()=>1);m.contacts={};m.contactNodes={};
 return m;
};
let total=0;
for(let scenario=0;scenario<10;scenario++){
 const sets=[[0,1].map(make),[0,1].map(make)];
 for(let frame=0;frame<8;frame++){
   let trial={};
   for(let i=0;i<2;i++)for(let v=0;v<sets[0][i].p.length;v++){
     const dx=rand()*.0005,dy=rand()*.00035,dz=rand()*.0005;
     for(const set of sets){
       let m=set[i];m.prev[v].copy(m.p[v]);m.p[v].add(V(dx,dy,dz));
     }
   }
   for(let k=0;k<6;k++){
     const v=(rand()+.5)*100|0,dy=rand()*.006;
     const shaft=capsule("hand",V(-.03,.16,.01),V(.03,.16,.01),.0298);
     const results=sets.map((set,j)=>{
       const lib=j?opt:old;
       set[1].p[v].y+=dy;
       const part=(frame%3===1)?new Set([set[1]]):null;
       const a=lib.softContacts(set,x=>x,H,null,trial,part);
       const b=lib.projectCapsules(set[0],[shaft],set[0].inv,H);
       return [a,b];
     });
     assert.deepEqual(results[0],results[1]);
     assert.deepEqual(sets[0],sets[1]);total++;
   }
   if(frame%2)sets.forEach(set=>set.reverse());
 }
}
console.log(total,'matched');
