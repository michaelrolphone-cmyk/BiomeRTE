import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {bindOrientedClosedSkin} from '../web/textile_kinematic_surface.js';

function tetrahedron(){
 const p=[new Vector3(),new Vector3(1,0,0),new Vector3(0,1,0),new Vector3(0,0,1)];
 return {p,prev:p.map(v=>v.clone()),faces:[[0,2,1],[0,1,3],[0,3,2],[1,2,3]]};
}

test('moving signed poses share exact closure while measuring orientation each time',()=>{
 const body=bindOrientedClosedSkin(tetrahedron()),incident=body.contactIncident;
 const moving={...body,p:body.p.map(v=>v.clone().multiplyScalar(2))};
 bindOrientedClosedSkin(moving);
 assert.equal(moving.contactIncident,incident);
 assert.equal(moving.insideContactPoint(new Vector3(.5,.5,.5),1),true);
 assert.equal(body.insideContactPoint(new Vector3(.5,.5,.5),1),false);
 moving.p[3].z=-2;
 assert.throws(()=>bindOrientedClosedSkin(moving),/outward orientation/);
 moving.p[3].z=0;
 assert.throws(()=>bindOrientedClosedSkin(moving),/outward orientation/);
});

test('changed addresses, rows and vertex counts invalidate warm incidence',()=>{
 const body=bindOrientedClosedSkin(tetrahedron());
 const rebind=()=>{
   const old=body.contactIncident;
   bindOrientedClosedSkin(body);
   assert.notEqual(body.contactIncident,old);
   for(let i=0;i<body.p.length;i++)assert.deepEqual(body.contactIncident[i],body.faces.filter(f=>f.includes(i)));
 };
 body.faces[0].push(body.faces[0].shift());
 rebind();
 body.faces[0]=body.faces[0].slice();
 rebind();
 assert.equal(body.contactIncident[0][0],body.faces[0]);
 body.p.push(new Vector3());body.prev.push(new Vector3());
 rebind();
 body.p.length=3;
 assert.throws(()=>bindOrientedClosedSkin(body),/vertex/);
});

test('a flipped face or an opened boundary cannot reuse an accepted closed surface',()=>{
 const body=bindOrientedClosedSkin(tetrahedron());
 body.faces[0].reverse();
 assert.throws(()=>bindOrientedClosedSkin(body),/consistently oriented/);
 body.faces[0].reverse();
 body.faces.pop();
 assert.throws(()=>bindOrientedClosedSkin(body),/closed surface/);
});
