import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {publisher,presentationChannel} from '../web/observer_scene.js';
const app=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
test('open independent child before authority body exists and ACK only applied pose',async()=>{
 const prior={window:globalThis.window,location:globalThis.location,sessionStorage:globalThis.sessionStorage,BroadcastChannel:globalThis.BroadcastChannel};
 const opened=[],messages=[];let channel;
 try{
  globalThis.window={open:(url)=>opened.push(String(url)),addEventListener(){},close(){}};
  globalThis.location={origin:'http://localhost'};globalThis.sessionStorage={getItem:()=> 'fixture'};
  globalThis.BroadcastChannel=class{constructor(){channel=this}postMessage(m){messages.push(m)}close(){}};
  const p=publisher({resident:true,localSession:'c'.repeat(32)});
  assert.equal(p.start(),true);assert.equal(opened.length,1);assert.match(opened[0],/presentation=/);p.stop();
  let release;const ready=new Promise(r=>release=r);const finish=presentationChannel('x',async()=>{await ready;},()=>{},true);
  const receives=channel.onmessage({data:{publication:1}});assert.ok(!messages.some(m=>m.ack));release();await receives;assert.ok(messages.some(m=>m.ack));finish();
 }finally{for(const [k,v] of Object.entries(prior))if(v===undefined)delete globalThis[k];else globalThis[k]=v;}
});
test('safe exact source remains visible across reconnect, privacy invalidation clears',()=>{
 const code=app.slice(app.indexOf('  function waiting(){'),app.indexOf('  function expire(){'));
 let clears=0,marked,age;
 const ctx=vm.createContext({frame:'original',shownCaptureSource:{id:'x',capturedAt:1,clock:2},texture:'',movable:()=>true,safe:()=>true,hideMotion(){},fit:{frameGap(){}},
  staleTimer:0,deadline:0,clearTimeout(){},markRetained:r=>marked=r,sceneStatus(){},setTimeout:()=>1,expire(){},clearFrame:()=>clears++,pendingPhysics:()=>true});
 vm.runInContext(code,ctx);ctx.waiting();assert.equal(clears,0);assert.equal(marked.bodyClock,2);assert.equal(marked.poseAt,1);assert.equal(marked.materialPending,true);
 ctx.safe=()=>false;ctx.waiting();assert.equal(clears,1);
});
