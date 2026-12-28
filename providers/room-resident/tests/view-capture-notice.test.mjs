import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const app=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
// Execute the actual capture controller in isolation, without booting WebGL.
const code=app.slice(app.indexOf('const wait=ms=>'),app.indexOf('const url=async path=>'));
const fixture=(s={})=>{
  const button={disabled:false},status={hidden:true,textContent:''},timers=new Map(),cancelled=[],requests=[];
  let now=0,sequence=0;
  const context=vm.createContext({
    source:false,s,
    $:id=>id==='#view-capture'?button:id==='#view-capture-status'?status:null,
    crypto:{randomUUID:()=>String(++sequence)},
    api:async(path,opts)=>{
      const next=requests.shift();assert.ok(next, 'unexpected API '+path);
      return {json:async()=>await next(path,opts)};
    },
    setTimeout:(fn,ms)=>{const id=++sequence;timers.set(id,{fn,ms,at:now+ms});return id},
    clearTimeout:id=>{if(timers.has(id)){cancelled.push(timers.get(id));timers.delete(id)}},
    Error
  });
  vm.runInContext(code,context);
  const capture=()=>context.requestViewCapture('room',{aspect:1});
  const advance=ms=>{
    now+=ms;
    for(const [id,t] of [...timers])if(t.at<=now){timers.delete(id);t.fn()}
  };
  const flush=async()=>{for(let i=0;i<10;i++)await Promise.resolve()};
  return {button,status,timers,cancelled,requests,capture,advance,flush};
};
const ready=()=>({status:'ready',renderQueued:true});
test('raw shutter confirmation clears at 15s, not processing or failure',async()=>{
  const f=fixture();f.requests.push(ready);
  await f.capture();
  assert.equal(f.status.hidden,false);
  assert.match(f.status.textContent,/Saved raw capture/);
  assert.equal(f.button.disabled,false);
  f.advance(14999);assert.equal(f.status.hidden,false);
  f.advance(1);assert.equal(f.status.hidden,true);assert.equal(f.status.textContent,'');
  f.requests.push(()=>({status:'ready',renderQueued:false,error:'geometry unavailable'}));
  await f.capture();f.advance(30000);
  assert.equal(f.status.hidden,false);assert.match(f.status.textContent,/geometry unavailable/);
  f.requests.push(()=>({status:'failed',error:'capture lost'}));await f.capture();f.advance(30000);
  assert.equal(f.status.hidden,false);assert.match(f.status.textContent,/Capture not confirmed/);
});
test('new capture cancels prior notice, and stale callback cannot hide ongoing or newer capture',async()=>{
  const f=fixture();f.requests.push(ready);await f.capture();f.advance(14000);
  f.requests.push(()=>({status:'queued'}),ready);
  const pending=f.capture();await f.flush();
  assert.equal(f.button.disabled,true);
  assert.match(f.status.textContent,/Capturing RGB/);
  assert.equal(f.cancelled.length,1);
  f.cancelled[0].fn();assert.equal(f.status.hidden,false);assert.match(f.status.textContent,/Capturing RGB/);
  f.advance(750);await pending;
  assert.match(f.status.textContent,/Saved raw capture/);f.cancelled[0].fn();assert.equal(f.status.hidden,false);
  f.advance(14999);assert.equal(f.status.hidden,false);f.advance(1);assert.equal(f.status.hidden,true);
});

test('pending physical status is visible until a separate shutter receipt',async()=>{
  const f=fixture({physicalWork:{pending:true,phase:'wardrobe'}});
  f.requests.push(()=>({status:'queued'}),ready);
  const pending=f.capture();await f.flush();
  assert.equal(f.button.disabled,true);
  assert.match(f.status.textContent,/Waiting for accepted geometry · wardrobe/);
  f.advance(750);await pending;
  assert.match(f.status.textContent,/Saved raw capture/);
  assert.equal(f.button.disabled,false);
});
