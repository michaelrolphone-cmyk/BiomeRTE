import test from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import {fabricPoint,fabricReplay,gestureQueue,renderedOutfit,matchesPose,saveLook,loadLook,mountFit,pinchSteps} from '../web/fit.js';

test('a slow observer still solves approach, pinch, lift and release in order',()=>{
  const prev={outfit:'Short',clock:30,actionId:'wait',progress:.92};
  const end={outfit:'Short',clock:32.5,actionId:'tug',action:'adjust',progress:1,fitDelta:[20,0]};
  const steps=pinchSteps(prev,end);
  assert.equal(steps.length,15);
  assert.ok(steps.some(s=>s.progress>=.27&&s.progress<.38));
  assert.ok(steps.some(s=>s.progress>.66&&s.progress<.79));
  for(const [i,s] of steps.entries()){
    assert.equal(s.actionId,'tug');
    assert.ok(s.clock>(steps[i-1]??prev).clock&&s.clock<end.clock);
    assert.equal(s.clock,30+2.5*s.progress);
  }
  for(const change of [{paused:true},{outfit:'Pink'},{fitDelta:null},{clock:29}]){
    assert.deepEqual(pinchSteps(prev,{...end,...change}),[]);
  }
  assert.deepEqual(pinchSteps(end,{...end,clock:33}),[]);
});

test('the pinch clock advances independently of the walking segment and task changes',()=>{
  const motion={id:'lift',target:'waist',fitHand:'R',fitDelta:[21,0],progress:.25};
  const prev={clock:7,action:'walk',actionId:'stride',target:'bed',outfit:'Pink',progress:.15,
    fitMotion:motion,z:3,distance:.4,walkSegment:{length:1.8,travel:.4}};
  const end={...prev,clock:8.25,progress:.45,z:4,distance:1.4,walkSegment:{length:1.8,travel:1.4},
    fitMotion:{...motion,progress:.75}};
  const steps=pinchSteps(prev,end);
  assert.equal(steps.length,7);
  const mid=steps[3];
  assert.equal(mid.action,'walk');
  assert.equal(mid.actionId,'stride');
  assert.equal(mid.target,'bed');
  assert.ok(Math.abs(mid.progress-.3)<1e-6);
  assert.ok(Math.abs(mid.walkSegment.travel-.9)<1e-6);
  assert.equal(mid.z,3.5);
  assert.deepEqual(mid.fitMotion,{...motion,progress:.5});
  const dance={...end,action:'dance',target:'Steps',actionId:'new',progress:.01};
  const through=pinchSteps(prev,dance);
  assert.equal(through.length,7);
  assert.ok(through.every(s=>s.action==='dance'&&s.progress===.01));
  assert.deepEqual(pinchSteps(prev,{...end,fitMotion:null}),[]);
  assert.deepEqual(pinchSteps(prev,{...end,paused:true}),[]);
  assert.deepEqual(pinchSteps(prev,{...end,outfit:'Short'}),[]);
});

const styleState={expressionNames:['Rest','Joy'],expression:'Joy',expressionStrength:.85,
  faceChannels:{gazeX:-.25},makeup:'custom',makeupLayers:{lips:{color:'#ba3636',amount:.55}},
  makeupStrokes:[{color:'#432143',opacity:.14,width:6,points:[[452,391],[452,393]]}]};
test('a look round-trips only expression, pigment and freehand marks',()=>{
  const text=saveLook({...styleState,thread:'private',action:'change',key:'credential'});
  const {expressionNames,...patch}=styleState;
  assert.deepEqual(loadLook(text,styleState),patch);
  for(const makeup of ['coral','berry','none']){
    const saved=saveLook({...styleState,makeup});
    const {makeupLayers,...preset}=patch;
    assert.deepEqual(loadLook(saved,styleState),{...preset,makeup});
  }
});
test('an invalid look cannot run a gesture or partially overwrite cosmetics',()=>{
  for(const patch of [{action:'change',target:'Pink'},{expression:'Unknown'},
      {makeupLayers:{}},{makeupLayers:{lips:{amount:.3}}},{makeupStrokes:null}]){
    const doc=JSON.parse(saveLook(styleState));
    Object.assign(doc.look,patch);
    assert.throws(()=>loadLook(JSON.stringify(doc),styleState));
  }
  assert.throws(()=>loadLook('invalid json',styleState));
});

