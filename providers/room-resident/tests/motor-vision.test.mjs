import test from 'node:test';
import assert from 'node:assert/strict';
import {visualError,eyeFeedback} from '../web/fit.js';

test('image displacement is compensated and flat frames carry no confidence',()=>{
  const a=Uint8Array.from({length:1280},(_,i)=>i*i%241);
  const b=Uint8Array.from(a,(_,i)=>a[i+2]);
  const flat=new Uint8Array(1280);
  assert.equal(visualError(a,b)[0],0);
  assert.ok(visualError(flat,b)[0]>.3);
  assert.equal(visualError(a,flat)[1],0);
});

test('camera observations expire and cannot cross actions or be applied twice',()=>{
  const data=Uint8Array.from({length:1280*4},(_,i)=>i*i%241);
  globalThis.document={createElement:()=>({getContext:()=>({drawImage(){},getImageData:()=>({data})})})};
  try{
    const vision=eyeFeedback(),s={motor:{},clock:1,actionId:'a'};
    vision.observe({},s);
    vision.observe({},{...s,clock:2});
    assert.ok(vision.take({...s,clock:2.1}));
    assert.equal(vision.take({...s,clock:2.2}),undefined);
    vision.observe({},{...s,clock:3});
    assert.equal(vision.take({...s,clock:3.1,actionId:'b'}),undefined);
    vision.observe({},{...s,clock:4});
    assert.equal(vision.take({...s,clock:6}),undefined);
  }finally{delete globalThis.document}
});
