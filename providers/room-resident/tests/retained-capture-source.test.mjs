import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
const app=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const code=app.slice(app.indexOf('async function retainAcceptedCapture('),app.indexOf('function captureSourceFor('));
function fixture(mode){
 const state={clock:12,roomRevision:'r',physicalEpoch:'e',portraitDigest:'a'.repeat(64),outfit:'x',silk:true,quiltSurface:{seq:7},textiles:{seq:4}};
 const boundary={checkpoint:{quilt:{seq:7},workshop:{state:{seq:4}}}};
 const snapshots=[],warnings=[],calls=[];
 const room={quiltPhysics:{sequence:7,presentation:()=>({seq:7})},textiles:{shop:{seq:4},presentAccepted:()=>({seq:4})},acceptedCaptureBoundary:boundary};
 const privateRoom={usePrivateWardrobe(){},prepareCapture(){},quiltPhysics:{sequence:7,initCapture(){}},textiles:{shop:{seq:4},update(){}},dispose(){}};
 if(mode==='recovered')Object.assign(state,{physicalRecoveryPending:true,physicalRecoveryReconstructed:true,physicalRecoveryRestored:true,wardrobeCheckpointDigest:'digest'});
 if(mode==='intermediate')state.physicalRecoveryPending=true;
 const ctx=vm.createContext({source:true,presentation:false,s:state,drawn:state,room,
  body:{wardrobeRecovery:()=>({material:{checked:true},checkpointDigest:'digest',frameClock:12})},
  acceptedCameraBases:()=>({eyePosition:[0,1,0]}),phone:{near:.03,getWorldPosition:()=>({distanceTo:()=>1})},
  T:{Vector3:class{},Scene:class{}},buildBedroom:()=>privateRoom,crypto:{randomUUID:()=>('f'.repeat(32))},
  freezeScene:opts=>{snapshots.push(opts);return Promise.resolve({state:opts.state,requestId:opts.requestId})},
  acceptedPoseAt:100,localSession:'test-session',Blob,Response,CompressionStream,AbortSignal,
  api:async(path,opts)=>{
    assert.equal(opts.headers['X-Presentation-Session'],'test-session');
    const document=await new Response(opts.body.stream().pipeThrough(new DecompressionStream('gzip'))).json();
    assert.deepEqual(document.eyeBoundary,{poseAt:100,recovered:mode==='recovered',materialPending:mode!=='ordinary'});
    calls.push(path);return {json:async()=>({id:'f'.repeat(32),clock:12,roomRevision:'r'})}},
  console:{warn:(...args)=>warnings.push(args)},retainedCapture:null,wardrobeCache:null,frameTiming:null,performance});
 vm.runInContext(code,ctx);
 return {state,boundary,snapshots,calls,warnings,run:()=>ctx.retainAcceptedCapture(state,mode==='recovered',mode==='intermediate'?boundary:null)};
}
for(const mode of ['ordinary','recovered','intermediate'])test('actual retained scene pipeline '+mode,async()=>{
 const f=fixture(mode),receipt=await f.run();
 assert.equal(receipt?.id,'f'.repeat(32),JSON.stringify(f.warnings));
 assert.equal(f.snapshots.length,1);
 assert.deepEqual(f.calls,['/api/capture-source']);
 assert.equal(f.snapshots[0].acceptedCaptureBoundary,mode==='intermediate'?f.boundary:null);
 assert.equal(f.snapshots[0].state.physicalRecoveryPending,undefined);
 assert.deepEqual(f.warnings,[]);
});
