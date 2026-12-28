import test from 'node:test';
import assert from 'node:assert/strict';
import {article} from '../benchmarks/wardrobe_fallback.mjs';
import {runWardrobeAsync} from '../web/wardrobe_textiles.js';

test('both local routes suspend the same wardrobe journal and only publish a checked interval',async t=>{
 const old=globalThis.performance;
 t.after(()=>{globalThis.performance=old;});
 // Exercise every time slice deterministically, including on fast machines.
 let clock=0;
 globalThis.performance={now:()=>clock+=10};
 const reference=article(12,4);
 reference.kit.step(...reference.prepare());
 for(const declined of [false,true]){
   const {kit,prepare,accepted,buffer}=article(12,4),initial=buffer.slice();
   let proposals=0,callbacks=0,earlyOutput=false;
   const pulse=setInterval(()=>{
     callbacks++;
     if(kit.report||buffer.some((x,i)=>x!==initial[i]))earlyOutput=true;
   },0);
   try{
     await kit.stepAsync(...prepare(),declined?async()=>{proposals++;return null;}:undefined);
   }finally{clearInterval(pulse);}
   assert.ok(callbacks>0);
   assert.equal(earlyOutput,false);
   assert.equal(proposals,+declined);
   assert.deepEqual(accepted(),reference.accepted());
 }
});

test('a pending native result remains the sole trial, then a supersession rolls it back',async()=>{
 const {kit,prepare,accepted,buffer}=article(12,4);
 kit.step(...prepare());
 const before=structuredClone(accepted());
 const requested=Promise.withResolvers(),trial=Promise.withResolvers();
 let proposals=0;
 const pending=kit.stepAsync(...prepare(),()=>{proposals++;requested.resolve();return trial.promise;});
 await requested.promise;
 await new Promise(resolve=>setTimeout(resolve,0));
 assert.equal(kit.report,null);
 assert.deepEqual(buffer,before.visual);
 trial.reject(new DOMException('superseded','AbortError'));
 await assert.rejects(pending,{name:'AbortError'});
 assert.equal(proposals,1);
 const m=kit.articles[0].m;
 assert.deepEqual(structuredClone(m.p),before.pose);
 assert.deepEqual(structuredClone(m.prev),before.previous);
 assert.deepEqual(buffer,before.visual);
});

test('native numerical rejection never triggers a second JavaScript solve',async()=>{
 const {kit,prepare}=article(12,4);
 const detail={nativeOuterRejected:true,gain:.001,unresolvedJ:.001};
 let calls=0;
 await kit.stepAsync(...prepare(),async()=>{
   calls++;
   throw Object.assign(new RangeError('Unresolved cloth energy'),{detail,physicalNumericalRejected:true});
 });
 assert.equal(calls,1);
 assert.equal(kit.report.rejected,true);
 assert.equal(kit.report.nativeOuterRejected,true);
 assert.equal(kit.profile.sweeps,0);
});

test('a resumed native exception can suspend again to settle the original transaction',async()=>{
 const error=new Error('endpoint');
 const events=[];
 const result=await runWardrobeAsync(function*(){
   try{yield {kind:'local-physical-trial',promise:Promise.reject(error)};}
   catch(received){
     assert.equal(received,error);
     events.push('rollback');
     yield;
     return yield {kind:'local-physical-trial',promise:Promise.resolve('settled')};
   }
 });
 assert.deepEqual(events,['rollback']);
 assert.equal(result,'settled');
});

test('a suspended body cannot be re-entered by a synchronous pose update',async()=>{
 const {Scene}=await import('three');
 const {buildBody}=await import('../web/body.js');
 const body=buildBody(new Scene());
 const pending=body.updateAsync({x:1},3);
 assert.ok(body.writing);
 assert.throws(()=>body.update({x:2},4),/transaction already in progress/);
 await assert.rejects(body.updateAsync({x:3},5),/transaction already in progress/);
 await pending;
 assert.equal(body.writing,false);
 assert.equal(body.root.position.x,1);
 body.update({x:2},6);
 assert.equal(body.root.position.x,2);
});
