import {test} from 'node:test';import assert from 'node:assert/strict';
import {support} from '../web/cloud-shorts-pattern.js';
import {bodyMeasurements} from '../web/pattern-sections.js';
test('a convex material support does not detour across the medial leg when the centre tangent reverses',()=>{
 const centre=[.0044,.708,-.094],end=[-.1354,.708,.0027];
 const arc=Array.from({length:96},(_,i)=>{const t=i/95,angle=Math.PI*t;return [-.068+.069*Math.cos(angle),.708,.003-.093*Math.sin(angle)]});
 const path=support([centre,...arc,end],1);
 assert.deepEqual(path[0],centre);assert.deepEqual(path.at(-1),end);
 const chord=(q)=>(end[0]-centre[0])*(q[2]-centre[2])-(end[2]-centre[2])*(q[0]-centre[0]);
 assert.ok(path.slice(1,-1).every(q=>chord(q)>=-1e-14));
 assert.ok(path.length<arc.length+2);
 // Small perturbation of the actual raised seam does not reverse route.
 const p=support([[.0044,.708,-.0938],...arc,end],1);
 assert.ok(p.every(q=>q[2]<.004));
});
test('posed limb clearance changes only the initial material position, not the measured torso',()=>{
 // Rectangular torso and separate closely held limb, both exact triangle sections.
 const wall=(a,b)=>[[a,[a[0],2,a[2]],b],[b,[a[0],2,a[2]],[b[0],2,b[2]]]];
 const rect=(x0,x1,z0,z1)=>[...wall([x0,0,z0],[x1,0,z0]),...wall([x1,0,z0],[x1,0,z1]),...wall([x1,0,z1],[x0,0,z1]),...wall([x0,0,z1],[x0,0,z0])];
 const core=rect(-.1,.1,-.1,.1),arm=rect(.102,.14,-.05,.05),body=bodyMeasurements(core,0,arm);
 const raw=[.104,1,0],q=body.dressingPoint(raw,.0007);
 assert.ok(q[0]>.10035&&q[0]<.102);assert.equal(q[1],1);assert.equal(q[2],0);
 assert.deepEqual(body.dressingPoint([-.104,1,0],.0007),[-.104,1,0]);
 assert.equal(body.section(1,'torso').rx,.1);
});
