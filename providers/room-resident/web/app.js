import * as T from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { buildBedroom } from './bedroom.js';
import { buildBody } from './body.js';

const $=s=>document.querySelector(s);
const hash=new URLSearchParams(location.hash.slice(1)), source=hash.has('render');
const role=source?'render':'owner';
let key=hash.get(role)||sessionStorage.getItem(role)||(!source&&localStorage.getItem('paired'))||'';
if(location.hash)history.replaceState(null,'','/');
async function api(path,opts={}){
  const result=await fetch(path,{...opts,headers:{Authorization:'Bearer '+key,...opts.headers}});
  if(!result.ok)throw new Error('HTTP '+result.status);
  return result;
}
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const url=async path=>URL.createObjectURL(await (await api(path)).blob());
const human=v=>String(v).replaceAll('_',' ').replace(/^./,x=>x.toUpperCase());
const stamp=n=>new Date(n*1000).toLocaleTimeString([],{hour:'numeric',minute:'2-digit'});
let s,screenUrl,tab='thread',lens='room',rig='stand-in',latestThread='',pendingId;
function showLogin(error=''){
  $('#login').hidden=false;$('#error').textContent=error;
  $('#unlock').onsubmit=e=>{e.preventDefault();key=e.target.key.value.trim();start()};
}
async function start(){
  if(!key)return showLogin();
  try{
    if(!source&&/^[a-f0-9]{16}$/i.test(key)){
      const r=await fetch('/api/pair',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:key.toLowerCase()})});
      if(!r.ok)return showLogin('This code is invalid, expired or already used.');
      key=(await r.json()).key;localStorage.setItem('paired',key);
    }
    s=await (await api('/api/state')).json();
  }catch{return showLogin('Could not open this room.')}
  $('#login').hidden=true;
  sessionStorage.setItem(role,key);$('#unlock').reset();
  if(!source){$('#home').hidden=false;controls()}
  await mount();
}
function controls(){
  for(const b of document.querySelectorAll('[data-tab]'))b.onclick=()=>{
    tab=b.dataset.tab;
    for(const t of document.querySelectorAll('[data-tab]')){
      t.classList.toggle('selected',t===b);$('#'+t.dataset.tab).hidden=t!==b;
    }
    if(tab==='thread')$('#conversation').scrollTop=$('#conversation').scrollHeight;
  };
  $('#pause').onclick=async()=>{await api('/api/pause',{method:'POST',body:JSON.stringify({paused:!s.paused})})};
  $('#compose').onsubmit=async e=>{
    e.preventDefault();
    const el=$('textarea'),text=el.value.trim();
    if(!text||el.disabled)return;
    if(!pendingId||pendingId.text!==text)pendingId={id:Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-'),text};
    el.disabled=true;
    try{await api('/api/thread',{method:'POST',body:JSON.stringify(pendingId)});el.value='';pendingId=null;await thread()}
    catch{$('#receipt').textContent='Send unconfirmed. Retry to check.'}
    finally{el.disabled=false;el.focus()}
  };
  $('textarea').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('#compose').requestSubmit()}};
}
async function thread(){
  const items=await (await api('/api/thread')).json();
  const digest=JSON.stringify(items.map(m=>m.id));if(digest===latestThread)return;
  latestThread=digest;
  const pane=$('#conversation');
  for(const img of pane.querySelectorAll('img')) URL.revokeObjectURL(img.src);
  pane.replaceChildren();
  for(const m of items){
    const msg=document.createElement('div');msg.className='bubble'+(m.from==='owner'?' mine':'');
    msg.textContent=m.text;
    const when=document.createElement('time');when.textContent=stamp(m.time);msg.append(when);
    pane.append(msg);
    if(m.photo){
      const img=document.createElement('img');img.alt='Photo from her phone';msg.prepend(img);
      img.src=await url('/api/image/'+m.id);
    }
  }
  pane.scrollTop=pane.scrollHeight;
}
function info(){
  $('#time').textContent=stamp(Date.now()/1000);
  $('#pause').textContent=s.paused?'Resume':'Pause';
  $('#action').textContent=s.paused?'Paused':s.action==='style_room'?'Adjusting the room':s.actionId?human(s.action)+(s.target?' · '+s.target:''):s.brain.status==='thinking'?'Thinking':human(s.posture);
  $('#detail').textContent=s.phoneHeld?'Phone in hand':'Phone on vanity';
  $('#receipt').textContent=!s.online?'Android offline · messages saved':s.unread?'Delivered · unread':'Android connected';
  $('#receipt').classList.toggle('off',!s.online);
  $('#intent').textContent=s.intent;
  const list=$('dl');
  list.replaceChildren();
  function row(label,value,color){
    const dt=document.createElement('dt'),dd=document.createElement('dd');
    dt.textContent=label;dd.textContent=value;
    if(color && color!=='original'){
      const dot=document.createElement('span');
      dot.className='swatch';dot.style.backgroundColor=color;
      dd.prepend(dot);
    }
    list.append(dt,dd);
  }
  const summary={Mind:s.brain.model||'Offline',Inference:s.brain.status,Decisions:s.turns,Energy:Math.round(s.energy*100)+'%',Outfit:s.outfit,Makeup:s.makeup,Posture:s.posture,Closet:s.closetOpen?'Open':'Closed',Rig:rig,Lens:s.rendering?'Live':'Unavailable'};
  for(const [k,v] of Object.entries(summary))row(k,v);
  const room=s.roomTarget??s.room;
  if(room){
    const power=s.lampTarget??s.lamp;
    row(s.roomTarget?'Adjusting':'Lights',power?'On':'Off');
    for(const k of ['ceiling','vanity','string']){
      const tint=room[k+'Color'];
      row(human(k),tint+' · '+room[k]+'%',tint);
    }
    row('Daylight',room.daylight+'%');
    for(const k of ['walls','paneling','bedding','curtains','rug']){
      row(human(k),room[k]==='original'?'Original':room[k],room[k]);
    }
  }
  row('Last',s.last);
}
async function mount(){
  const canvas=$('#view');
  if(source)canvas.dataset.lite='1';
  const renderer=new T.WebGLRenderer({canvas,antialias:!source,alpha:false,preserveDrawingBuffer:source});
  const scene=new T.Scene();scene.background=new T.Color(0x35292a);
  const room=buildBedroom(scene,renderer),body=buildBody(scene);
  const cam=new T.PerspectiveCamera(43,1,.03,65),eye=new T.PerspectiveCamera(79,1,.045,40),phone=new T.PerspectiveCamera(83,9/16,.012,35);
  body.eyes.add(eye);
  body.phone.add(phone);phone.position.set(-.023,.057,-.008);
  // Align the field of view with the hardware lens, never the observer's orbit.
  const orbit=new OrbitControls(cam,canvas);
  orbit.target.set(0,1.08,-.25);orbit.minDistance=1.5;orbit.maxDistance=11;
  orbit.maxPolarAngle=1.53;orbit.enableDamping=true;
  function resize(){
    if(source){renderer.setSize(360,640,false);return}
    const w=canvas.clientWidth,h=canvas.clientHeight;
    if(!w||!h)return;
    cam.aspect=w/h;
    cam.position.set(-.67,2.88,Math.max(5.95,7.12/cam.aspect));
    cam.updateProjectionMatrix();orbit.update();
    renderer.setPixelRatio(Math.min(window.devicePixelRatio,1.6));renderer.setSize(w,h,false);
  }
  resize();
  if(!source)new ResizeObserver(resize).observe(canvas);
  const tex=new T.Texture();tex.colorSpace=T.SRGBColorSpace;tex.minFilter=T.LinearFilter;
  async function screen(){
    while(true){
      if(s.screen)try{
        const u=await url('/api/screen.png'),img=new Image();img.src=u;await img.decode();
        if(screenUrl)URL.revokeObjectURL(screenUrl);screenUrl=u;
        if(!source){$('#screen').src=u;$('#screen').hidden=false;$('#disconnected').hidden=true}
        tex.image=img;tex.needsUpdate=true;
        body.screen.material.map=tex;body.screen.material.color.set(0xffffff);body.screen.material.needsUpdate=true;
      }catch{}else{
        if(!source){$('#screen').hidden=true;$('#disconnected').hidden=false}
        if(body.screen.material.map){body.screen.material.map=null;body.screen.material.color.set(0x101116);body.screen.material.needsUpdate=true}
      }
      await wait(1100);
    }
  }
  let outfit='',busy=false;
  async function dress(){
    const chosen=s.action==='change'&&s.progress>.45?s.target:s.outfit;
    if(busy||!s.models.includes(chosen)||outfit===chosen)return;
    busy=true;
    let u;
    try{
      u=await url('/model/'+chosen+'.glb');
      if(await body.loadModel(u)){
        rig='29-joint · '+chosen;outfit=chosen;room.usePrivateWardrobe();
      }
    }catch(e){rig='Load failed';console.error(e);await wait(12000)}
    finally{if(u)URL.revokeObjectURL(u);busy=false}
  }
  for(const b of document.querySelectorAll('[data-view]'))b.onclick=()=>{
    lens=b.dataset.view;orbit.enabled=lens==='room';
    for(const t of document.querySelectorAll('[data-view]'))t.classList.toggle('selected',b===t);
  };
  function draw(which){
    const c=which==='room'?cam:which==='eyes'?eye:phone;
    const aspect=canvas.width/canvas.height;
    const w=which==='phone'?Math.min(canvas.width,canvas.height*9/16):canvas.width;
    const h=which==='phone'?Math.min(canvas.height,canvas.width*16/9):canvas.height;
    if(c===eye){c.aspect=aspect;c.updateProjectionMatrix()}
    orbit.update();
    body.update(s,s.clock);room.update(s,s.clock);
    const d=renderer.getPixelRatio();
    renderer.setViewport(0,0,canvas.width/d,canvas.height/d);
    renderer.setScissorTest(false);renderer.clear();
    renderer.setViewport((canvas.width-w)/2/d,(canvas.height-h)/2/d,w/d,h/d);
    renderer.render(scene,c);
  }
  async function capture(which){
    draw(which);
    const revision=s.roomRevision;
    const action=s.action==='photo'&&s.progress===1?s.actionId:'';
    const frame=await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',.84));
    await api(which==='phone'?'/api/lens':'/api/eye',{method:'PUT',body:frame,headers:{'X-Room-Revision':revision,'X-Action':action,'X-Rig':rig.replace('·','-')}});
  }
  let lastRevision,lastEye=-1e4,lastUI=-1e4,lastFrame=0;
  function display(t){
    requestAnimationFrame(display);
    if(t-lastFrame<(s.actionId?30:90))return;
    lastFrame=t;draw(lens);
  }
  screen();
  if(!source)requestAnimationFrame(display);
  while(true){
    const start=performance.now();
    try{
      s=await (await api('/api/state')).json();dress();
      if(source){
        await capture('phone');
        if(start-lastEye>1800 || lastRevision!==s.roomRevision){
          await capture('eyes');lastEye=start;lastRevision=s.roomRevision;
        }
      }else if(start-lastUI>650){info();await thread();lastUI=start}
    }catch(e){
      if(!source&&e.message==='HTTP 401'){
        localStorage.removeItem('paired');sessionStorage.removeItem(role);location.reload();return;
      }
      if(!source){$('#action').textContent='Reconnecting';$('#detail').textContent='Last known view'}
      console.warn(e);await wait(1250)
    }
    const active=s.actionId&&!['sleep','wait'].includes(s.action);
    await wait(Math.max(5,(source?(active?240:850):(active?55:300))-(performance.now()-start)));
  }
}
start();
