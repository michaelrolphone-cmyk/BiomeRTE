import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {contactField,supportedWork,restoreSeparation,fittedSupport} from '../web/fitted_support.js';

const v=(x=0,y=0,z=0)=>new Vector3(x,y,z);
const prior=[v(),v(1),v(0,1)];
const graph={inv:[1,1,1],neighbors:[[1,2],[0,2],[0,1]],edges:[{a:0,b:1,materialLength:1,materialCompression:1,materialElastic:1,materialHardening:1}]};
const contacts=new Map([[0,[{normal:v(0,0,1),bodyTravel:v(0,0,.01),impulseNs:1}]]]);
test('stationary, disconnected or fixed material has no supported displacement',()=>{
  assert.equal(contactField(graph,new Map(),prior,3),null);
  assert.equal(contactField({...graph,inv:[0,1,1]},contacts,prior,3),null);
  assert.equal(contactField({...graph,neighbors:[[1],[0],[]]},contacts,prior,3),null);
  const still=new Map([[0,[{...contacts.get(0)[0],bodyTravel:v()}]]]);
  assert.equal(contactField(graph,still,prior,3),null);
  const f=contactField(graph,contacts,prior,3);
  assert.equal(f.anchors,1);assert.equal(f.positions[2].z,.01);assert.equal(prior[2].z,0);
});
test('projection must pay for both kinetic and local strain increases',()=>{
  const trial=prior.map(p=>p.clone().add(v(0,0,.01)));
  const incoming=prior.map(()=>v(.1));
  assert(supportedWork(graph,prior,trial,incoming,1,.01));
  assert.equal(supportedWork(graph,prior,trial,incoming,1,0),null);
  assert.equal(supportedWork(graph,prior,trial,[v(),v(),v(10)],1,1),null);
  trial[1].x+=.09;
  assert.equal(supportedWork(graph,prior,trial,[v(.07),v(.08),v(.07)],1,1),null);
});
test('triangle crossing uses the measured old separation and current skin',()=>{
  const m={faces:[[0,1,2]],p:prior.map(p=>p.clone())};
  const skin={faces:m.faces,prev:prior.map(p=>p.clone().add(v(0,0,-.02))),p:prior.map(p=>p.clone().add(v(0,0,.01)))};
  assert(restoreSeparation(m,0,prior,skin,0));
  assert(m.p.every(p=>Math.abs(p.z-.03)<1e-12));
});
test('unchanged material and rollback on an unsuccessful or interrupted audit',()=>{
  const m={p:prior.map(p=>p.clone().add(v(0,.02)))};
  const before=m.p.map(p=>p.clone());
  const run=audit=>fittedSupport([m],new Map([[m,prior]]),new Map([[m,prior.map(()=>v(.1))]]),new Map([[m,contacts]]),1,3,{},()=>graph,audit);
  assert.equal(run(()=>({body:0,self:1,materialSites:new Map([[m,new Set([1])]])})),null);
  assert.deepEqual(m.p,before);
  assert.throws(()=>run(()=>{throw Error('interrupted')}),/interrupted/);
  assert.deepEqual(m.p,before);
});

test('insufficient sticking work allows only smaller displacement after a fresh audit',()=>{
  const m={id:'sheet',p:prior.map(p=>p.clone())};
  const samples=new Map([[0,[{normal:v(0,0,1),bodyTravel:v(0,0,.01),impulseNs:.005}]]]);
  let calls=0;
  const out=fittedSupport([m],new Map([[m,prior]]),new Map([[m,prior.map(()=>v(.1))]]),new Map([[m,samples]]),1,3,{},()=>graph,()=>{
    calls++;return {body:0,self:0,between:0,materialSites:new Map()};
  });
  assert.equal(calls,1);assert.ok(out.checks[0].kineticJ<=.00005);
  assert.ok(m.p.every(p=>p.z>0&&p.z<.01));
});
