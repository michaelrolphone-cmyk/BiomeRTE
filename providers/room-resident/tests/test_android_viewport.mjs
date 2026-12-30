// Run with Node, Playwright and Chromium. CHROME selects a local browser.
// Optionally pass a baseline app.js path to compare the identical poll/stream race.
// No device, remote web page, credentials, or social account is used.
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import assert from 'node:assert/strict';
const {chromium}=createRequire(import.meta.url)('playwright');
const read=path=>readFileSync(path,'utf8');
const web=name=>read(new URL('../web/'+name,import.meta.url));
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
try{
  if(process.argv[2])console.log('Baseline',await exercise(read(process.argv[2]),false));
  console.log('Patched',await exercise(web('app.js'),true));
}finally{await browser.close()}

async function exercise(code,check){
  const page=await browser.newPage({viewport:{width:400,height:850}});
  const html=web('index.html').match(/<section id="display"[^>]*>[\s\S]*?<\/section>/)[0].replace(' hidden','');
  await page.setContent('<style>'+web('room.css')+' #glass{flex:none;width:360px;height:640px}</style><button id=pause>Take control</button><div id=action></div>'+html);
  const part=(start,end)=>{
    const i=code.indexOf(start),j=code.indexOf(end,i);
    assert(i>=0&&j>i,start);
    return code.slice(i,j);
  };
  // Use the actual owner's stream decoder, raw pointer queue and state refresh.
  // Replace only its network endpoints and unrelated sidebar dependencies.
  const driver=part('async function api(','const remoteTextiles=')+
    part('function displayPoint(','function tikTokControls(')+
    part('function phoneControls(','let threadRequest=')+
    part(code.includes('let screenDisplay,')?'let screenDisplay,':'function clearScreen()','function refreshTextiles(')+
    part('async function nextState()','async function watchOwner()');
  await page.addScriptTag({content:`
    const $=selector=>document.querySelector(selector);
    const tab='display',source=false,hosted=false,localDisplay=false,refreshPlay=()=>{},key='test';
    function tikTokControls(){refreshTikTok=()=>{}}
    let s={paused:true,screen:true,snapshotAt:0,handset:{device:'physical',physical:true,package:'test.app',apps:[],rawTouch:true}};
    let screenUrl,screenView,transport,fixture,seq=0,texture,poll;
    const updateTexture=img=>{texture=!!img};
    const requests=[];
    const fetch=async(path,req)=>{
      if(path==='/api/state')return Response.json(fixture);
      if(path==='/api/observer'&&JSON.parse(req.body).snapshot)return poll;
      if(path==='/api/screen.png')return poll;
      if(path==='/api/pause'){const {paused}=JSON.parse(req.body);requests.push({paused});return Response.json({paused,requestedPaused:paused,returning:false});}
      if(path!=='/api/phone-control')throw Error('Unexpected request');
      requests.push(JSON.parse(req.body));
      return new Response();
    };
    const WebSocket=class{constructor(){transport=this}close(){this.closed=true}};
    ${driver}
    const img=$('#screen'),stale=$('#screen-stale');
    const view=id=>id.toString(16).padStart(64,'0');
    function jpeg(width,height,color){
      const c=document.createElement('canvas');c.width=width;c.height=height;
      const ctx=c.getContext('2d');ctx.fillStyle=color;ctx.fillRect(0,0,width,height);
      return Uint8Array.from(atob(c.toDataURL('image/jpeg').split(',')[1]),x=>x.charCodeAt(0));
    }
    const red=jpeg(720,1280,'red'),green=jpeg(1280,720,'lime');
    function packet(extra={},pixels=red){
      ++seq;
      const meta={android:true,view:view(seq),at:seq,capturedAt:seq-.05,validFor:5,
        package:'test.app',width:720,height:1280,rotation:0,...extra};
      const head=new TextEncoder().encode(JSON.stringify(meta)),body=new Uint8Array(8+head.length+pixels.length);
      const wire=new DataView(body.buffer);wire.setUint32(0,body.length-4);wire.setUint32(4,head.length);
      body.set(head,8);body.set(pixels,8+head.length);
      return {data:body.buffer,view:meta.view};
    }
    function send(extra={},pixels=red){
      const next=packet(extra,pixels);transport.onmessage(next);return next.view;
    }
    const gap=()=>send({view:null,waiting:true,stale:true,blocked:'unavailable'},[]);
    function shown(v){return screenView===v&&!img.hidden&&img.complete&&img.naturalWidth&&stale.hidden}
    phoneControls();bindOwnerControl();phoneStream(true);
  `});
  const results=await page.evaluate(async()=>{
    async function sample(race){
      const id=send(),t=performance.now();
      if(race){
        fixture={...s,snapshotAt:seq+.001,handset:{...s.handset,view:view(seq+100)}};
        await nextState();
      }
      do{
        if(shown(id))return performance.now()-t;
        await new Promise(resolve=>setTimeout(resolve,2));
      }while(performance.now()-t<125);
      return null;
    }
    const firstMs=await sample(false),times=[];
    for(let i=0;i<20;i++)times.push(await sample(true));
    await sample(false);gap();
    const seen=times.filter(v=>v!==null).sort((a,b)=>a-b);
    return {firstMs,racesSeen:seen.length,racesLost:times.length-seen.length,
      p50Ms:seen[Math.floor(seen.length/2)]??null,p95Ms:seen[Math.ceil(.95*seen.length)-1]??null,
      staleRetained:!img.hidden&&!stale.hidden&&!screenView&&!texture};
  });
  if(!check){await page.close();return results}
  assert.notEqual(results.firstMs,null);
  assert.equal(results.racesLost,0);
  assert(results.staleRetained);
  const rect=await page.locator('#screen').boundingBox();
  const click=(x,y)=>page.mouse.click(rect.x+x*rect.width/1000,rect.y+y*rect.height/1000);
  await click(852,495);
  assert.equal(await page.evaluate(()=>requests.flatMap(r=>r.events||[]).filter(e=>e.phase==='down').length),1);
  // Return/take accepts owner request without paired display or a state poll.
  await page.locator('#pause').click();
  await page.waitForFunction(()=>!ownerPaused());
  await page.locator('#pause').click();
  await page.waitForFunction(()=>ownerPaused());
  assert.deepEqual(await page.evaluate(()=>requests.filter(r=>'paused' in r).map(r=>r.paused)),[false,true]);
  const until=condition=>page.waitForFunction(condition,null,{timeout:2000});
  await page.evaluate(()=>send({package:'android'}));
  await until(()=>shown(view(seq)));
  await click(852,495);await click(852,772);
  const taps=await page.evaluate(()=>requests.flatMap(r=>r.events||[]).filter(e=>e.phase==='down'));
  assert.deepEqual(taps.map(e=>[Math.round(e.x),Math.round(e.y)]),[[852,495],[852,495],[852,772]]);
  await page.mouse.move(rect.x+100,rect.y+150);await page.mouse.down();
  await page.evaluate(async()=>{
    fixture={...s,snapshotAt:seq+.01,handset:{...s.handset,view:view(seq+100)}};
    await nextState();
  });
  await page.mouse.up();
  await until(()=>requests.at(-1).events.at(-1).phase==='up');
  await page.evaluate(()=>send());
  await until(()=>shown(view(seq)));
  await page.mouse.down();
  await page.evaluate(()=>{
    for(let i=0;i<30;i++)send({width:1280,height:720,rotation:1},green);
  });
  await until(()=>shown(view(seq))&&img.naturalWidth===1280);
  await page.mouse.up();
  assert.equal(await page.evaluate(()=>requests.at(-1).events.at(-1).phase),'cancel');
  const count=await page.evaluate(()=>requests.length);
  await click(500,40); // letterbox
  assert.equal(await page.evaluate(()=>requests.length),count);
  await click(500,500);
  const press=await page.evaluate(()=>requests.at(-2));
  assert.deepEqual(press.display,{width:1280,height:720,rotation:1});
  assert.deepEqual([press.events[0].x,press.events[0].y],[500,500]);
  await page.evaluate(()=>send({},[255,216,0]));
  await until(()=>!stale.hidden&&!screenView);
  await page.evaluate(()=>send({validFor:.25}));
  await until(()=>shown(view(seq)));
  await page.evaluate(()=>send({view:screenView,waiting:true},[]));
  await until(()=>!stale.hidden&&!screenView);
  await page.evaluate(()=>{send();send({view:null,sensitive:true,blocked:'private'},[])});
  await page.waitForTimeout(75);
  assert(await page.evaluate(()=>img.hidden&&!img.hasAttribute('src')&&stale.hidden&&!screenView));
  await page.evaluate(()=>send());
  await until(()=>shown(view(seq)));
  await page.evaluate(()=>transport.onclose());
  assert(await page.evaluate(()=>!img.hidden&&!stale.hidden&&!screenView));
  const resumeMs=await page.evaluate(async()=>{
    const t=performance.now();phoneStream(true);send();
    while(!shown(view(seq))&&performance.now()-t<2000)await new Promise(r=>setTimeout(r,2));
    return shown(view(seq))?performance.now()-t:null;
  });
  assert.notEqual(resumeMs,null);
  await page.evaluate(()=>{s.snapshotAt=seq+10;send()});
  await until(()=>!screenView&&!stale.hidden);
  await page.evaluate(async()=>{
    transport.onclose();
    s.snapshotAt=++seq;
    const rotated={width:1280,height:720,rotation:1};
    poll=new Response(packet(rotated,red).data);
    await pollPhoneScreen();
    if(screenView||stale.hidden)throw Error('Rotated metadata accepted over portrait JPEG');
    poll=new Response(packet(rotated,green).data);
    await pollPhoneScreen();
    if(screenView!==view(seq)||!stale.hidden)throw Error('Missing fallback frame');
    poll=new Response(packet({stale:true,view:null,blocked:'unavailable'},[]).data);
    await pollPhoneScreen();
    if(screenView||stale.hidden||img.hidden)throw Error('Fallback gap lost stale label');
    poll=new Response(packet({sensitive:true,view:null,blocked:'authentication'},[]).data);
    await pollPhoneScreen();
    if(screenView||!stale.hidden||!img.hidden||img.hasAttribute('src'))throw Error('Private fallback retained pixels');
  });
  await page.close();
  return {...results,resumeMs};
}
