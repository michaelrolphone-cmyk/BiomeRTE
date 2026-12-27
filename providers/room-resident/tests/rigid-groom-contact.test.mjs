import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {hairPinch} from '../web/portrait_hair.js';

const guide=()=>({m:3,p:[0,-5,0,0,5,0,0,15,0],radius:[1,1,1]});
function hand(x=-2,y=0,z=2){
  const thumb=new Vector3(x,y,0),index=new Vector3(z,y,0);
  return {thumb,index,probes:[thumb,index].map(p=>({tip:true,r:1.2,p}))};
}

test('hair must overlap both opposed solved pads on the same segment',()=>{
  const g=guide(),contact=hairPinch(hand(),g);
  assert.equal(contact.id,1);
  assert.equal(contact.t,.5);
  assert.deepEqual(contact.mid.clone().add(contact.offset).toArray(),g.p.slice(3,6));
  assert.equal(hairPinch(hand(-2,0,7),g),null);
  assert.equal(hairPinch(hand(1,0,2),g),null);
  assert.equal(hairPinch(hand(-2,35,2),g),null);
  assert.equal(hairPinch({},g),null);
});

test('retained pinch slips off instead of jumping to a distant segment',()=>{
  const g=guide(),contact=hairPinch(hand(),g);
  assert.equal(hairPinch(hand(-2,10,2),g,contact),null);
  assert.equal(hairPinch(hand(-2,10,2),g).id,2);
  assert.equal(hairPinch(hand(-2,.15,2),g,contact).t,contact.t);
});
