// Private, read-only replay. Node needs no browser, model server, rental,
// database write or media job. Only opt-in CAPTURE_BENCH_DIR persists any
// scene data. Use a new private directory OUTSIDE the repository.
// PORTRAIT_PACK=... STATE_PATH=... node --max-old-space-size=8192 benchmarks/capture-enrolled.mjs
// CAPTURE_PATH may replace STATE_PATH with one exact .json[.gz] exposure.
// KEYFRAME_STATE_PATH supplies a subsequent actual state, WARDROBE_PATH a
// matching decoded durable wardrobe checkpoint (the renderer API receipt).
import {readFileSync,mkdirSync,writeFileSync,writeSync} from 'node:fs';
import {join} from 'node:path';
import {createHash,randomBytes} from 'node:crypto';
import {gunzipSync,gzipSync} from 'node:zlib';
import {Scene,PerspectiveCamera} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {buildBedroom} from '../web/bedroom.js';
import {setLens} from '../web/optics.js';
import {freezeScene} from '../web/capture_scene.js';
import {captureReplay} from '../web/capture_replay.js';
import {capturePhysical,verificationFields,decodePhysicalValue} from '../web/host_checkpoint.js';

const {PORTRAIT_PACK,STATE_PATH,ROOM_PHYSICAL_STATE,CAPTURE_PATH,KEYFRAME_STATE_PATH,
  WARDROBE_PATH,CAPTURE_BENCH_DIR}=process.env;
const sha=b=>createHash('sha256').update(b).digest('hex');
const read=path=>{const b=readFileSync(path);return JSON.parse(b[0]===31&&b[1]===139?gunzipSync(b):b);};
const start=performance.now();
const emit=(stage,fields={})=>writeSync(1,JSON.stringify({stage,...fields,totalMs:performance.now()-start,
  rssBytes:process.memoryUsage.rss()})+'\n');
const check=(ok,message)=>{if(!ok)throw Error(message);};
const slot=()=>randomBytes(16).toString('hex');
let stage='inputs';
const begin=key=>{stage=key;emit(stage+'.start');return performance.now();};
const numeric=x=>Object.fromEntries(Object.entries(x??{}).flatMap(([k,v])=>
  Number.isFinite(v)||typeof v==='boolean'?[[k,v]]:
  ['before','after','contact','metrics'].includes(k)&&v?[[k,numeric(v)]]:[]));

function privateFile(name,value){
  if(CAPTURE_BENCH_DIR)writeFileSync(join(CAPTURE_BENCH_DIR,name),value,{mode:0o600,flag:'wx'});
}
async function build(pack,state,capture){
  const scene=new Scene(),body=buildBody(scene,{capture});
  const camera=new PerspectiveCamera(83,9/16,.012,35);
  body.eyes.add(new PerspectiveCamera(79,1,.045,40));
  body.phone.add(camera);camera.position.set(-.023,.057,-.008);
  const {gltf,physics,kit}=await loadRig(pack);
  let sim;
  class Measured extends kit.Mechanics{
    constructor(...args){super(...args);sim=this;}
  }
  // install() solves lastState at lastTime once. A durable checkpoint
  // instead needs the asynchronous restore path on an already bound rig.
  if(!capture&&!WARDROBE_PATH)await body.updateAsync(state,state.clock);
  // Headless: no GPU fibre instances, texture painting or fake raster timing.
  // All physical guides, authored meshes and their native bindings remain.
  await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured,surfaceFibres:null});
  if(!capture&&WARDROBE_PATH){
    check(body.wardrobeCheckpoint,'Missing durable restore binding');
    const setup={...state,physicalRecoveryReconstructed:true,physicalRecoveryRestored:true,
      physicalRecoveryPending:true,shutter:null,viewCapture:null};
    await body.updateAsync(setup,state.clock);
    const evidence=body.wardrobeRecovery();
    check(evidence?.material?.checked&&evidence.material.unresolvedJ===0&&
      evidence.checkpointDigest===state.wardrobeCheckpointDigest&&evidence.frameClock===state.clock,
      'No accepted durable custody');
    const delta=Math.max(...evidence.pose.map((x,i)=>Math.abs(x-setup.physicalRecoveryPose[i])));
    check(delta<1e-8,'Durable body pose mismatch');
    emit('durable',{capture,maxPoseComponentError:delta,checked:true});
  }
  const canvas=new Proxy({},{get:()=>()=>({addColorStop(){}})});
  const old=globalThis.document;
  globalThis.document={createElement:()=>({getContext:()=>canvas})};
  let room;
  try{
    room=buildBedroom(scene,{domElement:{dataset:{}},shadowMap:{}},
      {legacy:!state.objects,inventory:state.roomInventoryVersion==='college-v1'});
    room.usePrivateWardrobe('Portrait');
  }finally{globalThis.document=old;}
  return {body,scene,camera,room,get wardrobe(){return sim.wardrobeTextiles;}};
}

