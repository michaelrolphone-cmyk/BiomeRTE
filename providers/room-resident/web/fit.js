import catalog from './objects.json' with {type:'json'};
import { mountBrush } from './brush.js';

// Screen-space picks share the displayed camera. The Mac always owns the
// streamed simulation, so a handset never needs a second copy of the mesh.
const clamp=n=>Math.max(-1,Math.min(1,n));
const $=sel=>document.querySelector(sel);

export function fabricPoint(x,y,rect,aspect,dragging=false){
  if(!rect.width||!rect.height||!Number.isFinite(aspect)||aspect<=0)return null;
  const w=Math.min(rect.width,rect.height*aspect),h=w/aspect;
  const u=2*(x-rect.left-rect.width/2)/w,v=-2*(y-rect.top-rect.height/2)/h;
  if(!dragging&&(Math.abs(u)>1||Math.abs(v)>1))return null;
  return {x:clamp(u),y:clamp(v)};
}

// Preserve start/end ordering across a slow connection while dropping
// intermediate moves. Never retry a start after a network interruption.
export function gestureQueue(send,failed){
  const queue=[];
  let busy=false;
  async function drain(){
    if(busy)return;
    busy=true;
    try{
      while(queue.length){
        const command=queue.shift();
        try{await send(command)}
        catch{
          for(let i=queue.length-1;i>=0;--i){
            if(queue[i].id===command.id&&queue[i].phase==='move')queue.splice(i,1);
          }
          failed(command);
        }
      }
    }finally{busy=false}
  }
  return command=>{
    const latest=queue[queue.length-1];
    if(command.phase==='move'&&latest?.phase==='move'&&command.id===latest.id)queue.pop();
    queue.push(command);
    void drain();
  };
}

// Apply each command once on the matching observer camera. Neither a stale
// gesture nor an abandoned tab may keep cloth pinned in the simulation.
export function fabricReplay(apply,report){
  let seq=-1,held,until=0,ending=false;
  function release(){
    if(held)apply({...held,phase:'end'});
    held=null;ending=false;
  }
  function expire(observer,now){
    if(held&&(held.observer!==observer||now>=until))release();
  }
  function read(commands,observer,now){
    expire(observer,now);
    if(ending||!commands?.length)release();
    let moved=false;
    for(const cmd of commands||[]){
      if(!Number.isSafeInteger(cmd.seq)||cmd.seq<=seq)continue;
      seq=cmd.seq;
      if(!observer||cmd.observer!==observer)continue;
      if(cmd.phase==='start'){
        release();
        moved=false;
        const hit=!!apply(cmd);
        if(hit){held=cmd;until=now+3000}
        report({id:cmd.id,seq,hit});
      }else if(cmd.id===held?.id){
        if(cmd.phase==='move'){apply(cmd);held=cmd;until=now+3000;moved=true}
        // A fast flick can arrive as one packet. Let the solver run once
        // with this target before releasing it on the next observer draw.
        else if(moved)ending=true;
        else release();
      }
    }
  }
  return {read,expire,release};
}

// Compare small luminance images after global translation compensation.
// Reject flat views. The camera pixels never enter the persistent policy.
export function visualError(before,after){
  const w=32,h=40;
  let best=Infinity,contrast=0;
  for(let dy=-3;dy<=3;dy++)for(let dx=-3;dx<=3;dx++){
    let sum=0;
    for(let y=3;y<h-3;y++)for(let x=3;x<w-3;x++){
      const i=y*w+x;
      sum+=Math.abs(after[i]-before[i+dx+w*dy]);
      if(!dx&&!dy)contrast+=Math.abs(after[i]-after[i-1])+Math.abs(after[i]-after[i-w]);
    }
    best=Math.min(best,sum);
  }
  const count=(w-6)*(h-6);
  return [Math.min(1,best/(count*128)),Math.min(1,contrast/(count*22))];
}

export function eyeFeedback(){
  let last,pending,ctx;
  return {
    observe(canvas,state){
      if(!state.motor||state.paused){last=pending=null;return}
      try{
        if(!ctx){
          const tile=document.createElement('canvas');
          tile.width=32;tile.height=40;
          ctx=tile.getContext('2d',{willReadFrequently:true});
        }
        ctx.drawImage(canvas,0,0,32,40);
        const pixels=ctx.getImageData(0,0,32,40).data,gray=new Uint8Array(1280);
        for(let i=0;i<gray.length;i++)gray[i]=(pixels[i*4]+2*pixels[i*4+1]+pixels[i*4+2])/4;
        const {clock,actionId}=state;
        pending=null;
        if(last?.actionId===actionId&&clock>last.clock&&clock-last.clock<3){
          const metric=visualError(last.gray,gray);
          if(metric[1]>.08)pending={actionId,clock,metric};
        }
        last={clock,actionId,gray};
      }catch{last=pending=null}
    },
    take(state){
      const value=pending;
      pending=null;
      if(value&&value.actionId===state.actionId&&state.clock>=value.clock&&state.clock-value.clock<1)
        return value.metric;
    }
  };
}

