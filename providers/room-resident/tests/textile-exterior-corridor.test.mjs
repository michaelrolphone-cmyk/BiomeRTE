import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';
import {exteriorCorridor} from '../web/textile_static_contact.js';
const V=(...a)=>new Vector3(...a),material={thickness:.01};
test('closed solid blocks exterior path from inside; clear corridor has physical tube clearance',()=>{
 const p=[V(0,0,0),V(1,0,0),V(0,1,0),V(0,0,1)],faces=[[0,2,1],[0,1,3],[0,3,2],[1,2,3]],body={id:"tetra",p,prev:p,faces,material};
 assert.equal(exteriorCorridor(body,V(.1,.1,.1),V(.1,-1,.1),.01).clear,false);
 assert.equal(exteriorCorridor(body,V(-.1,.1,.1),V(-.1,-1,.1),.01).clear,true);
 assert.equal(exteriorCorridor(body,V(-.001,.1,.1),V(-.001,-1,.1),.01).clear,false);
});