test('cloth picks use the actual video rectangle and invert screen Y',()=>{
  const screen={left:40,top:140,width:400,height:320};
  // A square frame is inset 40 CSS pixels on both sides.
  assert.deepEqual(fabricPoint(80,140,screen,1),{x:-1,y:1});
  assert.deepEqual(fabricPoint(400,460,screen,1),{x:1,y:-1});
  assert.equal(fabricPoint(50,440,screen,1),null);
  assert.equal(fabricPoint(240,145,screen,2),null);
  assert.equal(fabricPoint(240,145,screen,NaN),null);
  assert.deepEqual(fabricPoint(300,180,screen,1.25),{x:.3,y:.75});
  assert.deepEqual(fabricPoint(750,510,screen,1,true),{x:1,y:-1});
});

const tick=()=>new Promise(resolve=>setImmediate(resolve));
test('missing JPEG pauses motion, then only the same visible camera can resume a hold',async t=>{
  const nodes=new Map(),events=[];
  const find=selector=>{
    if(!nodes.has(selector)){
      const classes=new Set();
      nodes.set(selector,{hidden:true,style:{},clientHeight:200,
        classList:{add:k=>classes.add(k),remove:k=>classes.delete(k),contains:k=>classes.has(k)},
        addEventListener(){},setAttribute(k,v){this[k]=v},
        getBoundingClientRect:()=>({width:200,height:200,top:0,left:0}),
        setPointerCapture(){},hasPointerCapture:()=>false});
    }
    return nodes.get(selector);
  };
  let expiry,pulse;
  const old={document:globalThis.document,window:globalThis.window,
    requestAnimationFrame:globalThis.requestAnimationFrame,cancelAnimationFrame:globalThis.cancelAnimationFrame};
  t.after(()=>Object.assign(globalThis,old));
  if(!globalThis.crypto){globalThis.crypto=webcrypto;t.after(()=>{delete globalThis.crypto})}
  globalThis.document={querySelector:find,querySelectorAll:()=>[],addEventListener(){}};
  globalThis.window={addEventListener(){}};
  globalThis.requestAnimationFrame=fn=>{queueMicrotask(fn);return 1};
  globalThis.cancelAnimationFrame=()=>{};
  t.mock.method(globalThis,'setTimeout',fn=>{expiry=fn;return 1});
  t.mock.method(globalThis,'setInterval',fn=>{pulse=fn;return 2});
  const state={silk:true,outfit:'Blush'};
  const fit=mountFit(async(_,opt)=>events.push(JSON.parse(opt.body)),()=>state,()=>'follow');
  const point={clientX:100,clientY:100,isPrimary:true,pointerId:3,button:0,preventDefault(){}};
  const plane=find('#fabric-plane');
  const stream=(id='a',pose=[0,0,1,1])=>fit.stream(id,JSON.stringify(pose),1,()=>pose);
  const phases=()=>events.map(e=>e.phase);
  stream();find('#fabric-toggle').onclick();
  plane.onpointerdown(point);
  fit.frameGap();
  state.fabricHit={id:events[0].id,hit:true};
  fit.refresh();
  plane.onpointermove({...point,clientX:150});pulse();
  await tick();
  assert.equal(plane['aria-busy'],'true');
  assert.deepEqual(phases(),['start']);
  stream();
  await tick();
  assert.equal(plane['aria-busy'],'false');
  assert.deepEqual(phases(),['start','move']);
  assert.equal(events[1].x,.5);
  assert.equal(events[1].id,events[0].id);
  fit.frameGap();plane.onpointerup(point);
  plane.onpointerdown(point);
  await tick();
  assert.deepEqual(phases(),['start','move','end']);
  for(const cancel of [()=>stream('b'),()=>stream('a',[.1,0,1,1]),()=>expiry(),()=>fit.stream(null)]){
    events.length=0;
    stream();plane.onpointerdown(point);fit.frameGap();cancel();
    stream();plane.onpointerup(point);
    await tick();
    assert.deepEqual(phases(),['start','end']);
  }
});

test('a slow stream preserves starts, newest movement and releases across grips',async()=>{
  const seen=[];
  let resume;
  const network=new Promise(resolve=>{resume=resolve});
  const push=gestureQueue(async cmd=>{seen.push(cmd);await network},assert.fail);
  push({phase:'start',id:'a'});
  for(let x=1;x<70;x++)push({phase:'move',x,id:'a'});
  push({phase:'end',id:'a'});
  push({phase:'start',id:'b'});
  push({phase:'end',id:'b'});
  assert.equal(seen.length,1);
  resume();await tick();
  assert.deepEqual(seen.map(x=>x.id+x.phase),['astart','amove','aend','bstart','bend']);
  assert.equal(seen[1].x,69);
});