export const renderedOutfit=s=>s.motor?.layer?(s.motor.incoming?s.target:s.outfit):s.action==='change'&&s.progress>=.55?s.target:s.outfit;

// Slow JPEG encoding can skip an entire finger closure. Advance the
// contact solver through intermediate states without drawing extra images.
export function pinchSteps(previous,current){
  const motion=current.fitMotion;
  const adjusting=motion??(current.action==='adjust'?current:null);
  if(!(adjusting?.fitDelta||adjusting?.target?.endsWith('_strap'))||!previous||current.paused||
      current.outfit!==previous.outfit||current.clock<=previous.clock)return [];
  const same=current.actionId===previous.actionId&&current.action===previous.action&&
    current.target===previous.target&&current.progress>=previous.progress;
  const before=motion?(motion.id===previous.fitMotion?.id?previous.fitMotion.progress:0):
    (current.actionId===previous.actionId?previous.progress:0);
  const now=motion?.progress??current.progress,span=now-before;
  if(!(span>0))return [];
  // At most sixteen substeps per reach. Keep those aligned to the same
  // phase grid so slow encoders cannot fall further behind on every frame.
  const first=Math.floor(before*16)+1,last=Math.ceil(now*16);
  const elapsed=current.clock-previous.clock;
  const seconds=Math.min(elapsed,span*(motion?.duration??2.5));
  return Array.from({length:last-first},(_,i)=>{
    const progress=(first+i)/16;
    const left=(now-progress)/span,clock=current.clock-seconds*left;
    if(!motion)return {...current,progress,clock};
    // Sample the foreground on its own clock. A single gesture may span
    // a turn or a new activity, so never rewind a different motion.
    const step={...current,clock,fitMotion:{...motion,progress}};
    if(same){
      const mix=(a,b)=>b-(b-a)*seconds*left/elapsed;
      step.progress=mix(previous.progress,current.progress);
      const a=previous.walkSegment,b=current.walkSegment;
      if(a&&b&&a.length===b.length&&a.travel<=b.travel){
        step.walkSegment={...b,travel:mix(a.travel,b.travel)};
        for(const k of ['x','z','distance']){
          if(Number.isFinite(previous[k])&&Number.isFinite(current[k]))step[k]=mix(previous[k],current[k]);
        }
      }
    }
    return step;
  });
}

// A previous JPEG may still be on screen while the observer resizes, pans
// or zooms. Compare numbers since the proxy can re-encode the JSON header.
export function matchesPose(header,requested){
  try{
    const pose=JSON.parse(header);
    return Array.isArray(pose)&&Array.isArray(requested)&&[4,6].includes(pose.length)&&pose.length===requested.length&&pose.every((v,i)=>v===requested[i]);
  }catch{return false}
}

