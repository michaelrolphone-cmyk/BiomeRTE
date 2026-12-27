import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';
import {exteriorCorridor} from '../web/textile_static_contact.js';
const V=(...a)=>new Vector3(...a),material={thickness:.01};
test('closed solid blocks exterior path from inside; clear corridor has physical tube clearance',()=>{
 const p=[V(0,0,0),V(1,0,0),V(0,1,0),V(0,0,1)],faces=[[0,2,1],[0,1,3],[0,3,2],[1,2,3]],body={id:"tetra",p,prev:p,faces,material};
 assert.equal(exteriorCorridor(body,V(.1,.1,.1),V(.1,-1,.1),.01).clear,false);
 assert.equal(exteriorCorridor(body,V(-.1,.1,.1),V(-.1,-1,.1),.01).clear,true);
 assert.equal(exteriorCorridor(body,V(-.001,.1,.1),V(-.001,-1,.1),.01).clear,false);
});
import {signedMaterialContactRows} from '../web/textile_static_contact.js';
test('open reversed normal retains real exterior thickness contact, not false solid penetration',()=>{
 const p=[V(-1,0,-1),V(1,0,-1),V(0,0,1)],body={id:'open',p,prev:p,faces:[[0,1,2]],material};
 const q=V(0,.005,0),surface={id:'cloth',p:[q],used:[0],gradient:(i,n)=>new Map([[i,n]])};
 const r=signedMaterialContactRows([surface],body,.01,(_,n)=>n,()=>.005,{verifyExterior:true});
 assert.equal(r.inside,0);assert.equal(r.exteriorClearance,1);assert.equal(r.rows.length,1);assert.ok(Math.abs(r.rows[0].depth-.005)<1e-15);assert.ok(r.rows[0].gradient.get(0).y>0);
});
import {materialPathClearance} from '../web/textile_static_contact.js';
test('continuous exact body path proves unchanged exterior membership but blocks entry into closed solid',()=>{
 const p=[V(0,0,0),V(1,0,0),V(0,1,0),V(0,0,1)],faces=[[0,2,1],[0,1,3],[0,3,2],[1,2,3]],body={id:"tetra",p,prev:p,faces,material};
 assert.equal(materialPathClearance(body,V(-.1,.1,.1),V(-.01,.1,.1),0).clear,true);
 assert.equal(materialPathClearance(body,V(-.1,.1,.1),V(.1,.1,.1),0).clear,false);
});
import {materialExteriorPath} from '../web/textile_static_contact.js';
test('actual connected material edge cannot prove an interior point exterior through a closed body',()=>{
 const p=[V(0,0,0),V(1,0,0),V(0,1,0),V(0,0,1)],faces=[[0,2,1],[0,1,3],[0,3,2],[1,2,3]],body={id:"tetra",p,prev:p,faces,material};
 const inside={p:[V(.1,.1,.1),V(-.1,.1,.1),V(-.1,.2,.1)],faces:[[0,1,2]]};
 assert.equal(materialExteriorPath(body,inside,0,.01,(_,n)=>n),false);
 const outside={p:[V(-.01,.1,.1),V(-.1,.1,.1),V(-.1,.2,.1)],faces:[[0,1,2]]};
 assert.equal(materialExteriorPath(body,outside,0,.01,(_,n)=>n),true);
});
