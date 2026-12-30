import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
const app=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const code=app.slice(app.indexOf('async function retainAcceptedCapture('),app.indexOf('function captureSourceFor('));
function fixture(mode){
 const state={clock:12,roomRevision:'r',physicalEpoch:'e',portraitDigest:'a'.repeat(64),outfit:'x',silk:true,quiltSurface:{seq:7},textiles:{seq:4}};
 const boundary={checkpoint:{quilt:{seq:7},workshop:{state:{seq:4}}}};
 const snapshots=[],warnings=[],calls=[],published=[];
 const room={quiltPhysics:{sequence:7,presentation:()=>({seq:7})},textiles:{shop:{seq:4},presentAccepted:()=>({seq:4})},acceptedCaptureBoundary:boundary};
 const privateRoom={usePrivateWardrobe(){},prepareCapture(){},quiltPhysics:{sequence:7,initCapture(){}},textiles:{shop:{seq:4},update(){}},dispose(){}};
 if(mode==='recovered')Object.assign(state,{physicalRecoveryPending:true,physicalRecoveryReconstructed:true,physicalRecoveryRestored:true,wardrobeCheckpointDigest:'digest'});
 if(mode==='intermediate')state.physicalRecoveryPending=true;
 const ctx=vm.createContext({source:true,presentation:false,s:state,drawn:state,room,
  body:{wardrobeRecovery:()=>({material:{checked:true},checkpointDigest:'digest',frameClock:12})},
  acceptedCameraBases:()=>({eyePosition:[0,1,0]}),phone:{near:.03,getWorldPosition:()=>({distanceTo:()=>1})},
  T:{Vector3:class{},Scene:class{}},buildBedroom:()=>privateRoom,crypto:{randomUUID:()=>('f'.repeat(32))},
  freezeScene:opts=>{snapshots.push(opts);return Promise.resolve({state:opts.state,requestId:opts.requestId})},
  acceptedPoseAt:100,acceptedPoseClock:state.clock,localSession:'test-session',Blob,Response,CompressionStream,AbortSignal,
  hosted:false,performance,frameTiming:null,committedReplay:null,wardrobeCache:null,
  completedCaptureBoundary:(owner,body,cut)=>owner===(mode==='recovered'?privateRoom:room)&&cut===(mode==='intermediate'?boundary:null),
  renderedOutfit:s=>s.outfit,
  output:{sourcePins:()=>[],publish:(body,s,id,immediate,shop,view)=>{
    assert.equal(snapshots.length,0);
    published.push(view.captureSource);
  }},
  api:async(path,opts)=>{
    assert.equal(opts.headers['X-Presentation-Session'],'test-session');
    const document=await new Response(opts.body.stream().pipeThrough(new DecompressionStream('gzip'))).json();
    assert.deepEqual(document.eyeBoundary,{poseAt:100,recovered:mode==='recovered',materialPending:mode!=='ordinary'});
    calls.push(path);return {json:async()=>({id:'f'.repeat(32),clock:12,roomRevision:'r'})}},
  console:{warn:(...args)=>warnings.push(args)},retainedCapture:null});
 vm.runInContext(code,ctx);
 return {state,boundary,snapshots,calls,warnings,published,run:()=>ctx.retainAcceptedCapture(state,mode==='recovered',mode==='intermediate'?boundary:null)};
}
for(const mode of ['ordinary','recovered','intermediate'])test('actual retained scene pipeline '+mode,async()=>{
 const f=fixture(mode),receipt=await f.run();
 assert.equal(receipt?.id,'f'.repeat(32),JSON.stringify(f.warnings));
 assert.equal(f.published.length,1);
 assert.equal(f.published[0].clock,f.state.clock);
 assert.equal(f.published[0].id,receipt.id);
 assert.equal(f.published[0].archiving,true);
 assert.equal(f.snapshots.length,1);
 assert.deepEqual(f.calls,['/api/capture-source']);
 assert.equal(f.snapshots[0].acceptedCaptureBoundary,mode==='intermediate'?f.boundary:null);
 assert.equal(f.snapshots[0].state.physicalRecoveryPending,undefined);
 assert.deepEqual(f.warnings,[]);
});
test('a rejected clock cannot seed the display or the archive',async()=>{
 const f=fixture('ordinary');f.state.clock+=.01;
 assert.equal(await f.run(),null);
 assert.equal(f.published.length+f.snapshots.length+f.calls.length,0);
});