function gestureId(){
  return Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
}
const promptText='Hold fabric, drag it into place, then release.';
const missed='No fabric there. Try an exposed cloth surface.';
const framing='Framing the live view…';
const holding='Holding fabric. Release to let it settle.';
const checking='Checking for fabric…';
export function mountFit(api,getState,getLens){
  const plane=$('#fabric-plane'),pin=$('#fabric-pin'),button=$('#fabric-toggle');
  const hint=$('#fabric-status'),dermisButton=$('#dermis-toggle'),contrastButton=$('#dermis-contrast'),strengthInput=$('#dermis-strength'),modeInput=$('#dermis-mode');
  modeInput.onchange=()=>finish('Mode '+modeInput.value+'; choose skin to apply.');
  let strength=1;
  strengthInput.onchange=()=>{const value=Number(strengthInput.value);if(!Number.isFinite(value)||value<=0){strengthInput.value=String(strength);return;}finish('Grip strength '+value+'×; choose skin to apply.');strength=value;};
  let tool='fabric',contrast=false,contrastObserver=null,contrastTouched=false;
  const instruction=()=>tool==='dermis'?'Hold exposed skin and drag in any direction. '+modeInput.value+' mode; release to settle.':promptText;
  const waitingText=()=>tool==='dermis'?'Checking the actual tissue surface…':checking;
  const gripText=()=>tool==='dermis'?'Holding dermis. Drag in any direction; '+modeInput.value+' mode.':holding;
  function syncContrast(){
    if(!observer||!movable())return;
    if(contrastObserver===observer)return;
    const id=observer;contrastObserver=id;
    api('/api/fabric',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({phase:'contrast',observer:id,enabled:contrast})}).catch(()=>{if(contrastObserver===id)contrastObserver=null;});
  }
  contrastButton.onclick=()=>{contrast=!contrast;contrastTouched=true;contrastButton.setAttribute('aria-pressed',String(contrast));contrastObserver=null;if(!movable())$('[data-view="follow"]').click();else syncContrast();};
  const style=stylePanel(api,getState);
  const movable=()=>['room','follow'].includes(getLens());
  let active,local,observer,pose,aspect,requestedPose,heartbeat,raf,gapTimer;
  function ready(){
    const available=!!local||!!observer&&matchesPose(pose,requestedPose?.());
    if(!available){
      finish(framing);
      hint.textContent=framing;
    }else if(hint.textContent===framing){
      hint.textContent=!active?instruction():pin.classList.contains('held')?gripText():waitingText();
    }
    plane.setAttribute('aria-busy',String(!available));
    return available;
  }
  const send=gestureQueue(cmd=>api('/api/fabric',{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(cmd),
    signal:AbortSignal.timeout?.(1700),keepalive:cmd.phase==='end'
  }),cmd=>{
    if(cmd.id===active?.id)finish('View changed. Choose the surface again.');
  });

  function dispatch(phase){
    const {id,x,y}=active;
    if(gapTimer&&phase==='move')return;
    const kind=active.tool==='dermis'?{tool:'dermis',...(phase==='start'?{strength:active.strength,mode:active.mode}:{})}:{};
    if(active.observer)send({id,x,y,phase,observer:active.observer,...kind,
      ...(phase==='start'&&active.pose?{pose:active.pose}:{})});
    else return local?.({id,x,y,phase,...kind,pointerType:active.pointerType});
  }
  function finish(message=instruction()){
    if(!active)return;
    clearTimeout(gapTimer);gapTimer=null;
    clearInterval(heartbeat);
    cancelAnimationFrame(raf);raf=null;
    const pointer=active.pointer;
    dispatch('end');
    active=null;
    if(plane.hasPointerCapture(pointer))plane.releasePointerCapture(pointer);
    pin.hidden=true;
    hint.textContent=message;
  }
  function toggle(on,kind=tool){
    finish();tool=kind;
    if(on&&kind==='dermis')$('#dermis-panel').open=false;
    if(on)style.close();
    if(on&&!movable())$('[data-view="follow"]').click();
    if(on&&$('#world').clientHeight===0)$('[data-tab="thread"]').click();
    button.setAttribute('aria-pressed',String(on&&tool==='fabric'));
    dermisButton.setAttribute('aria-pressed',String(on&&tool==='dermis'));
    plane.hidden=$('#fabric-hint').hidden=!on;
    hint.textContent=instruction();
    if(on)ready();
  }
  function touch(e,dragging){
    const rect=plane.getBoundingClientRect();
    const point=fabricPoint(e.clientX,e.clientY,rect,observer?aspect:rect.width/rect.height,dragging);
    if(point){
      pin.style.left=(e.clientX-rect.left)+'px';
      pin.style.top=(e.clientY-rect.top)+'px';
    }
    return point;
  }
  function result(hit,evidence){
    if(!hit)return finish(tool==='dermis'?'No exposed, solver-mapped skin here.':missed);
    pin.classList.add('held');
    if(!gapTimer){
      const displacement=evidence?.normalMm;
      hint.textContent=tool==='dermis'&&Number.isFinite(displacement)?
        'Tissue response '+(displacement>=0?'+':'')+displacement.toFixed(1)+' mm · '+evidence.sites+' sites'+(Number.isFinite(evidence.surfaceMm)&&Number.isFinite(evidence.requestedMm)?' · finger '+evidence.requestedMm.toFixed(1)+' / skin '+evidence.surfaceMm.toFixed(1)+' mm':'')+(Number.isFinite(evidence.dragXmm)&&Number.isFinite(evidence.dragYmm)?' · drag X '+evidence.dragXmm.toFixed(1)+' / Y '+evidence.dragYmm.toFixed(1)+' mm':'')+' · release to settle.':gripText();
    }
  }
  plane.onpointerdown=e=>{
    if(active||!e.isPrimary||e.button!==0||!movable())return;
    e.preventDefault();
    if(!ready())return;
    const point=touch(e,false);
    if(!point){hint.textContent=tool==='dermis'?'Choose a visible skin surface.':missed;return}
    plane.setPointerCapture(e.pointerId);
    active={...point,observer,pose,id:gestureId(),pointer:e.pointerId,pointerType:e.pointerType,
      outfit:renderedOutfit(getState()),tool,strength,mode:modeInput.value};
    pin.classList.remove('held');pin.hidden=false;
    hint.textContent=waitingText();
    const hit=dispatch('start');
    if(!observer)result(hit);
    else{
      const deadline=performance.now()+4000;
      heartbeat=setInterval(()=>{
        if(performance.now()>deadline&&!pin.classList.contains('held')){
          finish('No response. Try the surface again.');return;
        }
        dispatch('move');
      },750);
    }
  };
  plane.onpointermove=e=>{
    if(e.pointerId!==active?.pointer)return;
    const point=touch(e,true);
    if(!point)return finish();
    Object.assign(active,point);
    if(!raf)raf=requestAnimationFrame(()=>{raf=null;if(active)dispatch('move')});
  };
  plane.onpointerup=e=>{
    if(e.pointerId!==active?.pointer)return;
    if(raf)dispatch('move');
    finish();
  };
  plane.onpointercancel=plane.onlostpointercapture=e=>{if(e.pointerId===active?.pointer)finish()};
  plane.oncontextmenu=e=>e.preventDefault();
  button.onclick=()=>toggle(plane.hidden||tool!=='fabric','fabric');
  dermisButton.onclick=()=>toggle(plane.hidden||tool!=='dermis','dermis');
  $('#style-toggle').addEventListener('click',()=>toggle(false));
  $('#fabric-done').onclick=()=>toggle(false);
  $('#fit-now').onclick=()=>toggle(true,'fabric');
  for(const b of document.querySelectorAll('[data-view]')){
    b.addEventListener('click',()=>{
      finish();
      if(!['room','follow'].includes(b.dataset.view))toggle(false);
    });
  }
  for(const name of ['blur','pagehide','resize'])window.addEventListener(name,()=>finish());
  document.addEventListener('visibilitychange',()=>{if(document.hidden)finish()});
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'){
      if(!plane.hidden)toggle(false);
      else style.close();
    }
  });
  return {
    local(fn){finish();observer=null;local=fn;if(!plane.hidden)ready()},
    contrast:()=>contrast,
    localDermis(evidence){if(active?.tool==='dermis'&&evidence?.id===active.id&&!active.observer)result(true,evidence.dermis);},
    // A missing JPEG isn't a new camera. Hide stale pixels immediately,
    // suspend moves and heartbeats, and allow no new pick while blank.
    // End before the server's three-second lease if the view stays absent.
    frameGap(){
      pose=null;
      if(active?.observer&&!gapTimer)gapTimer=setTimeout(()=>finish(framing),1600);
      hint.textContent=framing;
      plane.setAttribute('aria-busy','true');
    },
    stream(id,camera,ratio,requested){
      if(id!==observer||local||(active&&!matchesPose(active.pose,requested?.())))finish();
      observer=id;pose=camera;aspect=ratio;requestedPose=requested;local=null;
      if(contrastTouched&&contrastObserver!==id)syncContrast();
      if(!plane.hidden&&ready()&&gapTimer){
        clearTimeout(gapTimer);gapTimer=null;
        dispatch('move');
      }
    },
    refresh(){
      const state=getState();
      $('#silk-tools').hidden=!state.silk;
      $('#dermis-panel').hidden=!state.silk;
      if(!state.silk){
        if(!plane.hidden)toggle(false);
        style.close();return;
      }
      if(active&&active.outfit!==renderedOutfit(state))finish('Outfit changed. Choose a new spot.');
      if(active?.observer&&state.fabricHit?.id===active.id)result(state.fabricHit.hit,state.fabricHit.dermis);
      style.refresh();
    },
    finish
  };
}

