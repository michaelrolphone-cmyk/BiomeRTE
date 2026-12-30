import {heldSleepingPresentation,pendingPhysicalWork} from '../web/physical_recovery.js';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {webcrypto} from 'node:crypto';
import * as T from 'three';
import {observerOrbitDrag} from '../web/observer_scene.js';
import {observerCutaway} from '../web/room_fabric.js';

// Run the viewer loop itself with deterministic HTTP, timer and decode events.
const src=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const loop=src.slice(src.indexOf('function sceneStatus('),src.indexOf('function clearScreen()'));
function player(){
  const img={removeAttribute(){this.src=null}}, status={}, view={},capture={},camera={dataset:{view:'follow'},classList:{toggle(){}}};
  const world=Object.assign(new EventTarget(),{clientWidth:400,clientHeight:680,hidden:false,
    setPointerCapture(id){this.captured=id;},
    getBoundingClientRect(){return {width:this.clientWidth,height:this.clientHeight};}});
  let listener,request,timer,seq=0;
  const revoked=[],gaps=[];
  const ctx={heldSleepingPresentation,pendingPhysicalWork,key:'paired-owner',observerOrbitDrag,crypto:webcrypto,captureQueue:new Map(),source:false,lens:'room',s:{roomRevision:'a',screen:true,handset:{view:'v1'}},
    document:{hidden:false,querySelectorAll:()=>[camera],addEventListener:(_,fn)=>{listener=fn}},
    $:id=>({'#observer':img,'#world-status':status,'#view':view,'#world':world,'#view-capture':capture})[id],
    fit:{frameGap:()=>gaps.push(true),stream(){}},canShow:()=>ctx.s.screen&&!ctx.s.handset.sensitive,
    performance:{now:()=>0},setTimeout:fn=>{timer=fn},clearTimeout:()=>{timer=null},
    URL:{createObjectURL:()=>String(++seq),revokeObjectURL:u=>revoked.push(u)},
    Image:class{async decode(){}},wait:async()=>{},api:(_,opts)=>new Promise((resolve,reject)=>{
      request={resolve,reject,controls:JSON.parse(opts.body)};
    })};
  vm.runInNewContext(loop+';observeRoom()',ctx);
  async function feed(type,id='cam',texture='',extra={}){
    const headers={'Content-Type':type==='jpg'?'image/jpeg':'application/json','X-Observer':id,'X-View':texture};
    if(type==='jpg'){
      // The authenticated renderer includes the capture source even for a
      // normal, pickable JPEG. Only the optional pose receipt denotes a redraw.
      const source='captureSource' in extra?extra.captureSource:{
        id:(seq+1).toString(16).padStart(32,'0'),
        clock:extra.presentation?.bodyClock??4,
        capturedAt:extra.presentation?.poseAt??Date.now()/1000
      };
      headers['X-Accepted-Presentation']=JSON.stringify({...extra.presentation,captureSource:source});
    }
    if(type==='error')request.reject(Error('HTTP 503'));
    else request.resolve({headers:{get:key=>headers[key]},blob:async()=>({}),json:async()=>({waiting:true,...extra})});
    await new Promise(resolve=>setImmediate(resolve));
  }
  return {img,world,ctx,status,feed,camera,revoked,gaps,controls:()=>request.controls,expire:()=>timer(),
    hide:()=>{ctx.document.hidden=true;listener()}};
}
test('polling uses the receipt attached to the image, independent of stale owner state',async()=>{
  const p=player(),pose={poseAt:Date.now()/1000-8,bodyClock:4,materialPending:true};
  const picks=[];p.ctx.fit.stream=(...args)=>picks.push(args[0]);
  await p.feed('jpg','cam','',{presentation:pose});
  assert.match(p.status.textContent,/Last accepted pose.*Material pending/);
  assert.deepEqual(picks,[]);
  p.ctx.s.presentationViews={cam:pose};
  await p.feed('jpg','cam','',{presentation:null});
  assert.equal(p.status.textContent,'');assert.deepEqual(picks,['cam']);
  await p.feed('wait','cam','',{current:true,presentation:{...pose,materialPending:false}});
  assert.match(p.status.textContent,/Last accepted pose.*View only/);
  assert.equal(p.img.hidden,false);
});
test('unbound pixels cannot replace an accepted scene or authorize a pick or source ACK',async()=>{
  const p=player(),picks=[];
  p.ctx.fit.stream=id=>picks.push(id);
  await p.feed('jpg','cam','',{captureSource:null});
  assert.equal(p.img.hidden,true);
  assert.match(p.status.textContent,/capture-ready/);
  assert.equal(p.controls().captureAck,undefined);
  assert.deepEqual(picks,[]);
  await p.feed('jpg');
  const first=p.img.src,ack=p.controls().captureAck;
  assert.match(ack,/^[a-f0-9]{32}$/);
  assert.deepEqual(picks,['cam']);
  await p.feed('jpg','cam','',{captureSource:null});
  assert.equal(p.img.src,first);
  assert.equal(p.controls().captureAck,ack);
  assert.deepEqual(picks,['cam']);
  assert.deepEqual(p.revoked,['1','3']);
});
test('normal wait and brief connection gaps keep an authorized image until replacement',async()=>{
  const p=player();
  assert.equal(p.controls().waitForFrame,true);
  await p.feed('jpg');const first=p.img.src;
  for(const response of ['wait','wait','error','wait']){
    await p.feed(response);
    assert.equal(p.img.hidden,false);
    assert.equal(p.img.src,first);
    assert.equal(p.status.textContent,'');
    assert.deepEqual(p.revoked,[]);
  }
  assert.equal(p.gaps.length,4);
  await p.feed('jpg','cam','v1');
  assert.notEqual(p.img.src,first);
  assert.deepEqual(p.revoked,[first]);
  p.expire();
  assert.equal(p.img.hidden,true);
});
test('a generation gap may hold a labelled screen-free still but a lens change clears it immediately',async()=>{
  for(const id of [null,'other']){
    const p=player();
    await p.feed('jpg');
    const first=p.img.src,ack=p.controls().captureAck;
    await p.feed('wait',id);
    assert.equal(p.img.hidden,false);
    assert.equal(p.img.src,first);
    assert.equal(p.controls().captureAck,ack);
    assert.match(p.status.textContent,/reconnecting/i);
    assert.ok(p.gaps.length>0);
    const textured=player();
    await textured.feed('jpg','cam','v1');await textured.feed('wait',id,'v1');
    assert.equal(textured.img.hidden,true);
    assert.equal(textured.controls().captureAck,undefined);
  }
  const p=player();
  await p.feed('jpg');p.camera.onclick();
  assert.equal(p.img.hidden,true);
  await p.feed('jpg');
  assert.equal(p.img.hidden,true);
  assert.equal(p.controls().lens,'follow');
  await p.feed('jpg','new');
  assert.equal(p.img.hidden,false);
  // No spin while hidden. The pending HTTP request stays unresolved.
  p.hide();
  assert.equal(p.img.hidden,true);
});
test('lost phone texture authority, sensitivity, and room revision invalidate immediately',async()=>{
  for(const reason of ['sensitive','revision','lost','different']){
    const p=player();await p.feed('jpg','cam','v1');
    assert.equal(p.img.hidden,false);
    if(reason==='sensitive')p.ctx.s.handset.sensitive=true;
    if(reason==='revision')p.ctx.s.roomRevision='b';
    if(reason==='lost')await p.feed('error');
    if(reason==='different')await p.feed('wait','cam','v2');
    p.ctx.refreshRig();
    assert.equal(p.img.hidden,true);
  }
});

