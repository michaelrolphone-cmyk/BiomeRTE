import test from 'node:test';import assert from 'node:assert/strict';
import {retainedPresentationDemand,samePresentationCamera} from '../web/observer_scene.js';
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