const channels={
  Eyes:'gazeX gazeY focus blinkR blinkL squintR squintL wideR wideL offsetRX offsetRY offsetLX offsetLY',
  'Brows & cheeks':'innerBrow browUpR browUpL browDownR browDownL cheekRaiseR cheekRaiseL puff noseWrinkle noseFlare',
  Lips:'smileR smileL frownR frownL pucker funnel press upperLip lowerLip chinRaise',
  'Jaw & tongue':'jawOpen jawLeft jawRight tongueOut tongueUp tongueLeft tongueRight cheekL cheekR'
};
const lipGroups={
  'Corners':'stretchR stretchL dimpleR dimpleL',
  'Lip movement':'upperLiftR upperLiftL lowerDropR lowerDropL',
  'Lip contact':'lipSeal lipPart rollUpper rollLower'
};
function labelFor(key){
  return key.replace(/_/g,' ').replace(/([a-z])([A-Z])/g,'$1 $2').replace(/^./,x=>x.toUpperCase());
}

// Only export facial styling. Never save room state, messages or credentials.
export function saveLook(s){
  const {expression,expressionStrength,faceChannels,makeup,makeupStrokes=[]}=s;
  const look={expression,expressionStrength,faceChannels,makeup,makeupStrokes};
  if(makeup==='custom')look.makeupLayers=s.makeupLayers;
  return JSON.stringify({format:'silk-look-v1',look});
}
export function loadLook(text,state){
  const {format,look}=JSON.parse(text);
  const fields=['expression','expressionStrength','faceChannels','makeup','makeupStrokes'];
  const exact=(obj,keys)=>obj&&typeof obj==='object'&&!Array.isArray(obj)&&
    Object.keys(obj).length===keys.length&&keys.every(k=>Object.prototype.hasOwnProperty.call(obj,k));
  const custom=look?.makeup==='custom';
  if(custom)fields.push('makeupLayers');
  // No actions or partial layers. The server validates ranges, channel names
  // and stroke geometry atomically with the rest of the imported appearance.
  if(format!=='silk-look-v1'||!exact(look,fields)||!state.expressionNames.includes(look.expression)||
      !Array.isArray(look.makeupStrokes)||(custom&&(
        !exact(look.makeupLayers,Object.keys(state.makeupLayers))||
        !Object.values(look.makeupLayers).every(layer=>exact(layer,['color','amount']))))){
    throw Error('Invalid look');
  }
  return look;
}
function stylePanel(api,getState){
  const panel=$('#style-panel'),button=$('#style-toggle'),status=$('#style-status');
  const preset=$('#expression-name'),strength=$('#expression-strength');
  const inputs=new Map(),colors=new Map();
  let brush,signature,editing,pending=0,requests=Promise.resolve(),itemsOutfit;
  function showWardrobeItems(items){
    for(const [slot,labels] of [['top',items.tops],['bottom',items.bottoms]]){
      const menu=$('#wardrobe-'+slot);
      menu.replaceChildren(...Object.entries(labels).map(([key,label])=>new Option(label,key)));
      if(items.onePiece){
        const whole=new Option('Whole outfit: '+items.label,'');whole.disabled=true;menu.prepend(whole);menu.value='';
      }else menu.value=items[slot];
    }
  }
  function canApplyItems(){
    $('#assist-items').disabled=!getState().wardrobeItems||$('#assist-outfit').disabled||!$('#wardrobe-top').value||!$('#wardrobe-bottom').value;
  }
  function send(patch){
    pending++;
    status.textContent='Applying…';
    requests=requests.then(async()=>{
      try{
        const response=await api('/api/style',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify(patch)});
        if(patch.action==='fit_anchor'){const result=await response.json();if(result.wardrobeFit)getState().wardrobeFit=result.wardrobeFit;}
        status.textContent=patch.action==='reset_item_locations'?'Item locations reset.':
          patch.action==='assist_outfit'?'Outfit applied. No practice credit.':
          patch.action==='assist_items'?'Selected items applied. No practice credit.':
          patch.action==='fit_scale'?'Fit scale saved.':
          patch.action?'Movement started.':'';
        return true;
      }catch(e){
        status.textContent=patch.action==='reset_item_locations'?
          'Reset unconfirmed. Finish any photo or video capture and try again.':
          e.message==='HTTP 409'&&!practice.hidden?
          'Could not start. Check the name, space around the item, or current action.':e.message==='HTTP 409'?'Change unavailable. Check the look or wait for the current action to finish.':
          'Change unconfirmed. Check the connection.';
        return false;
      }finally{pending--}
    });
    return requests;
  }
  const practice=$('#style-practice'),list=$('#movement-list'),item=$('#object-list');
  let lastMenu;
  $('#perform-movement').onsubmit=e=>{
    e.preventDefault();
    const [action,target]=list.value.split('/');
    if(target)send({action,target});
  };
  $('#learn-movement').onsubmit=async e=>{
    e.preventDefault();
    const [base,target]=$('#movement-type').value.split(' ');
    const name=$('#movement-name').value.trim();
    if(await send({action:'explore',target,base,...(name?{name}:{})}))$('#movement-name').value='';
  };
  const resetItems=$('#reset-item-locations');
  resetItems.onclick=async()=>{
    resetItems.disabled=true;
    try{await send({action:'reset_item_locations'})}
    finally{resetItems.disabled=false}
  };
  $('#move-object').onsubmit=e=>{
    e.preventDefault();
    const destination=$('#object-destination').value;
    send({action:'move_object',target:item.value,...(destination?{destination}:{})});
  };
  for(const b of document.querySelectorAll('#self-makeup button')){
    b.onclick=()=>send(b.value==='none'?{action:'remove'}:{action:'apply',target:b.value});
  }
  function refreshPractice(state,busy){
    for(const b of document.querySelectorAll('#self-makeup button')){
      b.disabled=busy||(b.value==='none'&&state.makeup==='none'&&!state.makeupStrokes?.length);
    }
    if(practice.hidden)return;
    const {movements,objectNames,repertoire}=state;
    const key=JSON.stringify([movements,objectNames,state.observedMovements]);
    if(movements&&objectNames&&lastMenu!==key){
      lastMenu=key;
      const selected=list.value,previous=item.value;
      list.replaceChildren();item.replaceChildren();
      const dances=document.createElement('optgroup');
      dances.label='Dances';
      for(const name of ['Dance','Steps'])dances.append(new Option(name,'dance/'+name));
      list.append(dances);
      const seen=document.createElement('optgroup');
      seen.label='Learned by watching';
      for(const [name,info] of Object.entries(state.observedMovements||{})){
        seen.append(new Option(labelFor(name)+' · '+info.views+' observations'+(info.popularity!=null?' · interest '+Math.round(info.popularity*100):''),'dance/'+name));
      }
      if(seen.children.length)list.append(seen);
      for(const [kind,label,saved] of [['practice','Poses',false],['routine','Routines',false],
            ['practice','Her poses',true],['routine','Her routines',true]]){
        const group=document.createElement('optgroup');
        group.label=label;
        for(const name of movements[kind]){
          if(Object.hasOwn(repertoire||{},name)!==saved)continue;
          group.append(new Option(labelFor(name).replace(' ii',' II'),kind+'/'+name));
        }
        if(group.children.length)list.append(group);
      }
      for(const [id,name] of Object.entries(objectNames).sort((a,b)=>a[1].localeCompare(b[1]))){
        item.add(new Option(name,id));
      }
      if([...list.options].some(o=>o.value===selected))list.value=selected;
      if(previous in objectNames)item.value=previous;
    }
    $('#practice-status').textContent=state.paused?'Resume the Room to practice.':
      busy?labelFor(state.sequence||state.action)+' in progress…':state.last;
    for(const b of practice.querySelectorAll('button')){
      if(b!==resetItems)b.disabled=busy||!movements;
    }
  }
  $('#look-save').onclick=async()=>{
    try{
      await requests;
      const state=await (await api('/api/state')).json();
      const data=new Blob([saveLook(state)],{type:'application/json'});
      const link=document.createElement('a');
      link.href=URL.createObjectURL(data);
      link.download='silk-look.json';
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      status.textContent='Downloading expression and makeup…';
    }catch{status.textContent='Could not save this look. Check the connection.'}
  };
  const file=$('#look-file');
  $('#look-load').onclick=()=>file.click();
  file.onchange=async()=>{
    const selected=file.files[0];
    if(!selected)return;
    file.value='';
    try{
      if(selected.size>65536)throw Error('File too large');
      const patch=loadLook(await selected.text(),getState());
      if(await send(patch))status.textContent='Expression and makeup loaded.';
    }catch{status.textContent='Choose a valid Silk look file.'}
  };
  function choices(id,labels,select){
    const parent=$(id);
    parent.replaceChildren();
    for(const [value,title] of Object.entries(labels)){
      const b=document.createElement('button');
      b.value=value;
      if(id==='#outfits'){const label=document.createElement('span');label.className='choice-label';label.textContent=title;b.append(label);b.title=title;b.setAttribute('aria-label',title)}
      else b.textContent=title;
      b.onclick=()=>select(value);
      parent.append(b);
    }
  }
  function amount(parent,key,isLayer){
    const row=document.createElement(isLayer?'div':'label');
    row.className='style-amount';
    if(isLayer){
      // Each layer has independent hue and intensity controls.
      const color=document.createElement('input');
      color.type='color';color.setAttribute('aria-label',labelFor(key)+' color');
      color.onchange=()=>{editing=null;send({makeupLayers:{[key]:{color:color.value}}})};
      color.oninput=()=>{editing=color};
      color.onblur=()=>{if(editing===color)editing=null};
      row.append(color);
      colors.set(key,color);
    }
    const range=document.createElement('input'),out=document.createElement('output');
    const title=labelFor(key);
    range.type='range';range.max=100;range.min=/^(gaze|offset)/.test(key)?-100:0;
    range.setAttribute('aria-label',title+(isLayer?' amount':''));
    range.oninput=()=>{editing=range;out.textContent=range.value+'%'};
    range.onchange=()=>{
      editing=null;
      const value=Number(range.value)/100;
      send(isLayer?{makeupLayers:{[key]:{amount:value}}}:{faceChannels:{[key]:value}});
    };
    row.append(title,range,out);parent.append(row);
    inputs.set(key,{range,out,isLayer});
  }
  function build(state){
    brush=mountBrush($('#makeup-brush'),api,getState,send);
    for(const name of state.expressionNames||[])preset.add(new Option(name,name));
    preset.onchange=()=>send({expression:preset.value});
    strength.oninput=()=>{
      editing=strength;strength.nextElementSibling.textContent=strength.value+'%';
    };
    strength.onchange=()=>{
      editing=null;send({expressionStrength:Number(strength.value)/100});
    };
    $('#expression-reset').onclick=()=>send({expression:'Rest'});
    const groups=state.lipRig?{...channels,...lipGroups}:channels;
    for(const [name,keys] of Object.entries(groups)){
      const group=document.createElement('details'),heading=document.createElement('summary');
      heading.textContent=name;group.append(heading);
      for(const key of keys.split(' '))amount(group,key,false);
      $('#face-sliders').append(group);
    }
    const reset=document.createElement('button');
    reset.textContent='Clear fine adjustments';
    reset.onclick=()=>send({faceChannels:{}});
    $('#face-sliders').append(reset);
    choices('#looks',{none:'None',coral:'Coral',berry:'Berry'},makeup=>send({makeup}));
    for(const key of Object.keys(state.makeupLayers||{}))amount($('#cosmetics'),key,true);
    const wardrobe=Object.keys(state.wardrobe||{});
    choices('#outfits',state.wardrobe,target=>send({action:'change',target}));
    const menu=$('#instant-outfit');
    menu.replaceChildren(...wardrobe.map(k=>new Option(state.wardrobe[k],k)));
    menu.value=state.outfit;
    $('#assist-outfit').onclick=()=>send({action:'assist_outfit',target:menu.value});
    const top=$('#wardrobe-top'),bottom=$('#wardrobe-bottom');
    const items=state.wardrobeItems;
    if(items)showWardrobeItems(items);
    top.onchange=bottom.onchange=canApplyItems;
    $('#assist-items').onclick=()=>send({action:'assist_items',top:top.value,bottom:bottom.value});
    for(const b of document.querySelectorAll('[data-fit-scale]'))b.onclick=async()=>{
      const scope=b.dataset.fitScale,axis=b.dataset.fitAxis||'uniform',input=$('#fit-scale-'+scope+(axis==='uniform'?'':'-'+axis)),scale=Number(input.value),notice=$('#wardrobe-scale-status');
      if(!Number.isFinite(scale)||scale<=0){notice.textContent='Enter a positive fit scale.';return}
      b.disabled=true;notice.textContent='Resizing native fabric…';
      try{notice.textContent=await send({action:'fit_scale',scope,scale,outfit:getState().wardrobeFit.outfit,...(axis==='uniform'?{}:{axis})})?'Fit scale saved. Fabric settles in its new size.':'Fit scale not confirmed.'}
      finally{b.disabled=false}
    };
    $('#fit-outfit-pattern').onchange=async()=>{
      const box=$('#fit-outfit-pattern'),notice=$('#wardrobe-scale-status'),enabled=box.checked;
      box.disabled=true;
      try{const ok=await send({action:'outfit_pattern',enabled});notice.textContent=ok?(enabled?'Sewn construction selected; physical preparation may take time.':'Original construction selected.'):'Construction change not confirmed.';if(!ok)box.checked=!enabled}
      finally{box.disabled=false}
    };
    $('#fit-body-anchor').onchange=async()=>{
      const box=$('#fit-body-anchor'),notice=$('#wardrobe-scale-status'),enabled=box.checked;
      box.disabled=true;
      try{const ok=await send({action:'fit_anchor',enabled});notice.textContent=ok?'Body anchoring '+(enabled?'enabled.':'disabled; fabric remains elastic and collision-aware.'):'Anchor change not confirmed.';if(!ok)box.checked=!enabled}
      finally{box.disabled=false}
    };
    for(const b of document.querySelectorAll('[data-fit-default]'))b.onclick=async()=>{
      const scope=b.dataset.fitDefault,operation=b.dataset.fitOperation,notice=$('#wardrobe-scale-status');
      b.disabled=true;
      try{notice.textContent=await send({action:'fit_default',scope,operation,outfit:getState().wardrobeFit.outfit})?(operation==='save'?'Article default saved.':'Saved fit restored.'):'Article default not confirmed.'}
      finally{b.disabled=false}
    };
    for(const b of $('#outfits').children){
      const look=catalog['outfit_'+b.value.toLowerCase()]?.look;
      if(!look)continue;
      const [top,bottom,trim]=look.colors;
      b.style.setProperty('--swatch','linear-gradient(110deg,'+top+' 48%,'+bottom+' 48% 85%,'+trim+' 85%)');
    }
    choices('#hairstyles',{HairBraid:'Braid',HairLoose:'Loose'},target=>send({action:'hair',target}));
  }
  function refresh(){
    if(panel.hidden||pending)return;
    const state=getState();
    if(!brush)build(state);
    brush.refresh(state);
    const values=state.adjustments||[],key=values.join(',');
    if(signature!==key){
      signature=key;
      choices('#adjustments',Object.fromEntries(values.map(k=>[k,labelFor(k)])),
        target=>send({action:'adjust',target}));
    }
    const busy=state.paused||!!(state.actionId&&state.action!=='wait');
    refreshPractice(state,busy);
    const m=state.motor,last=state.lastPractice;
    $('#dressing-status').textContent=m?.layer?
      (m.incoming?'Putting on ':'Removing ')+m.layer+' garment · attempt '+m.attempt+
      (m.retry?' · adjusting grip':'')+' · '+Math.floor(state.progress*100)+'%':
      last?.name.startsWith('dress ')?last.error||'Finished · '+last.runs+' unassisted changes for this pair':'';
    $('#motion-history').textContent=m?m.name+' · '+(m.inferred?'Using model v'+m.version:'Learning from demonstration'):
      last?last.name+' · '+last.runs+' measured runs'+(last.status?' · '+last.status+
        (last.version?' · model v'+last.version:'')+(last.visual?' · '+last.visual+' visual checks':''):''):'';
    $('#assist-outfit').disabled=!!(state.sequence&&state.action!=='change'&&!state.sequence.startsWith('change '));
    const items=state.wardrobeItems;
    if(items&&itemsOutfit!==state.outfit){
      itemsOutfit=state.outfit;
      showWardrobeItems(items);
      if(Object.hasOwn(state.wardrobe||{},state.outfit))$('#instant-outfit').value=state.outfit;
      $('#wardrobe-items-note').textContent=items.onePiece?items.label+'. Applying separate pieces replaces this outfit.':items.label;
    }
    canApplyItems();
    const pattern=$('#fit-outfit-pattern'),patternRow=$('#fit-outfit-pattern-row');
    patternRow.hidden=state.outfit!=='Custom~Ivory~CloudSweaterShorts';
    if(!pattern.disabled)pattern.checked=state.outfitPatternVersion==='ivory-cloud/1';
    const fit=state.wardrobeFit;
    if(fit){
      const anchor=$('#fit-body-anchor');if(!anchor.disabled)anchor.checked=fit.bodyAnchoring!==false;
      const effective=n=>Number(n.toPrecision(6))+'×';
      const dimensions=(v)=>v?['width','length','depth'].map(axis=>effective(v[axis])).join(' / '):'';
      $('#wardrobe-scale-effective').textContent='Effective width / length / depth: '+Object.entries(fit.effectiveDimensions||{}).filter(([,v])=>v).map(([k,v])=>k[0].toUpperCase()+k.slice(1)+' '+dimensions(v)).join(' · ');
      for(const scope of ['outfit','top','bottom']){
        const values=fit.dimensions?.[scope]??null;
        $('#fit-scale-'+scope+'-row').hidden=!values;
        if(!values)continue;
        for(const axis of ['uniform','width','length','depth']){
          const input=$('#fit-scale-'+scope+(axis==='uniform'?'':'-'+axis));
          if(document.activeElement!==input)input.value=values[axis];
        }
        const defaults=$('#fit-default-'+scope),saved=fit.savedDefaults?.[scope];
        defaults.hidden=scope==='outfit'&&!fit.onePiece;
        if(!defaults.hidden)$('#fit-default-status-'+scope).textContent=saved?'Saved: '+['uniform','width','length','depth'].map(k=>k+' '+effective(saved[k])).join(' · '):'No custom article default saved.';
      }
    }
    $('#style-help').textContent=state.paused?'Resume to start a movement. You can still adjust fabric by hand.':
      busy?'She can move again after the current action.':'Choose a look or adjust the fit of her clothing.';
    for(const [id,active] of [['#outfits',state.outfit],['#hairstyles',state.hair],
        ['#adjustments',null],['#looks',state.makeup]]){
      for(const b of $(id).children){
        const selected=b.value===active;
        if(active)b.setAttribute('aria-pressed',String(selected));
        b.disabled=selected||(id!=='#looks'&&busy);
      }
    }
    if(document.activeElement!==preset)preset.value=state.expression;
    if(editing!==strength){
      strength.value=Math.round(100*state.expressionStrength);
      strength.nextElementSibling.textContent=strength.value+'%';
    }
    for(const [key,{range,out,isLayer}] of inputs){
      const layer=state.makeupLayers?.[key];
      const value=isLayer?layer?.amount:state.faceChannels?.[key];
      if(layer&&editing!==colors.get(key))colors.get(key).value=layer.color;
      if(editing===range)continue;
      range.value=Math.round((value??0)*100);
      out.textContent=value===undefined?'Auto':range.value+'%';
    }
  }
  for(const page of document.querySelectorAll('[data-style]'))page.onclick=()=>{
    for(const b of document.querySelectorAll('[data-style]')){
      b.setAttribute('aria-pressed',String(page===b));
      $('#style-'+b.dataset.style).hidden=page!==b;
    }
    $('#style-options').scrollTop=0;
    status.textContent='';
    refresh();
  };
  function close(){
    if(panel.hidden)return;
    panel.hidden=true;button.setAttribute('aria-expanded','false');
    button.focus();
  }
  $('#style-close').onclick=close;
  button.onclick=()=>{
    if(!panel.hidden)return close();
    panel.hidden=false;button.setAttribute('aria-expanded','true');
    refresh();
  };
  return {refresh,close};
}