// Project normalized test planes with both orientations and varying coverage.
test('only an actually textured frame carries Android authority',()=>{
  class Vector3 {constructor(x,y,z){Object.assign(this,{x,y,z})}project(){return this}}
  const display=vm.runInNewContext(src.slice(src.indexOf('function observerDisplay('),
    src.indexOf('async function mount('))+';observerDisplay',{T:{Vector3}});
  const material={map:{}},glass={},camera={updateWorldMatrix(){}};
  function shot(scale,dx,live,reverse=false,view='v1'){
    const screen={visible:true,material,geometry:{parameters:{width:1,height:2}},
      localToWorld(p){p.x=p.x*scale*(reverse?-1:1)+dx;p.y*=scale;return p}};
    const draw=()=>assert.equal(screen.material,live?material:glass);
    assert.equal(display(screen,glass,camera,500,900,view,draw),live?'v1':'');
    assert.equal(screen.material,material);
    assert.throws(()=>display(screen,glass,camera,500,900,view,()=>{throw Error('paint')}),/paint/);
    assert.equal(screen.material,material);
  }
  shot(.02,0,false);
  shot(.45,0,true);
  shot(.45,0,false,true);
  shot(.45,2,false);
  shot(.45,0,false,false,'');
});
test('a room shot with dark glass survives handset refresh and privacy changes',async()=>{
  const p=player();await p.feed('jpg');const first=p.img.src;
  p.ctx.s.handset={view:'next',sensitive:true};p.ctx.s.screen=false;
  p.ctx.refreshRig();await p.feed('wait');
  assert.equal(p.img.src,first);
  assert.equal(p.img.hidden,false);
});

