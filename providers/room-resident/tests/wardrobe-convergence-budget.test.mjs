import test from 'node:test';import assert from 'node:assert/strict';import {runWardrobeAsync} from '../web/wardrobe_textiles.js';
test('expired cooperative physical work rolls back through its generator',async()=>{
 let clock=0,rolled=false;
 await assert.rejects(runWardrobeAsync(function*(due){try{clock=61;due();yield;}finally{rolled=true;}},{maxMs:60,now:()=>clock}),e=>e.name==='AbortError'&&e.convergenceExhausted);
 assert.equal(rolled,true);
});
test('successful cooperative candidate keeps result',async()=>{let clock=0;const value=await runWardrobeAsync(function*(due){clock=2;assert.equal(due(),false);return 17;},{maxMs:60,now:()=>clock});assert.equal(value,17);});
test('native unavailability after whole budget cannot enter JS fallback',async()=>{let clock=0,entered=false,rolled=false;await assert.rejects(runWardrobeAsync(function*(due){try{yield {kind:'local-physical-trial',promise:Promise.resolve().then(()=>{clock=61;return null;})};entered=true;}finally{rolled=true;}},{maxMs:60,now:()=>clock}),e=>e.convergenceExhausted);assert.equal(entered,false);assert.equal(rolled,true);});