async function pose(source,state,update){
  if(update)await source.body.updateAsync(state,state.clock);
  if(WARDROBE_PATH&&!update){
    source.room.prepareCapture(state);
    source.room.quiltPhysics.initCapture(state);
    source.room.textiles.update(state,null,false,state.clock);
  }else await source.room.updateAsync(state,{wall:state.clock},source.body.fabricBody,!!state.silk,()=>{});
  const wardrobe=source.wardrobe,report=wardrobe?.pattern?.report??wardrobe?.report;
  const receipt=report?.result??report;
  check(wardrobe?.articles?.length&&receipt?.checked&&!receipt.rejected&&receipt.unresolvedJ===0&&
    (!wardrobe.pattern||report.accepted===true),'No accepted enrolled wardrobe');
  check(source.room.quiltPhysics.sheet?.integration?.accepted!==false,'Rejected quilt');
  setLens(source.camera,source.body,state);
  source.scene.updateMatrixWorld(true);
}

async function fingerprint(source,state){
  const packet=await capturePhysical({...source,state,captureOnly:true,wall:state.clock});
  return sha(JSON.stringify([verificationFields(packet.payload),packet.payload.body.native?.locks]));
}

function store(doc,blobs){
  const raw=Buffer.from(JSON.stringify(doc)),digest=sha(raw),packed=gzipSync(raw,{level:1});
  const {state,camera,frame,capturedAt}=doc;
  check(doc.physical?.identity?.clock===state.clock&&Number.isFinite(capturedAt),'Invalid boundary');
  if(!blobs.has(digest))privateFile('Gallery/.physical-scenes/'+digest+'.gz',packed);
  blobs.set(digest,packed);
  return {digest,bytes:raw.length,packedBytes:packed.length,frame,sourceFrame:frame,capturedAt,
    camera,clock:state.clock,portraitDigest:state.portraitDigest,roomRevision:state.roomRevision};
}

