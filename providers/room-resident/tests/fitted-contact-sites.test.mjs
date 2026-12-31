import test from 'node:test';import assert from 'node:assert/strict';import {Vector3} from 'three';import {fittedContactSites,fittedContactTrial,fittedBodyWitnesses,fittedRefinementReceipt} from '../web/fitted_contact_sites.js';
const p=x=>new Vector3(x,0,0),m={prev:[p(0),p(.01),p(.02),p(.005),p(.015)],p:[p(0),p(.01),p(.02),p(.005),p(.015)]},neighbors=[[1],[0,2],[1],[4],[3]];
test('connected material cells keep separate layers, prior real support and cache exact current membership',()=>{const a=fittedContactSites(m,neighbors,new Set([2,4]),.035);assert.deepEqual([...a.sites],[2,4]);assert.equal(a.patches,2);assert.equal(a.reused,false);const b=fittedContactSites(m,neighbors,new Set([1,3]),.035);assert.deepEqual([...b.sites],[1,3]);assert.equal(b.reused,true);m.prev[2].x=.04;assert.equal(fittedContactSites(m,neighbors,new Set([2,4]),.035).reused,false);m.prev[2].x=.02});
test('actual local attention selects all sites inside the existing contact detail region',()=>{const a=fittedContactSites(m,neighbors,new Set(),.035,{points:[{kind:'touch',p:[0,0,0]}]});assert.equal(a.selected,5);assert.equal(a.detailed,5)});
test('only a genuine failed approximate contact proposal escalates to dense fitted attempt',()=>{const modes=[];function* attempt(sparse){modes.push(sparse);if(sparse){const e=new RangeError('Actual fitted surface remains intersecting');e.fittedFallback=true;throw e;}return 'dense';}let reset=0;assert.equal(fittedContactTrial(true,attempt,()=>reset++).next().value,'dense');assert.deepEqual(modes,[true,false]);assert.equal(reset,1);function* transport(){throw new Error('source changed')}assert.throws(()=>fittedContactTrial(true,transport,()=>reset++).next(),/source changed/);assert.equal(reset,1)});

test('actual failed body witnesses refine only connected cells and durable cell membership',()=>{
 const m={id:'cloth',p:[p(0),p(.01),p(.02),p(.005),p(.015),p(.07)],prev:[p(0),p(.01),p(.02),p(.005),p(.015),p(.07)],faces:[[0,1,2],[3,4,5]]};
 const n=[[1],[0,2],[1],[4],[3],[4]],actual=new Map([[m,new Set()]]);
 fittedBodyWitnesses([m],{body:3,self:0,between:0,materialSites:new Map([['cloth',new Set([1])]])},false,actual);
 const receipt=fittedRefinementReceipt(m,.035,null,actual.get(m));
 const result=fittedContactSites(m,n,new Set(),.035,{},JSON.parse(JSON.stringify(receipt)));
 assert([0,1,2,5].every(i=>result.sites.has(i)));assert.equal([3,4].filter(i=>result.sites.has(i)).length,1);assert.equal(result.refinedPatches,1);assert.equal(result.refinedNodes,3);
 // Unrelated layer in same cell is not refined. Actual moved material cell
 // relinquishes the old measured cell refinement, with no time expiry.
 m.p[1].x=m.prev[1].x=.08;
 assert.equal(fittedContactSites(m,n,new Set(),.035,{},receipt).refinedPatches,0);
 assert.equal(fittedRefinementReceipt(m,.035,receipt,new Set()).sites.length,0);
});
test('mixed contact evidence refines actual body faces only, not unrelated intersection sites',()=>{
 const a={id:'cloth',p:[p(0),p(.01),p(.02),p(.03)],faces:[[0,1,2],[1,2,3]]},w=new Map([[a,new Set()]]);
 fittedBodyWitnesses([a],{body:1,self:1,between:0,materialSites:new Map([['cloth',new Set([0,1,2,3])]]),examples:{body:[{a:['cloth',0]}]}},false,w);
 assert.equal(w.get(a).size,0);
 fittedBodyWitnesses([a],{body:1,self:1,between:0,examples:{body:[{a:['cloth',0]}]}},true,w);
 assert.deepEqual([...w.get(a)],[0,1,2]);
});
test('complete sparse coverage does not suppress the distinct dense traversal order',()=>{
 let calls=0;function* attempt(sparse){calls++;if(!sparse)return 'dense';const e=new RangeError('Actual fitted surface remains intersecting');e.fittedFallback=true;throw e;}
 assert.equal(fittedContactTrial(true,attempt,()=>false).next().value,'dense');assert.equal(calls,2);
});

test('all previously measured support sites are remeasured, with no fabricated support in neighboring cells',()=>{
 const a=fittedContactSites(m,neighbors,new Set([0,1,4]),.035);
 assert.deepEqual(new Set(a.sites),new Set([0,1,4]));assert.equal(a.retainedSupportNodes,3);
 // New measured support replaces prior evidence at the next accepted
 // boundary; a site no longer measured is not kept as an invented pin.
 const b=fittedContactSites(m,neighbors,new Set([2]),.035);
 assert(b.sites.has(2));assert.equal([0,1].filter(i=>b.sites.has(i)).length,0);
 assert.equal([3,4].filter(i=>b.sites.has(i)).length,1);assert.equal(b.retainedSupportNodes,1);
});