test('a verified slow link may extend only a screen-free shot, never beyond its limit',async()=>{
  for(const view of ['','v1']){
    const p=player();let now=0,delay;
    p.ctx.performance.now=()=>now;
    p.ctx.setTimeout=(fn,ms)=>{delay=ms;return fn};
    await p.feed('jpg','a',view);
    assert.equal(delay,8000);
    now=5200;delay=undefined;
    await p.feed('wait','a',view);
    assert.equal(p.status.textContent,'Updating…');
    assert.equal(delay,view?undefined:8000);
    delay=undefined;
    await p.feed('error');
    assert.equal(delay,undefined);
    if(!view){
      now=18000;
      await p.feed('wait','a');
      assert.equal(delay,2000);
    }
  }
});

test('expiring old phone pixels does not throw away the next valid frame',async()=>{
  const p=player();
  for(let i=0;i<8;i++){
    await p.feed('jpg','cam','v1');
    assert.equal(p.img.hidden,false);
    p.expire();
    assert.equal(p.img.hidden,true);
  }
  p.camera.onclick();
  await p.feed('jpg');
  assert.equal(p.img.hidden,true);
  await p.feed('jpg','new');
  assert.equal(p.img.hidden,false);
});

test('a stale textured replacement cannot displace or renew authorized dark glass',async()=>{
  const p=player();
  await p.feed('jpg');
  const old=p.img.src;
  await p.feed('jpg','cam','obsolete');
  assert.equal(p.img.src,old);
  assert.equal(p.gaps.length,1);
  p.expire();
  assert.equal(p.img.src,old);
  assert.equal(p.gaps.length,2);
  assert.match(p.status.textContent,/Last accepted/);
  p.ctx.s.roomRevision='new';p.ctx.refreshRig();
  assert.equal(p.img.hidden,true);
});

test('a page has one scheduling key independent of other tabs and camera switches',async()=>{
  const p=player(),key=p.controls().viewer;
  assert.match(key,/^[a-f0-9]{32}$/);
  assert.notEqual(player().controls().viewer,key);
  p.camera.onclick();await p.feed('jpg');
  assert.equal(p.controls().viewer,key);
});

test('a long still lease transitions to a rechecked source-only view without extending phone pixels',async()=>{
  const p=player();let now=0,delay;
  p.ctx.performance.now=()=>now;
  p.ctx.setTimeout=(fn,ms)=>{delay=ms;return fn};
  await p.feed('jpg');
  for(now=5000;now<90000;now+=5000){
    await p.feed('wait','cam','',{stillFor:15000});
    assert.equal(p.img.hidden,false);
    assert.match(p.status.textContent,/Last frame/);
    assert.equal(delay,Math.min(15000,90000-now));
  }
  const old=p.img.src;
  await p.feed('wait','cam','',{stillFor:15000});
  assert.equal(p.img.hidden,false);
  assert.equal(p.img.src,old);
  assert.match(p.status.textContent,/Last accepted/);
  assert.equal(delay,1000);
  await p.feed('jpg','cam','v1');
  delay=undefined;
  await p.feed('wait','cam','v1',{stillFor:15000});
  assert.equal(delay,undefined);
  await p.feed('wait',null,'',{stillFor:15000});
  assert.equal(p.img.hidden,true);
});

test('two fingers translate the view while pinching; a right drag pans without orbiting',async()=>{
  const p=player();
  const move=e=>p.world.dispatchEvent(Object.assign(new Event('pointermove'),e));
  const up=e=>p.world.dispatchEvent(Object.assign(new Event('pointerup'),e));
  const event=(id,x,y,button=0)=>({pointerId:id,clientX:x,clientY:y,button,preventDefault(){}});
  p.img.onpointerdown(event(1,100,200));p.img.onpointerdown(event(2,200,200));
  assert.equal(p.world.captured,2);
  move(event(1,140,240));move(event(2,240,240));
  await p.feed('wait');
  assert.ok(Math.abs(p.controls().panX+.1)<1e-9);
  assert.ok(Math.abs(p.controls().panY-40/680)<1e-9);
  assert.ok(Math.abs(p.controls().zoom-1)<1e-9);
  up(event(1,140,240));up(event(2,240,240));
  p.img.onpointerdown(event(3,100,200,2));move(event(3,140,200,2));
  await p.feed('wait');
  assert.ok(Math.abs(p.controls().panX+.2)<1e-9);
  assert.equal(p.controls().yaw,0);
  up(event(3,140,200,2));
  p.img.onpointerdown(event(4,150,100));move(event(4,150,670));
  await p.feed('wait');
  const maxElevation=Math.atan2(Math.hypot(.67,7.12*680/400),1.8)-.012;
  assert.ok(Math.abs(p.controls().pitch-maxElevation)<1e-9,'stops at the geometric pole');
  move(event(4,150,669));
  await p.feed('wait');
  assert.ok(Math.abs(p.controls().pitch-(maxElevation-Math.PI/680))<1e-9,'reverses on the first pixel');
});