async function run(){
  check(PORTRAIT_PACK&&(CAPTURE_PATH||STATE_PATH||ROOM_PHYSICAL_STATE),'Missing enrolled inputs');
  const pack=readFileSync(PORTRAIT_PACK),digest=sha(pack);
  const existing=CAPTURE_PATH&&read(CAPTURE_PATH);
  const state=existing?.state??read(STATE_PATH||ROOM_PHYSICAL_STATE);
  const next=KEYFRAME_STATE_PATH&&read(KEYFRAME_STATE_PATH);
  const verify=s=>check(s.portraitDigest===digest&&s.silk&&s.objects&&Number.isFinite(s.clock)&&
    s.quiltSurface?.dynamics?.format==='f64le-v1','Incomplete enrolled fixture');
  verify(state);
  if(next)verify(next);
  if(WARDROBE_PATH){
    check(!existing,'Duplicate physical owner');
    const row=read(WARDROBE_PATH),data=row.checkpoint??row;
    check(row.available!==false&&sha(data.blob)===data.sha256&&Number.isFinite(data.frameClock)&&
      Array.isArray(data.pose)&&state.outfitPatternVersion,'Wrong durable wardrobe');
    if(state.actionId&&Number.isFinite(state.physicalElapsed))
      check(data.frameElapsed===state.physicalElapsed&&data.frameClock===state.clock,'Wrong durable boundary');
    state.clock=data.frameClock;
    state.physicalRecoveryPose=data.pose;
    state.wardrobeCheckpointDigest=data.sha256;
    state.shutter=state.viewCapture=null;
    state.wardrobeCheckpoint=decodePhysicalValue(JSON.parse(data.blob));
  }
  if(next)check(!existing&&next.clock>state.clock,'Invalid next pose');
  if(CAPTURE_BENCH_DIR){
    mkdirSync(CAPTURE_BENCH_DIR,{mode:0o700});
    mkdirSync(join(CAPTURE_BENCH_DIR,'Gallery','.physical-scenes'),{recursive:true,mode:0o700});
  }
  const mount=begin('enroll');
  const source=existing?null:await build(pack,state,false);
  if(source){
    check(!source.body.captureSimulation(),'Live source exposes refinement');
    if(WARDROBE_PATH)check(source.body.wardrobeCheckpoint?.(),'Durable restore unavailable');
    await pose(source,state,false);
  }
  const studio=await build(pack,state,true);
  const sim=studio.body.captureSimulation().sim;
  emit('enroll',{ms:performance.now()-mount,exactInput:!!existing,durableInput:!!WARDROBE_PATH,
    guides:sim.hair?.groups.reduce((n,g)=>n+(g.groom?.guides?.length??0),0)});
  const kinds=existing?[existing.frame===0?'photo':'video']:['photo','video'];
  try{
    for(const kind of kinds){
      const blobs=new Map(),key=existing?.requestId??slot();
      let active=state,publicState;
      const lens=existing?.camera.lens??state.lens??(state.ringLight?.mounted?'front':'rear');
      const take=async frame=>{
        const t=begin(kind+'.freeze');
        const doc=existing||await freezeScene({...source,state:active,lens,requestId:key,frame});
        publicState??=doc.state;
        const freezeMs=performance.now()-t;
        const row=store(doc,blobs);
        emit(kind+'.freeze',{sourceFrame:frame,freezeMs,packMs:performance.now()-t-freezeMs,
          bytes:row.bytes,packedBytes:row.packedBytes});
        return row;
      };
      const first=await take(existing?.frame??0);
      let last=first;
      if(kind==='video'&&next){
        active=next;
        await pose(source,next,true);
        last=await take(Math.max(1,Math.round(24*(next.clock-state.clock))));
      }
      const frames=kind==='photo'?1:Math.max(3,last.frame+1);
      const capturePhysical={version:1,requestId:key,created:first.capturedAt,status:'queued',
        leadingFrames:first.frame,accepted:blobs.size,
        frames:Array.from({length:frames},(_,i)=>({...i>=last.frame?last:first,frame:i}))};
      const indices=kind==='photo'?[0]:[0,frames-1];
      const plan={kind,lens,frames,fps:24,state:publicState,portraitDigest:digest,models:[],
        ...(kind==='video'?{rayKeyframes:indices}:{}),capturePhysical};
      privateFile(kind+'.json',JSON.stringify(plan));
      const before=source&&await fingerprint(source,active);
      const load=async path=>gunzipSync(blobs.get(path.slice('/physical/'.length)));
      const replay=captureReplay({...studio,job:plan,load});
      try{
        for(const frame of indices){
          const t=begin(kind+'.refine');
          const {proof}=await replay(frame);
          check(proof.status==='resolved'&&proof.requestId===key&&proof.frame===frame&&
            proof.clock===capturePhysical.frames[frame].clock,'Wrong refined boundary');
          emit(kind+'.refine',{frame,ms:performance.now()-t,reused:proof.reused,
            material:proof.reused?undefined:numeric(proof.material),
            hair:proof.reused?undefined:numeric(proof.contact)});
        }
      }finally{
        if(source){
          const unchanged=before===await fingerprint(source,active);
          emit(kind+'.isolation',{unchanged});
          check(unchanged,'Source changed');
        }
      }
    }
  }finally{source?.room.dispose();studio.room.dispose();}
  emit('complete',{resolved:true,renderMs:null,inferenceMs:null});
}

run().catch(error=>{
  const reason=String(error.message);
  // Do not print paths, private kit source, poses or exception stacks.
  emit('unresolved',{at:stage,reason:/^[A-Za-z0-9 _():.\-]{1,150}$/.test(reason)?reason:'Private fixture failure'});
  process.exitCode=1;
});
