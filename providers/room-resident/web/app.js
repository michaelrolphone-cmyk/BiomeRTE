import * as T from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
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
let s,screenUrl,screenView,tab='thread',lens='room',rig='stand-in',latestThread='',pendingId;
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
  phoneControls();
  for(const b of document.querySelectorAll('[data-tab]'))b.onclick=()=>{
    tab=b.dataset.tab;
    for(const t of document.querySelectorAll('[data-tab]')){
      t.classList.toggle('selected',t===b);$('#'+t.dataset.tab).hidden=t!==b;
    }
    if(tab==='thread')$('#conversation').scrollTop=$('#conversation').scrollHeight;
  };
  $('#pause').onclick=async()=>{
    try{await api('/api/pause',{method:'POST',body:JSON.stringify({paused:!s.paused})})}
    catch(e){
      const msg=e.message==='HTTP 409'?'Wait for Android to finish, then resume.':'Check your connection and try again.';
      $('#action').textContent=msg;notifyPhone(msg);
    }
  };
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

// The screenshot is aspect fitted. Both letterbox margins are outside Android.
function displayPoint(img){
  const rect=img.getBoundingClientRect();
  const scale=Math.min(rect.width/img.naturalWidth,rect.height/img.naturalHeight);
  const width=img.naturalWidth*scale,height=img.naturalHeight*scale;
  if(!width||!height)return;
  const left=rect.left+(rect.width-width)/2,top=rect.top+(rect.height-height)/2;
  const unit=n=>Math.round(Math.max(0,Math.min(1,n))*1000);
  return e=>({x:unit((e.clientX-left)/width),y:unit((e.clientY-top)/height),
    inside:e.clientX>=left&&e.clientX<=left+width&&e.clientY>=top&&e.clientY<=top+height});
}
let pendingPhone=false,phoneNotice='',noticeTimer;
function notifyPhone(msg){
  clearTimeout(noticeTimer);
  phoneNotice=msg;
  noticeTimer=setTimeout(()=>{phoneNotice='';refreshPhone()},4000);
  refreshPhone();
}
function refreshPhone(){
  const h=s.handset,approval=s.phoneApproval,manual=!!(s.paused&&h);
  const locked=pendingPhone||h?.busy,inRoom=h?.package==='org.biomerte.room';
  $('#approval-dot').hidden=$('#approval').hidden=!approval;
  $('#request').textContent=approval?.summary||'';
  $('#allow').disabled=s.paused||pendingPhone;
  $('#allow').textContent=s.paused?'Resume to allow':'Allow once';
  $('#decline').disabled=pendingPhone;
  $('#foreground').textContent=h?.package||'Android';
  $('#device-kind').textContent=h?(h.physical?'Device':h.internet?'Online':'Local'):'';
  $('#manual').hidden=!manual;
  $('#screen').classList.toggle('interactive',!!(manual&&!locked&&!h.sensitive&&!inRoom&&screenView===h.view));
  $('#disconnected').textContent=h?.sensitive?'Private screen. Continue directly on the phone.':'Waiting for the Android display';
  $('#phone-result').textContent=phoneNotice||(locked?'Waiting for Android…':manual?
    h.sensitive?'Use Back or Home to leave this screen.':h.result||(inRoom?'Use Home to leave the room app.':'Tap, hold or swipe the screen.'):h?'Pause to control the phone.':'');
  const tools=$('#phone-tools');
  if(!manual||h.sensitive){
    tools.hidden=true;$('#phone-value').value='';
    $('#tools').setAttribute('aria-expanded','false');
  }
  $('#tools').hidden=$('[data-key=recent]').hidden=!!h?.sensitive;
  for(const b of document.querySelectorAll('[data-key]'))b.disabled=!!locked;
  if(tools.hidden)return;
  const mode=$('#phone-mode'),field=$('#phone-value'),packages=$('#packages');
  const available=(h.catalog||[]).filter(p=>!h.apps.includes(p));
  mode.querySelector('[value=type]').hidden=inRoom;
  mode.querySelector('[value=browse]').hidden=!h.internet;
  mode.querySelector('[value=store]').hidden=!h.internet||!h.apps.includes('com.android.vending');
  mode.querySelector('[value=install]').hidden=!h.internet||h.physical||!available.length;
  $('[data-key=enter]').hidden=$('[data-key=delete]').hidden=inRoom;
  if(mode.selectedOptions[0]?.hidden){mode.value='open';field.value=''}
  const action=mode.value,choices=action==='open'?h.apps:action==='install'?available:null;
  packages.hidden=!choices;
  field.hidden=!!choices;
  field.disabled=!!choices;
  if(choices){
    const digest=JSON.stringify([action,choices]);
    if(packages.dataset.items!==digest){
      packages.dataset.items=digest;
      packages.replaceChildren(new Option('Choose an app',''),...choices.map(v=>new Option(v,v)));
    }
  }else{
    const label=action==='browse'?'https://…':action==='store'?'App package':'Text for Android';
    field.placeholder=label;field.setAttribute('aria-label',label);
    field.type=action==='browse'?'url':'text';
    field.maxLength=action==='browse'?1000:action==='store'?180:256;
  }
  $('#run-phone').textContent={open:'Open',install:'Install',browse:'Go',type:'Type',store:'View'}[action];
  $('#run-phone').disabled=!!locked||!!(choices&&!packages.value);
}
function phoneControls(){
  const img=$('#screen'),tools=$('#phone-tools'),field=$('#phone-value');
  async function send(path,payload){
    if(pendingPhone)return false;
    pendingPhone=true;phoneNotice='';refreshPhone();
    try{
      await api('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      return true;
    }catch(e){
      notifyPhone(e.message==='HTTP 409'?'Phone state changed. Check the display before retrying.':'Action unconfirmed. Check the phone.');
      return false;
    }finally{pendingPhone=false;refreshPhone()}
  }
  function approve(allow){
    const approval=s.phoneApproval;
    if(approval&&(!allow||!s.paused))send('phone-approval',{id:approval.id,allow});
  }
  $('#allow').onclick=()=>approve(true);
  $('#decline').onclick=()=>approve(false);
  function control(target,input={},view=s.handset?.view){
    const h=s.handset;
    if(!s.paused||!h||h.busy||pendingPhone||!view)return;
    if(h.sensitive&&!['back','home'].includes(target))return;
    if(h.view!==view)return notifyPhone('The screen changed. Try again.');
    return send('phone-control',{view,target,input});
  }
  for(const b of document.querySelectorAll('[data-key]'))b.onclick=()=>control(b.dataset.key);
  $('#tools').onclick=()=>{
    tools.hidden=!tools.hidden;field.value='';
    $('#tools').setAttribute('aria-expanded',String(!tools.hidden));
    refreshPhone();
  };
  $('#phone-mode').onchange=()=>{field.value='';refreshPhone()};
  $('#packages').onchange=refreshPhone;
  tools.onsubmit=async e=>{
    e.preventDefault();
    const target=$('#phone-mode').value;
    if(target==='type'&&(!/^[ -~]{1,256}$/.test(field.value)||field.value.includes('%s')))
      return notifyPhone('Use printable ASCII text without %s.');
    if(target==='browse'&&!field.value.startsWith('https://'))
      return notifyPhone('Use a public HTTPS address.');
    const input=target==='type'?{text:field.value}:target==='browse'?{url:field.value.trim()}:
      {package:target==='store'?field.value.trim():$('#packages').value};
    if(await control(target,input))field.value='';
  };
  let touch;
  img.oncontextmenu=e=>e.preventDefault();
  img.onpointerdown=e=>{
    if(!e.isPrimary||e.button!==0||!img.classList.contains('interactive'))return;
    const point=displayPoint(img),start=point?.(e);
    if(!start?.inside)return;
    img.setPointerCapture(e.pointerId);
    touch={id:e.pointerId,view:screenView,point,start,t:e.timeStamp,left:e.clientX,top:e.clientY};
  };
  img.onpointercancel=img.onlostpointercapture=()=>{touch=null};
  img.onpointerup=e=>{
    if(!touch||touch.id!==e.pointerId)return;
    const {view,point,start:{x,y},t,left,top}=touch;
    touch=null;
    if(!screenView||screenView!==view||img.hidden)return;
    const end=point(e);
    if(Math.hypot(e.clientX-left,e.clientY-top)>7)control('swipe',{x,y,x2:end.x,y2:end.y},view);
    else control(e.timeStamp-t>=500?'hold':'tap',{x,y},view);
  };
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
  if(s.portrait){
    row('Hair',s.hair==='HairLoose'?'Loose':'Braid');
    row('Wardrobe',s.wardrobe?.[s.outfit]??s.outfit);
    row('Articulation','27 groups · 81 angles');
    if(s.joints)for(const [joint,axis] of Object.entries(s.joints))row(joint,axis.join('°, ')+'°');
    if(s.sequence)row('Sequence',s.sequence);
  }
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
  // The close observer camera has independent framing. Neither zooming nor
  // following the animated head can change the resident's vision or lens.
  const close=new T.PerspectiveCamera(39,1,.025,40);
  const follow=new OrbitControls(close,canvas);
  follow.enabled=false;follow.enablePan=false;
  follow.minDistance=.52;follow.maxDistance=5;
  follow.maxPolarAngle=1.69;follow.minPolarAngle=.35;
  let centerFollow=true;
  function track(){
    const at=body.eyes.getWorldPosition(new T.Vector3());
    const performing=s.action==='dance'||s.action==='pose';
    const distance=close.position.distanceTo(follow.target);
    at.y-=centerFollow?(performing ? .59 : .25):Math.min(.61,.2*distance);
    if(centerFollow){
      // Stay inside the wall at the full-length mirror and avoid the
      // cabinet when looking toward the far wall.
      const bearing=s.z<-.95 ? .45 : s.x>1.1 ? .35 : s.yaw;
      const radius=performing ? 3.25 : 1.46;
      close.position.copy(at).addScaledVector(new T.Vector3(Math.sin(bearing),.13,Math.cos(bearing)),radius);
      centerFollow=false;
    }else{
      const delta=at.clone().sub(follow.target).multiplyScalar(.28);
      close.position.add(delta);
      at.copy(follow.target).add(delta);
    }
    follow.target.copy(at);
    follow.update();
  }
  function resize(){
    if(source){renderer.setSize(360,640,false);return}
    const w=canvas.clientWidth,h=canvas.clientHeight;
    if(!w||!h)return;
    cam.aspect=close.aspect=w/h;close.updateProjectionMatrix();
    cam.position.set(-.67,2.88,Math.max(5.95,7.12/cam.aspect));
    cam.updateProjectionMatrix();orbit.update();
    renderer.setPixelRatio(Math.min(window.devicePixelRatio,1.6));renderer.setSize(w,h,false);
  }
  resize();
  if(!source)new ResizeObserver(resize).observe(canvas);
  const tex=new T.Texture();tex.colorSpace=T.SRGBColorSpace;tex.minFilter=T.LinearFilter;
  function clearScreen(){
    if(screenUrl)URL.revokeObjectURL(screenUrl);
    screenUrl=screenView=undefined;
    if(!source){
      $('#screen').hidden=true;$('#screen').removeAttribute('src');$('#disconnected').hidden=false;
    }
    if(body.screen.material.map){
      body.screen.material.map=null;body.screen.material.color.set(0x101116);body.screen.material.needsUpdate=true;
      tex.image=null;
    }
  }
  const canShow=()=>s.screen&&!s.handset?.sensitive;
  async function screen(){
    while(true){
      let u;
      if(canShow())try{
        const view=s.handset?.view;
        const r=await api('/api/screen.png'),id=r.headers.get('X-View')||view;
        u=URL.createObjectURL(await r.blob());
        const img=new Image();img.src=u;await img.decode();
        if(canShow()&&(!s.handset||id===s.handset.view)){
          if(screenUrl)URL.revokeObjectURL(screenUrl);
          screenUrl=u;screenView=id;
          if(!source){$('#screen').src=u;$('#screen').hidden=false;$('#disconnected').hidden=true;refreshPhone()}
          tex.image=img;tex.needsUpdate=true;
          body.screen.material.map=tex;body.screen.material.color.set(0xffffff);body.screen.material.needsUpdate=true;
        }
      }catch{clearScreen()}
      finally{if(u&&u!==screenUrl)URL.revokeObjectURL(u)}
      await wait(!source&&tab==='display'&&s.paused?450:1100);
    }
  }
  let portrait=null;
  async function loadPortrait(){
    const fingerprint=s.portraitDigest;
    if(!fingerprint)return;
    if(!source)$('#action').textContent='Loading Portrait…';
    const compressed=await (await api('/model/portrait.gz')).arrayBuffer();
    const digest=new Uint8Array(await crypto.subtle.digest('SHA-256',compressed));
    if(Array.from(digest,b=>b.toString(16).padStart(2,'0')).join('')!==fingerprint)
      throw Error('The installed Portrait release changed');
    const stream=new Blob([compressed]).stream().pipeThrough(new DecompressionStream('gzip'));
    const pack=await new Response(stream).arrayBuffer();
    const header=new DataView(pack);
    const m=12+header.getUint32(0,true),p=m+header.getUint32(4,true);
    if(p+header.getUint32(8,true)!==pack.byteLength)throw Error('Incomplete Portrait data');
    const script=URL.createObjectURL(new Blob([pack.slice(p)],{type:'text/javascript'}));
    try{
      const [gltf,kit]=await Promise.all([new GLTFLoader().parseAsync(pack.slice(12,m),''),import(script)]);
      await body.loadPortrait(gltf,pack.slice(m,p),kit);
      room.usePrivateWardrobe('Portrait');
      portrait=fingerprint;
    }finally{URL.revokeObjectURL(script)}
  }
  let outfit='',busy=false;
  async function dress(){
    const chosen=s.action==='change'&&s.progress>=.55?s.target:s.outfit;
    if(s.portraitDigest!==undefined&&s.portraitDigest!==portrait){
      location.reload();return;
    }
    if(portrait){
      rig='Portrait · '+chosen;
      return;
    }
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
    follow.enabled=lens==='follow';centerFollow=true;
    for(const t of document.querySelectorAll('[data-view]'))t.classList.toggle('selected',b===t);
  };
  let drawn;
  function draw(which){
    const c=which==='room'?cam:which==='follow'?close:which==='eyes'?eye:phone;
    const aspect=canvas.width/canvas.height;
    const w=which==='phone'?Math.min(canvas.width,canvas.height*9/16):canvas.width;
    const h=which==='phone'?Math.min(canvas.height,canvas.width*16/9):canvas.height;
    if(c===eye){c.aspect=aspect;c.updateProjectionMatrix()}
    orbit.update();
    if(drawn!==s){body.update(s,s.clock);room.update(s,s.clock);drawn=s}
    if(c===close)track();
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
    if(!canvas.clientHeight)return;
    if(t-lastFrame<(s.actionId?30:90))return;
    lastFrame=t;draw(lens);
  }
  screen();
  if(s.portraitDigest){
    try{await loadPortrait()}
    catch(e){
      console.error(e);
      if(!source)$('#action').textContent='Portrait unavailable · retrying';
      setTimeout(()=>location.reload(),12000);
      return;
    }
  }
  if(!source)requestAnimationFrame(display);
  while(true){
    const start=performance.now();
    try{
      s=await (await api('/api/state')).json();dress();
      if(!canShow()||(s.handset&&screenView!==s.handset.view))clearScreen();
      if(!source)refreshPhone();
      if(source){
        await capture('phone');
        if(start-lastEye>1800 || lastRevision!==s.roomRevision){
          await capture('eyes');lastEye=start;lastRevision=s.roomRevision;
        }
      }else if(start-lastUI>650){info();await thread();lastUI=start}
    }catch(e){
      clearScreen();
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
