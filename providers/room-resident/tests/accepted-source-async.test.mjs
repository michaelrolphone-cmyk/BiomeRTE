import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext,createContext} from 'node:vm';
import {webcrypto} from 'node:crypto';
import {Vector3} from 'three';
const app=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const fragment=app.slice(app.indexOf('  const wardrobeArchivePins=new Map();'),app.indexOf('  function captureSourceFor('));
const flush=()=>new Promise(r=>setImmediate(r));
async function until(fn){const end=performance.now()+5000;while(performance.now()<end){if(fn())return;await new Promise(r=>setTimeout(r,1));}throw Error('archive fixture did not reach expected operation')}
function fixture(){
 const reservations=[],uploads=[],published=[],cancelled=[],frozen=[],metrics={};
 const cameraBases={eyes:{},phone:{},follow:{},room:{},eyePosition:[0,1,0]};
 const ctx=createContext({crypto:webcrypto,performance,Blob,CompressionStream,Response,AbortSignal,JSON,console,
  T:{Vector3},source:true,presentation:false,localSession:'render',retainedCapture:null,frameTiming:{},metrics,
  acceptedPoseAt:100,acceptedPoseClock:12,wardrobeCache:null,drawn:null,s:null,committedReplay:null,
  body:{},phone:{near:.03,getWorldPosition:v=>v.set(0,0,1)},room:{quiltPhysics:{sequence:7,presentation:()=>({seq:7})},textiles:{shop:null,presentAccepted:()=>null}},
  acceptedCameraBases:()=>cameraBases,completedCaptureBoundary:()=>true,renderedOutfit:s=>s.outfit,
  freezeScene:({state,requestId,capturedAt,wardrobeReference})=>Promise.resolve({requestId,capturedAt,state:structuredClone(state),physical:{wardrobeReference}}),
  output:{sourcePins:()=>[],freezePose:(body,state,identity,immediate,shop,view)=>{const p={state:structuredClone(state),source:structuredClone(view.captureSource),actual:state.clock};frozen.push(p);return p;},
    publishFrozen:(packet,receipt)=>published.push({clock:packet.state.clock,actual:packet.actual,receipt}),publish:()=>true,stop(){}},
  api:async(path,opts)=>{
   const stage=opts.headers?.['X-Capture-Stage'];
   if(stage==='reserve'){const proof=JSON.parse(opts.body);reservations.push(proof);return {json:async()=>({status:'reserved',id:proof.id,clock:proof.clock})};}
   if(stage==='cancel'){const body=JSON.parse(opts.body);cancelled.push(body.id);return {json:async()=>({status:'cancelled',id:body.id})};}
   const doc=await new Response(opts.body.stream().pipeThrough(new DecompressionStream('gzip'))).json();
   let resolve,reject;const received=new Promise((yes,no)=>{resolve=yes;reject=no});
   uploads.push({doc,resolve:()=>resolve({json:async()=>({id:doc.requestId,clock:doc.state.clock,roomRevision:doc.state.roomRevision,portraitDigest:doc.state.portraitDigest})}),reject});
   return received;
  }
 });
 runInNewContext(fragment+';globalThis.archive=retainAcceptedCapture;globalThis.pinCount=()=>wardrobeArchivePins.size;globalThis.busy=()=>!!ordinaryArchiveTask;',ctx);
 function next(clock){const state={clock,roomRevision:'scene',physicalEpoch:'epoch',portraitDigest:'portrait',outfit:'actual',hair:'hair',observer:{id:'view'},silk:true};
  ctx.s=ctx.drawn=state;ctx.acceptedPoseClock=clock;ctx.wardrobeCache={durable:true,frameClock:clock,revision:'scene',sha256:'marker-'+clock,patternSignature:'pattern',interactive:{anchorDigest:'anchor',patchDigest:'patch-'+clock}};return state;}
 return {ctx,next,reservations,uploads,published,cancelled,frozen,metrics};
}
test('accepted ordinary archive yields after exact reservation and publishes only frozen ready source',async()=>{
 const f=fixture(),a=f.next(12);
 assert.equal(await f.ctx.archive(a,false,null,true),null);
 assert.equal(f.reservations.length,1);assert.equal(f.ctx.pinCount(),1);assert.equal(f.published.length,0);
 await until(()=>f.uploads.length===1);
 const b=f.next(13);assert.equal(await f.ctx.archive(b,false,null,true),null);
 assert.equal(f.frozen.length,1);assert.equal(f.reservations.length,1);assert.equal(f.published.length,0);
 f.uploads[0].resolve();await until(()=>!f.ctx.busy());
 assert.equal(f.published.length,1);assert.equal(f.published[0].clock,12);assert.equal(f.published[0].actual,12);assert.equal(f.published[0].receipt.clock,12);
 assert.equal(f.ctx.pinCount(),0);assert.equal(f.metrics.sourceArchive.status,'ready');
});
test('explicit source is never coalesced behind a pending ordinary archive',async()=>{
 const f=fixture();await f.ctx.archive(f.next(12),false,null,true);await until(()=>f.uploads.length===1);
 const explicit=f.ctx.archive(f.next(13),false,null,false);await until(()=>f.uploads.length===2);
 f.uploads[1].resolve();const receipt=await explicit;assert.equal(receipt.clock,13);
 f.uploads[0].resolve();await until(()=>!f.ctx.busy());assert.equal(f.ctx.retainedCapture.receipt.clock,13);
 assert.equal(f.ctx.pinCount(),0);
});
test('failed ordinary upload retires only undisplayed reservation and permits next actual source',async()=>{
 const f=fixture();await f.ctx.archive(f.next(12),false,null,true);await until(()=>f.uploads.length===1);
 f.uploads[0].reject(Error('transport'));await until(()=>!f.ctx.busy());
 assert.equal(f.cancelled[0],f.reservations[0].id);assert.equal(f.published.length,0);assert.equal(f.ctx.pinCount(),0);
 assert.equal(f.metrics.sourceArchive.status,'unavailable');
});
