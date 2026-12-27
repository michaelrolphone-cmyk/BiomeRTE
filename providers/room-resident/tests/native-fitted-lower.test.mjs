import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {referenceBoundaryAttachment} from '../web/native_fitted_lower.js';
const V=(...a)=>new Vector3(...a);
test('a real adjacent material boundary is attached by its reference geometry, not body coordinates',()=>{
 const p=[V(.1,0,.1),V(.2,0,.1),V(.1,.2,.1),V(.2,.2,.1)];
 const section={first:400,m:{id:'band',referenceP:p},ring:{rows:2,coarse:{uv:[[0,0],[1,0],[0,1],[1,1]]}}};
 const leg={id:'leg',referenceP:[V(0,.19,0),V(.3,.19,0),V(0,.19,.3),V(.3,.19,.3)],faces:[[0,1,2],[2,1,3]]};
 const result=referenceBoundaryAttachment(section,[leg]);
 assert.equal(result.evidence.boundary,1);assert.equal(result.links.length,2);
 assert.ok(Math.abs(result.evidence.meanM-.01)<1e-12);
 for(const [j,l] of result.links.entries()){assert.deepEqual(l.a.binding.f,[j+2]);assert.equal(l.b.id,'leg');assert.ok(Math.abs(l.b.binding.w.reduce((a,b)=>a+b)-1)<1e-12);assert.ok(Math.abs(l.slack-.01)<1e-12);}
});
