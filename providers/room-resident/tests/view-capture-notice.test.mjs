import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
const app=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const code=app.slice(app.indexOf('const captureQueue=new Map()'),app.indexOf('const url=async path=>'));
function fixture(prior={}){
 const button={disabled:false},status={hidden:true,textContent:''},timers=[],requests=prior.requests??[],rows=prior.rows??new Map(),storage=prior.storage??new Map();let sequence=prior.start??0;
 const ctx=vm.createContext({source:false,$:id=>id==='#view-capture'?button:status,
   crypto:{randomUUID:()=>String(++sequence).padStart(32,'0')},queueMicrotask:fn=>fn(),
   localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},
   captureCameraFromSource:(source,which,view)=>({matrix:[view.yaw],fov:43,near:.03,far:65,focus:1}),
   api:async(path,opts)=>{if(prior.locked)throw Error('HTTP 401');if(opts?.method==='POST'){const req=JSON.parse(opts.body);requests.push(req);rows.set(req.id,{status:'queued'});return {json:async()=>rows.get(req.id)};}
        const id=path.split('/').at(-1);if(!rows.has(id))throw Error('HTTP 404');return {json:async()=>rows.get(id)};},
   setTimeout:fn=>{timers.push(fn);return timers.length},Error});
 vm.runInContext('const wait=ms=>new Promise(r=>setTimeout(r,ms));'+code,ctx);
 if(!prior.deferLogin)ctx.restoreCaptureQueue();
 return {ctx,button,status,timers,requests,rows,storage,
   click:(yaw,id='source')=>ctx.requestViewCapture('room',{aspect:1,yaw,pitch:0},{id,clock:12}),
   tick:async()=>{for(const fn of timers.splice(0))fn();for(let i=0;i<20;i++)await Promise.resolve();},
   flush:async()=>{for(let i=0;i<20;i++)await Promise.resolve();}};
}
test('five different views submit independently while first pending and retain source/angle',async()=>{
 const f=fixture();
 for(let i=0;i<5;i++)f.click(i*.2);
 await f.flush();
 assert.equal(f.button.disabled,false);
 assert.equal(f.requests.length,5);
 assert.equal(new Set(f.requests.map(q=>q.id)).size,5);
 assert.deepEqual(f.requests.map(q=>q.view.matrix[0]),[0,.2,.4,.6000000000000001,.8]);
 assert.ok(f.requests.every(q=>q.sourceId==='source'&&q.sourceClock===12));
 assert.match(f.status.textContent,/5 captures queued/);
 const last=f.requests[4].id;f.rows.set(last,{status:'ready',renderQueued:true});
 await f.tick();assert.match(f.status.textContent,/4 captures queued/);
 assert.equal(f.button.disabled,false);
 for(const req of f.requests.slice(0,4))f.rows.set(req.id,{status:'ready',renderQueued:true});
 await f.tick();assert.match(f.status.textContent,/Saved raw capture/);
 assert.equal(JSON.parse([...f.storage.values()][0]).length,0);
});

test('refresh reconciles exact two-material source requests once while worker is pending',async()=>{
 const a=fixture();a.click(.1,'material-A');a.click(.2,'material-A');await a.flush();
 a.click(.8,'material-B');await a.flush();
 const before=a.requests.map(v=>JSON.stringify(v));
 assert.equal(a.requests.length,3);
 const b=fixture({requests:a.requests,rows:a.rows,storage:a.storage,start:3});await b.flush();
 assert.equal(b.requests.length,3,'refresh must GET existing IDs, not POST new shutters');
 assert.deepEqual(b.requests.map(v=>JSON.stringify(v)),before);
 assert.match(b.status.textContent,/3 captures queued/);
 for(const req of b.requests)b.rows.set(req.id,{status:'ready',renderQueued:true});
 await b.tick();assert.equal(JSON.parse([...b.storage.values()][0]).length,0);
});

test('shutter uses exact displayed projection while a different orbit and aspect are in flight',async()=>{
 const f=fixture(),view={matrix:[1,0,0,0,0,1,0,0,0,0,1,0,.372,1.7,4.89,1],fov:43,near:.03,far:65,aspect:762/1280,focus:4.89};
 const display={lens:'room',width:762,height:1280,view};
 f.ctx.requestViewCapture('room',{aspect:.748,yaw:1.38},{id:'accepted',clock:.11,display});
 await f.flush();
 const req=f.requests[0];
 assert.deepEqual(req.view,view);
 assert.deepEqual([req.width,req.height,req.sourceId,req.sourceClock],[762,1280,'accepted',.11]);
 assert.ok(Number.isFinite(req.requestedAt));
});

test('login and authorization loss do not discard or duplicate unresolved shutters',async()=>{
 const a=fixture();a.click(.4,'source-a');a.click(.6,'source-b');await a.flush();
 const prior={requests:a.requests,rows:a.rows,storage:a.storage,start:2,locked:true,deferLogin:true};
 const b=fixture(prior);await b.flush();
 assert.equal(b.timers.length,0,'no recovery before sign-in');
 b.ctx.restoreCaptureQueue();await b.flush();
 assert.equal(JSON.parse([...b.storage.values()][0]).length,2);
 assert.match(b.status.textContent,/after sign-in/);
 prior.locked=false;
 await b.tick();
 assert.equal(b.requests.length,2,'GET the prior IDs without creating another request');
 for(const req of b.requests)b.rows.set(req.id,{status:'ready',renderQueued:true});
 await b.tick();
 assert.deepEqual(JSON.parse([...b.storage.values()][0]),[]);
});