test('a broken connection cannot retry a grip or strand its release',async()=>{
  const events=[];
  const push=gestureQueue(async cmd=>{
    events.push(cmd.phase);
    if(cmd.phase==='start')throw Error('Timeout');
  },cmd=>events.push('cancel '+cmd.id));
  for(const phase of ['start','move','end'])push({id:'1',phase});
  await tick();
  assert.deepEqual(events,['start','cancel 1','end']);
});

const command=(phase,seq,id='a',observer='follow')=>({phase,id,seq,observer,x:.2,y:-.8});
test('no pick until the observer image matches the requested view after a resize or orbit',()=>{
  const desired=[-.31,0,1,.79];
  assert.equal(matchesPose(null,desired),false);
  assert.equal(matchesPose('bad',desired),false);
  assert.equal(matchesPose('[-0.31,0,1,1.02]',desired),false);
  assert.equal(matchesPose('[-0.3,0,1,0.79]',desired),false);
  assert.equal(matchesPose('[-0.31,0,1.0,0.79]',desired),true);
});
test('a fast flick gets one simulation tick, and clearing the stream releases holds',()=>{
  const calls=[];
  const replay=fabricReplay(cmd=>{calls.push(cmd.phase);return true},()=>{});
  const flick=[command('start',1),command('move',2),command('end',3)];
  replay.read(flick,'follow',0);
  assert.deepEqual(calls,['start','move']);
  replay.read(flick,'follow',100);
  assert.deepEqual(calls,['start','move','end']);
  replay.read([command('start',4)],'follow',200);
  replay.read(undefined,'follow',300);
  assert.deepEqual(calls.slice(-2),['start','end']);
});

test('observer frames are bound to the visible garment during a change',()=>{
  const dressing={action:'change',outfit:'Pink',target:'Blush',progress:.54};
  assert.equal(renderedOutfit(dressing),'Pink');
  assert.equal(renderedOutfit({...dressing,progress:.55}),'Blush');
  assert.equal(renderedOutfit({...dressing,action:'adjust',progress:.8}),'Pink');
});
test('Mac picks once and accepts only the matching drag, release and view',()=>{
  const calls=[],acks=[];
  const replay=fabricReplay(c=>{calls.push(c.phase);return true},a=>acks.push(a));
  const cmds=[command('start',1),command('move',2),command('end',3,'b')];
  replay.read(cmds,'follow',0);
  replay.read(cmds,'follow',100);
  assert.deepEqual(calls,['start','move']);
  assert.deepEqual(acks,[{id:'a',seq:1,hit:true}]);
  replay.read([...cmds,command('end',4)],'follow',200);
  replay.read([command('start',5,'b','room')],'follow',300);
  assert.deepEqual(calls,['start','move','end']);
  assert.equal(acks.length,1);
});

test('a failed pick does not pull material and expired or changed cameras release promptly',()=>{
  const calls=[],acks=[];
  const replay=fabricReplay(c=>{calls.push(c.id+c.phase);return c.id!=='miss'},a=>acks.push(a));
  replay.read([command('start',1,'miss'),command('move',2,'miss')],'follow',0);
  replay.read([command('start',3)],'follow',100);
  replay.expire('follow',200);
  replay.expire('room',300);
  replay.read([command('start',4,'b')],'follow',400);
  replay.read([command('move',5,'b')],'follow',2000);
  replay.expire('follow',4000);
  assert.equal(calls.at(-1),'bmove');
  replay.expire('follow',5100);
  replay.release();
  assert.deepEqual(acks.map(x=>x.hit),[false,true,true]);
  assert.deepEqual(calls,['missstart','astart','aend','bstart','bmove','bend']);
});

test('an explicit strap adjustment with default travel samples the pinch between frames',()=>{
  const prev={action:'wait',outfit:'Pink',clock:1,progress:1};
  const current={action:'adjust',actionId:'pull',target:'left_strap',outfit:'Pink',clock:3,progress:.8};
  const steps=pinchSteps(prev,current);
  assert.ok(steps.some(s=>s.progress>.29&&s.progress<.36));
  assert.ok(steps.some(s=>s.progress>.64&&s.progress<.71));
});
