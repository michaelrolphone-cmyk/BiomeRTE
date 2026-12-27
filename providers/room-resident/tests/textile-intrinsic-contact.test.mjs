import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';import {intrinsicContactGraph} from '../web/textile_intrinsic_contact.js';
const V=(...a)=>new Vector3(...a),material={thickness:.01};
const mesh=id=>({id,material,referenceP:[V(0,0,0),V(.003,0,0),V(0,.003,0)],faces:[[0,1,2]]});
test('local material path distinguishes sewn adjacent material from superimposed disconnected fabric',()=>{
 const a=mesh('a'),b=mesh('b'),h={a,aIds:[1],b,bIds:[0,1,2],weights:[1,-1,0,0]};
 assert.equal(intrinsicContactGraph([a,b],[]).witness(h,.01),Infinity);
 const seam={boundaryJoin:true,slack:0,a:{id:'a',binding:{f:[0],w:[1]}},b:{id:'b',binding:{f:[0],w:[1]}}};
 assert.equal(intrinsicContactGraph([a,b],[seam]).witness(h,.01),.003);
 assert.equal(intrinsicContactGraph([a,b],[seam]).witness(h,.002),Infinity);
 seam.boundaryJoin=false;assert.equal(intrinsicContactGraph([a,b],[seam]).witness(h,.01),Infinity);
});
test('continuous material path crosses the middle of a genuinely sewn edge, not the distant endpoints',()=>{
 const a={id:'left',material,referenceP:[V(0,0,0),V(1,0,0),V(.5,.003,0)],faces:[[0,1,2]]},b={id:'right',material,referenceP:[V(0,0,0),V(1,0,0),V(.5,-.003,0)],faces:[[0,1,2]]};
 const h={a,aIds:[2],b,bIds:[0,1,2],weights:[1,0,0,-1]};
 const seams=[0,1].map(i=>({boundaryJoin:true,slack:0,a:{id:'left',binding:{f:[i],w:[1]}},b:{id:'right',binding:{f:[i],w:[1]}}}));
 assert.ok(intrinsicContactGraph([a,b],seams).witness(h,.01)<=.006000000000001);
 assert.equal(intrinsicContactGraph([a,b],seams).witness(h,.005),Infinity);
 assert.equal(intrinsicContactGraph([a,b],[]).witness(h,.01),Infinity);
});
