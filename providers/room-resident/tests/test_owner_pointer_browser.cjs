const fs=require('fs'),assert=require('assert'),vm=require('vm'),{webcrypto}=require('crypto');
const source=fs.readFileSync(process.argv[2],'utf8');
const helper=source.slice(source.indexOf('function livePointerStream('),source.indexOf('let pendingPhone='));
const sandbox={crypto:webcrypto,TextEncoder,performance,window:{addEventListener(){}},
  document:{addEventListener(){},hidden:false}};
vm.createContext(sandbox);
const create=vm.runInContext(helper+';livePointerStream',sandbox);
const pg={naturalWidth:720,naturalHeight:1280,getBoundingClientRect:()=>({width:360,height:640,left:0,top:0}),
  setPointerCapture(){}};
let release,view='view-a';
const requests=[];
const api=async(path,request)=>{assert.equal(path,'/api/phone-control');requests.push(JSON.parse(request.body));if(requests.length===1)await new Promise(r=>release=r);};
const noErrors=msg=>{throw new Error(msg);};
const stream=create(pg,api,'tab',()=>view,noErrors);
const e=(pointerId,timeStamp,clientX,clientY)=>({pointerId,timeStamp,clientX,clientY,pressure:.5,button:0,preventDefault(){}});
(async()=>{
  stream.down(e(11,10,36,64));assert.equal(requests.length,1);
  assert.equal(requests[0].events[0].phase,'down');
  view='view-b'; // View changed during contact, not a cancellation.
  const movement=e(11,1000,120,140);
  movement.getCoalescedEvents=()=>[e(11,500,72,96),e(11,1000,120,140)];
  stream.move(movement);
  stream.down(e(22,1010,200,400));
  stream.move(e(22,1300,180,300));
  stream.up(e(11,1800,120,140));
  stream.up(e(22,2000,180,300));
  release();
  await new Promise(r=>setTimeout(r,30));
  const all=requests.flatMap(r=>r.events);
  assert.deepEqual(all.map(x=>x.phase),['down','move','move','down','move','up','up']);
  assert.deepEqual(all.map(x=>x.id),[11,11,11,22,22,11,22]);
  assert.deepEqual(all.map(x=>x.t),[10,500,1000,1010,1300,1800,2000]);
  assert.equal(all[2].x,120/360*1000);
  assert.equal(requests[1].view,'view-a');
  stream.down(e(33,3000,30,40));
  stream.cancel();
  await new Promise(r=>setTimeout(r,30));
  assert.equal(requests.flatMap(r=>r.events).at(-1).phase,'cancel');
  console.log('browser real down-before-release, coalesced samples, changed view, multiple fingers, actual timing and cancellation passed');
})().catch(e=>{console.error(e);process.exitCode=1});
