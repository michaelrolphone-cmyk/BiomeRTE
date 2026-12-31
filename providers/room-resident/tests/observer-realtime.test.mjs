import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import * as T from 'three';
import {observerDimensions,presentationSchedule,retainedPresentationDemand} from '../web/observer_scene.js';
const app=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const display=app.slice(app.indexOf('  function displaySolved(){'),app.indexOf('    }',app.indexOf('renderer.shadowMap.autoUpdate=false;followAccepted();return;'))+5)+'\n}';
const observer=app.slice(app.indexOf('  function observe(demand,'),app.indexOf('  function displaySolved(){'));
const pose={poseAt:100,bodyClock:9,materialPending:false,captureSource:{id:'f'.repeat(32),clock:9,capturedAt:100}};
const state={clock:9,portraitDigest:'model',roomRevision:'r',physicalEpoch:'e',outfit:'skirt'};
const camera={id:'view',lens:'room',yaw:0,pitch:0,zoom:1,aspect:16/9};
const tick=()=>new Promise(resolve=>setImmediate(resolve));

test('accepted channel preempts a stalled archive read and paints a retained camera during a long solve',async()=>{
  let receive,release,read,painted,clock=100;
  const requests=[],renders=[],events=[],timers=[];
  const ctx={s:state,body:{root:{}},room:{update(){}},phone:{},renderer:{shadowMap:{}},metrics:{poses:0},snapshots:new Map(),
    presentation:'channel',localSession:'session',localDisplay:true,residentDisplay:true,portrait:'model',
    posePlayer:()=>({accept(){},present(){}}),presentationChannel:(_,onPose)=>{receive=onPose;return {painted:id=>painted=id}},
    presentationReport:(stage,data)=>events.push({stage,data}),presentationError:String,rtc:{close(){}},
    presentationSchedule,retainedPresentationDemand,residentEyeExposure:()=>null,renderedOutfit:s=>s.outfit,
    canShow:()=>false,clearScreen(){},screenView:'',setLens(){},performance:{now:()=>clock},
    AbortController,AbortSignal,setTimeout:(fn,ms)=>{timers.push([fn,ms]);return fn},clearTimeout(){},
    api:(path,options)=>{
      if(path==='/api/presentation-source'){
        read=options.signal;
        return new Promise(resolve=>release=()=>resolve({json:async()=>({portraitDigest:'model',roomRevision:'r'})}));
      }
      requests.push(path);
      return Promise.resolve({json:async()=>({demand:{...camera,yaw:requests.length/10},revision:'r',portraitDigest:'model',outfit:'skirt',screenView:''})});
    },
    observe:async (demand,receipt)=>{clock+=27;renders.push([demand,receipt]);return true}
  };
  vm.runInNewContext(display+';displaySolved()',ctx);
  await tick();
  const accepted=receive({publication:1,state:{...state},shapes:[],acceptedPose:pose});
  await tick();
  assert.equal(read.aborted,true);
  await accepted;
  release();await tick();
  assert.ok(events.some(e=>e.stage==='pose-applied'));
  const poll=timers.at(-1)[0];
  for(let i=0;i<5;i++)await poll();
  assert.equal(painted,camera.id);
  assert.equal(renders.length,5);
  assert.equal(new Set(renders.map(([d])=>d.yaw)).size,5);
  for(const [,receipt] of renders)assert.equal(receipt,pose);
  assert.ok(timers.at(-1)[1]<=7);
  assert.ok(requests.every(p=>p==='/api/presentation-demand'));
});

function capture(){
  const uploads=[],c=new T.PerspectiveCamera(),canvas={width:1280,height:720,toBlob:f=>{canvas.encode=f}};
  const ctx={T,s:{...state},body:{screen:{material:{}},eyes:new T.Object3D()},room:{},cam:c,phone:{},
    metrics:{},canvas,renderer:{},performance,AbortSignal,localDisplay:true,localSession:'session',
    hosted:false,presentation:true,residentDisplay:true,rtc:{push:()=>false},snapshots:new Map(),
    renderedOutfit:s=>s.outfit,observerDimensions,draw:()=>'',presentationReport(){},presentationError:String,
    api:async (path,opts)=>{uploads.push(opts.headers);return {status:200}}};
  vm.runInNewContext(observer,ctx);
  const done=ctx.observe(camera,null,{...pose,publication:1});
  return {ctx,uploads,finish:async()=>{await canvas.encode({size:10});return done}};
}

test('a new body pose during JPEG encoding keeps the original accepted source and removes pick authority',async()=>{
  const {ctx,uploads,finish}=capture();
  ctx.s={...state,clock:8.85};
  assert.equal(await finish(),true);
  assert.equal(uploads.length,1);
  assert.equal(JSON.parse(uploads[0]['X-Capture-Source']).id,pose.captureSource.id);
  assert.deepEqual(JSON.parse(uploads[0]['X-Accepted-Presentation']),
    {poseAt:100,bodyClock:9,materialPending:false,session:'session'});
});
test('a changed authority or garment during encode discards the old JPEG',async()=>{
  for(const key of ['roomRevision','physicalEpoch','portraitDigest','outfit']){
    const {ctx,uploads,finish}=capture();
    ctx.s={...state,[key]:'new'};
    assert.equal(await finish(),false,key);assert.equal(uploads.length,0);
  }
});
