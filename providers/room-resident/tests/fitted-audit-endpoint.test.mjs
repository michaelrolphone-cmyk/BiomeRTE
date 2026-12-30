import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';import {retainAuditEndpoint,unchangedAuditEndpoint} from '../web/outfit-audit.js';
const m=()=>({id:'sample',revision:3,material:{name:'cotton'},p:[new Vector3(0,1,0),new Vector3(1,1,0),new Vector3(0,1,1)],faces:[[0,1,2]],prev:[],relaxedStrain:[0,0,0]});
const accepted={body:0,self:0,between:0,materialSites:new Map()};
test('exact current endpoint reuse only for unchanged actual geometry',()=>{
 const a=m(),r=retainAuditEndpoint([a],accepted);
 a.prev=[new Vector3(0,0,0)];a.relaxedStrain[0]=.02;
 assert.equal(unchangedAuditEndpoint(r,[a]),true);
 a.p[1].x+=.000000001;assert.equal(unchangedAuditEndpoint(r,[a]),false);
 a.p[1].x=1;assert.equal(unchangedAuditEndpoint(r,[a]),true);
 a.faces[0][1]=2;assert.equal(unchangedAuditEndpoint(r,[a]),false);
 a.faces[0][1]=1;a.revision++;assert.equal(unchangedAuditEndpoint(r,[a]),false);
 assert.equal(retainAuditEndpoint([a],{...accepted,body:1}),null);
});
