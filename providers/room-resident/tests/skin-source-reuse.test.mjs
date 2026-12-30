import test from 'node:test';
import assert from 'node:assert/strict';
import {posedBodySurface,posedSkinUnitM} from '../web/textile_kinematic_surface.js';
test('accepted skin source stays immutable through rejected proposal and exact retry',()=>{
 const B=new Float32Array(36);for(let i=0;i<3;i++){B[12*i]=i;B[12*i+1]=i%2;}
 const it={id:'test',o:{visible:true,geometry:{index:{array:new Uint32Array([2,0,1])}}}};
 const sim={fabric:{B,base:[[it,3]]}},material={thickness:.0003};
 let s=posedBodySurface(sim,[],material),prior=s.source;
 const original=[...prior].map(([k,p])=>[k,p.clone()]);
 B[0]=.3;s=posedBodySurface(sim,[],material,prior,s);const rejected=s.source;
 assert.notEqual(prior,rejected);assert.deepEqual([...prior],original);
 B[0]=.4;s=posedBodySurface(sim,[],material,prior,s);
 assert.equal(rejected,s.source);assert.deepEqual([...prior],original);
 assert.equal(s.prev[s.global.get(0)].x,0);assert.equal(s.p[s.global.get(0)].x,B[0]*posedSkinUnitM);
 prior=s.source;B[0]=.5;s=posedBodySurface(sim,[],material,prior,s);
 assert.notEqual(s.source,prior);assert.equal(prior.get(0).x,Math.fround(.4)*posedSkinUnitM);
 assert.equal(s.prev[s.global.get(0)].x,prior.get(0).x);
});
