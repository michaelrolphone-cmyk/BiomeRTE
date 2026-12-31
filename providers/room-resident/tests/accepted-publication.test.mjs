import test from 'node:test';import assert from 'node:assert/strict';
import {publishAcceptedFrames} from '../web/observer_scene.js';
test('next solve waits for actual asynchronous owner, phone and eye publications',async()=>{
 const events=[];const resolve={};const task=name=>()=>new Promise(ok=>{events.push(name);resolve[name]=()=>{events.push(name+' accepted');ok()}});
 const running=publishAcceptedFrames({observer:task('owner'),phone:task('phone'),eyes:task('eyes')}).then(()=>events.push('next solve'));
 assert.deepEqual(events,['owner']);resolve.owner();await Promise.resolve();assert.deepEqual(events,['owner','owner accepted','phone']);
 resolve.phone();await Promise.resolve();assert.deepEqual(events,['owner','owner accepted','phone','phone accepted','eyes']);
 resolve.eyes();await running;assert.equal(events.at(-1),'next solve');
});