test('observer camera pan translates camera and target together',()=>{
  const pan=vm.runInNewContext(src.slice(src.indexOf('function observerPan('),src.indexOf('async function mount('))+';observerPan',{T});
  const camera=new T.PerspectiveCamera(45,1,.03,40),target=new T.Vector3(0,1,0);
  camera.position.set(0,1,4);camera.lookAt(target);
  const before=camera.position.clone().sub(target);
  pan(camera,target,.25,-.2,1);
  assert.ok(target.x>.8&&target.y<1);
  assert.ok(camera.position.clone().sub(target).distanceTo(before)<1e-9);
});

test('observer cutaway hides only actual obstructions and restores every scene flag',()=>{
  const scene=new T.Scene(),room=new T.Group(),root=new T.Group(),eyes=new T.Group();scene.add(room,root);root.add(eyes);eyes.position.y=1.5;
  function obstruction(name,x,z,tag='roomObject'){
    const group=new T.Group();group.name=name;group.userData[tag]=true;
    group.add(new T.Mesh(new T.BoxGeometry(.8,2,.3),new T.MeshBasicMaterial()));
    group.position.set(x,1,z);room.add(group);return group;
  }
  const front=obstruction('front wall',0,2,'observerStructure'),side=obstruction('side cabinet',2,1),far=obstruction('far wall',0,-2,'observerStructure');
  const furniture=obstruction('front object',0,1);
  const camera=new T.PerspectiveCamera(50,1,.03,40);camera.position.set(0,1,4);camera.lookAt(0,1,0);scene.updateMatrixWorld(true);
  observerCutaway(room,{root,eyes},camera,()=>{
    assert.equal(front.visible,false);assert.equal(furniture.visible,false);
    assert.equal(side.visible,true);assert.equal(far.visible,true);assert.equal(root.visible,true);
  });
  for(const x of [front,furniture,side,far])assert.equal(x.visible,true);
  assert.throws(()=>observerCutaway(room,{root,eyes},camera,()=>{throw Error('paint failed')}),/paint failed/);
  assert.equal(front.visible,true);assert.equal(furniture.visible,true);
});

test('a pending flag clearing cannot turn a retained view into a pickable new pose',async()=>{
  const p=player(),picks=[];
  p.ctx.fit.stream=id=>picks.push(id);
  p.ctx.s.physicalWork={pending:true};
  await p.feed('jpg');
  const old=p.img.src;
  p.expire();
  assert.equal(p.img.hidden,false);
  assert.equal(p.gaps.length,1);
  assert.match(p.status.textContent,/Last accepted frame/);
  p.ctx.s.physicalWork.pending=false;p.expire();
  assert.equal(p.img.src,old);
  assert.equal(p.gaps.length,2);
  assert.deepEqual(picks,['cam']);
  await p.feed('jpg');
  assert.notEqual(p.img.src,old);
  assert.deepEqual(picks,['cam','cam']);
});
test('a pending operation cannot extend screen exposure or keep the wrong camera',async()=>{
  const p=player();p.ctx.s.physicalWork={pending:true};
  await p.feed('jpg','cam','v1');p.expire();
  assert.equal(p.img.hidden,true);
  await p.feed('jpg');p.camera.onclick();
  assert.equal(p.img.hidden,true);
});

test('a moving camera follows completed frames and requests the exact final angle',async()=>{
  const p=player();
  assert.equal(p.controls().exactPose,true);
  await p.feed('jpg');
  p.img.onwheel({deltaY:-70,preventDefault(){}});
  await p.feed('jpg');
  assert.equal(p.controls().exactPose,false);
  const zoom=p.controls().zoom;
  assert.ok(zoom>1);
  await p.feed('jpg');
  assert.equal(p.controls().zoom,zoom);
  assert.equal(p.controls().exactPose,true);
  assert.equal(p.img.hidden,false);
});
