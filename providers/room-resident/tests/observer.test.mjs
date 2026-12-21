import {readFileSync} from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {webcrypto} from 'node:crypto';

// Run the viewer loop itself with deterministic HTTP, timer and decode events.
const src=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const loop=src.slice(src.indexOf('function sceneStatus('),src.indexOf('function clearScreen()'));
function player(){
  const img={removeAttribute(){this.src=null}}, status={}, view={},camera={dataset:{view:'follow'},classList:{toggle(){}}};
  const world=Object.assign(new EventTarget(),{clientWidth:400,clientHeight:680,hidden:false});
  let listener,request,timer,seq=0;
  const revoked=[],gaps=[];
  const ctx={crypto:webcrypto,source:false,lens:'room',s:{roomRevision:'a',screen:true,handset:{view:'v1'}},
    document:{hidden:false,querySelectorAll:()=>[camera],addEventListener:(_,fn)=>{listener=fn}},
    $:id=>({'#observer':img,'#world-status':status,'#view':view,'#world':world})[id],
    fit:{frameGap:()=>gaps.push(true),stream(){}},canShow:()=>ctx.s.screen&&!ctx.s.handset.sensitive,
    performance:{now:()=>0},setTimeout:fn=>{timer=fn},clearTimeout:()=>{timer=null},
    URL:{createObjectURL:()=>String(++seq),revokeObjectURL:u=>revoked.push(u)},
    Image:class{async decode(){}},wait:async()=>{},api:(_,opts)=>new Promise((resolve,reject)=>{
      request={resolve,reject,controls:JSON.parse(opts.body)};
    })};
  vm.runInNewContext(loop+';observeRoom()',ctx);
  async function feed(type,id='cam',texture='',extra={}){
    const headers={'Content-Type':type==='jpg'?'image/jpeg':'application/json','X-Observer':id,'X-View':texture};
    if(type==='error')request.reject(Error('HTTP 503'));
    else request.resolve({headers:{get:key=>headers[key]},blob:async()=>({}),json:async()=>({waiting:true,...extra})});
    await new Promise(resolve=>setImmediate(resolve));
  }
  return {img,ctx,status,feed,camera,revoked,gaps,controls:()=>request.controls,expire:()=>timer(),
    hide:()=>{ctx.document.hidden=true;listener()}};
}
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
  await p.feed('jpg');
  assert.notEqual(p.img.src,first);
  assert.deepEqual(p.revoked,[first]);
  p.expire();
  assert.equal(p.img.hidden,true);
});
test('a different camera or invalidated context cannot retain pixels',async()=>{
  for(const id of [null,'other']){
    const p=player();
    await p.feed('jpg');await p.feed('wait',id);
    assert.equal(p.img.hidden,true);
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

test('expiring old pixels does not throw away the next valid frame',async()=>{
  const p=player();
  for(let i=0;i<8;i++){
    await p.feed('jpg');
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
  assert.equal(p.img.hidden,true);
});

test('a page has one scheduling key independent of other tabs and camera switches',async()=>{
  const p=player(),key=p.controls().viewer;
  assert.match(key,/^[a-f0-9]{32}$/);
  assert.notEqual(player().controls().viewer,key);
  p.camera.onclick();await p.feed('jpg');
  assert.equal(p.controls().viewer,key);
});

test('only repeated valid same-camera reads can authorize a labelled still across a long stall',async()=>{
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
  await p.feed('wait','cam','',{stillFor:15000});
  assert.equal(p.img.hidden,true);
  await p.feed('jpg','cam','v1');
  delay=undefined;
  await p.feed('wait','cam','v1',{stillFor:15000});
  assert.equal(delay,undefined);
  await p.feed('wait',null,'',{stillFor:15000});
  assert.equal(p.img.hidden,true);
});
