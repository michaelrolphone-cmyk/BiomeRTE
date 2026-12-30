import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {Object3D} from 'three';
import {publisher} from '../web/observer_scene.js';

test('retry restores the renderer fragment only for a render tab',()=>{
  const app=readFileSync(new URL('../web/app.js', import.meta.url),'utf8');
  const retry=app.slice(app.indexOf('function reloadScene()'),app.indexOf('\n}',app.indexOf('function reloadScene()'))+2);
  for(const source of [false,true]){
    const hash=new URLSearchParams({render:'test',presentation:'child',localPresentationSession:'session'});
    const events=[];
    runInNewContext(retry+'\nreloadScene()', {source,hash,history:{replaceState:(a,b,url)=>events.push(url)},location:{reload:()=>events.push('reload')}});
    assert.deepEqual(events,source?['/#'+hash.toString(),'reload']:['reload']);
  }
});
test('a new independent display requests the retained pose exactly once during sleep',t=>{
  let child,now=0,expire;
  const sent=[];
  const replace=(key,value)=>{
    const d=Object.getOwnPropertyDescriptor(globalThis,key);
    Object.defineProperty(globalThis,key,{value,configurable:true});
    t.after(()=>{if(d)Object.defineProperty(globalThis,key,d);else delete globalThis[key]});
  };
  replace('window',{addEventListener(){},open(){}});
  replace('location',{origin:'http://localhost'});
  replace('sessionStorage',{getItem(){return 'test'}});
  replace('BroadcastChannel',class {constructor(){child=this} postMessage(p){if(p.acceptedPose)sent.push(p)} close(){}});
  replace('performance',{now:()=>now});
  replace('setTimeout',fn=>{expire=fn;return 1});
  const display=publisher({resident:true,localSession:'session'});
  const state={clock:217,sleep:{asleep:true},observer:{id:18}};
  const send=()=>display.publish({root:new Object3D()},state,'body',true,null,{poseAt:23,poseClock:217,captureSource:{id:'original'}});
  const signal=data=>child.onmessage({data});
  display.start();send();signal({ready:true});signal({ack:true});signal({painted:true,generation:18});
  assert.equal(display.needsPose(),false);
  now=7000;display.needsPose();now++;signal({alive:true});expire();
  assert.equal(display.needsPose(),false);
  now=15000;display.needsPose();const old=child;expire();
  assert.notEqual(child,old);assert.equal(display.needsPose(),false);
  signal({ready:true});assert.equal(display.needsPose(),true);send();
  assert.equal(display.needsPose(),false);signal({ack:true});
  assert.equal(display.needsPose(),false);signal({ready:true});
  assert.equal(display.needsPose(),true);send();
  assert.equal(sent.length,3);assert.deepEqual(sent[0].acceptedPose,sent[1].acceptedPose);
  assert.deepEqual(sent[0].acceptedPose,sent[2].acceptedPose);display.stop();
});
