import test from 'node:test';import assert from 'node:assert/strict';
import {retainedPresentationDemand,samePresentationCamera,presentationSchedule} from '../web/observer_scene.js';
test('retained camera uses actual current revision, outfit, portrait and new camera',()=>{
 const state={roomRevision:'r',presentationOutfit:'old'},a={id:'a',lens:'room',yaw:0,pitch:0,zoom:1,aspect:1,panX:0,panY:0};
 const response={revision:'r',outfit:'old',portraitDigest:'p',demand:{...a,yaw:.2}};
 assert.deepEqual(retainedPresentationDemand(response,state,'p'),response.demand);
 assert.equal(retainedPresentationDemand({...response,revision:'later'},state,'p'),null);
 assert.equal(retainedPresentationDemand({...response,outfit:'else'},state,'p'),null);
 assert.equal(retainedPresentationDemand({...response,portraitDigest:'else'},state,'p'),null);
 assert.equal(samePresentationCamera(a,{...a,rtc:{key:'new'}}),true);
 assert.equal(samePresentationCamera(a,response.demand),false);
});

test('only a successful first draw of a recent original camera can claim a physical frame',()=>{
 const plan=presentationSchedule(),a={id:'a',lens:'room',yaw:0},b={...a,id:'b'};
 const pose={poseAt:120,bodyClock:9,materialPending:false};
 const draw=(camera,now,publication=1,sample=pose)=>plan(camera,a,sample,publication,now,120+now/1000);
 assert.equal(draw(a,0).receipt,null); // failed upload, no delivered() call
 const retry=draw(a,50);assert.equal(retry.receipt,null);retry.delivered();
 const second=draw(b,70);assert.equal(second.receipt,pose);second.delivered();
 assert.equal(draw(a,100),null); // other tabs do not cause a re-encode
 const pan=draw({...a,panX:.3},120);assert.equal(pan.receipt,pose);pan.delivered();
 assert.equal(draw(a,150).receipt,pose);
 assert.equal(draw(b,1100).receipt,pose); // stale even within the startup window
 assert.equal(draw(a,3000,2).receipt,pose); // late delivery of an old pose
 const pending={...pose,poseAt:123,materialPending:true};
 assert.equal(draw(a,3050,3,pending).receipt,pending);
 assert.equal(draw(a,3060,4,{...pending,materialPending:false}).receipt,null);
});
