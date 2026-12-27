import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {staticSelfIntersections} from '../web/textile_static_contact.js';
import {PRESETS} from '../web/textile_presets.js';
const V=(...x)=>new Vector3(...x);
const surface=(id,p,faces=[[0,1,2]])=>({id,p,prev:p.map(v=>v.clone()),faces,material:PRESETS.cotton});
test('actual self audit distinguishes proper crossings, separated layers, and coplanar overlap',()=>{
 const a=surface('a',[V(-1,0,-1),V(1,0,-1),V(0,0,1)]);
 const b=surface('b',[V(0,-1,0),V(.2,1,0),V(-.2,1,0)]);
 assert.equal(staticSelfIntersections([a,b]).proper,1);
 b.p.forEach(p=>p.y+=3);b.prev=b.p.map(p=>p.clone());
 assert.equal(staticSelfIntersections([a,b]).pairs,0);
 const c=surface('c',[V(-.2,0,-.2),V(.2,0,-.2),V(0,0,.2)]);
 const overlap=staticSelfIntersections([a,c]);assert.equal(overlap.proper,0);assert.equal(overlap.coplanar,1);
});
test('shared adjacent material edges do not become proper self intersections',()=>{
 const a=surface('joined',[V(0,0,0),V(1,0,0),V(0,1,0),V(1,1,0)],[[0,1,2],[1,3,2]]);
 const s=staticSelfIntersections([a]);assert.equal(s.proper,0);assert.equal(s.coplanar,0);
});
