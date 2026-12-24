// Media stays in authenticated requests. Neither access keys nor private URLs
// appear in the DOM, and leaving a view releases its images and video.
const $=id=>document.getElementById(id);
const valid=id=>typeof id==='string' && /^[a-f0-9]{32}$/.test(id);
const day=new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',year:'numeric'});
const clock=new Intl.DateTimeFormat(undefined,{hour:'numeric',minute:'2-digit'});
const title=item=>item.kind==='video'?'Video':item.lens==='front'?'Selfie':'Photo';
const lens=item=>item.lens==='front'?'Front':'Rear';
const pending=item=>item.status==='queued'||item.status==='rendering';
const mediaPath=id=>'/api/roll/'+id;
function duration(item){
  const seconds=Math.round(item.frames/item.fps);
  return Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');
}
export function phase(item){
  if(item.status==='queued')return item.queuePosition?'Queued #'+item.queuePosition:'Queued';
  if(item.status==='cancelled')return 'Cancelled';
  if(item.status==='failed')return 'Render failed';
  if(item.status==='ready')return '';
  if(item.completed===item.frames)return 'Saving';
  if(item.kind==='video')return 'Rendering '+Math.floor(item.completed*100/item.frames)+'%';
  if(item.tilesTotal)return item.tilesDone+'/'+item.tilesTotal+' tiles done';
  if(item.samples)return 'Sample '+item.sample+'/'+item.samples;
  return 'Rendering';
}

// A tile can take much longer than its neighbors. Show measured counts, never
// extrapolate a finish time from Blender’s per-tile estimate.
export function renderDetail(item){
  const details=[];
  if(item.status==='queued'){
    return item.queuePosition?'Waiting in queue · Position '+item.queuePosition:'Queued';
  }
  if(item.status==='cancelled')return 'Removed from camera roll.';
  if(item.status==='failed')return item.error||'Rendering failed.';
  if(item.status!=='rendering')return '';
  if(item.completed===item.frames)details.push('Saving original…');
  else if(item.frames>1)details.push('Rendering frame '+(item.completed+1)+' of '+item.frames);
  else {
    details.push(item.tilesTotal?item.tilesDone+' of '+item.tilesTotal+' tiles done':'Rendering');
    if(item.samples&&(!item.tilesTotal||item.tilesDone<item.tilesTotal))
      details.push('Sample '+item.sample+' of '+item.samples);
  }
  const age=item.logAge;
  if(Number.isFinite(age)){
    const since=age<60?age+'s':Math.floor(age/60)+'m';
    details.push(age<15?'Log just updated':'Last log update '+since+' ago');
  }
  return details.join(' · ');
}

export function mountGallery(api){
  const roll=$('roll'), grid=$('roll-grid'), status=$('roll-status'), empty=$('roll-empty');
  const dialog=$('media-dialog'), photo=$('media-photo'), video=$('media-video'), stage=$('media-stage');
  const zoom=$('media-zoom'), save=$('media-save'), controls=$('media-controls'), retry=$('media-retry'), progress=$('media-progress');
  const quality=$('media-quality'), notice=$('media-status'), placeholder=$('media-placeholder'), reload=$('media-refresh');
  const tiles=new Map();
  let active=false, listTimer, listTicket=0, session;

  // Each object URL belongs to one tile or viewer. Abort covers downloads
  // still in flight, including large files on a slow private Wi-Fi network.
  async function asset(id,part,type,controller){
    const timeout=setTimeout(()=>controller.abort(),part==='master'?180000:20000);
    try{
      const response=await api(mediaPath(id)+'/'+part,{signal:controller.signal,cache:'no-store'});
      const blob=await response.blob();
      controller.signal.throwIfAborted();
      if(!blob.size||blob.type!==type)throw Error('Unexpected media');
      const url=URL.createObjectURL(blob);
      controller.signal.addEventListener('abort',()=>URL.revokeObjectURL(url),{once:true});
      return url;
    }finally{clearTimeout(timeout)}
  }

  const observer=new IntersectionObserver(entries=>{
    for(const entry of entries){
      const tile=tiles.get(entry.target.dataset.id);
      if(tile?.button!==entry.target)continue;
      tile.visible=entry.isIntersecting;
      if(tile.visible)loadTile(tile);
      else clearTile(tile);
    }
  },{root:roll,rootMargin:'240px 0px'});

  function clearTile(tile){
    tile.request?.abort();
    tile.request=null;
    tile.image.hidden=true;
    tile.image.removeAttribute('src');
  }

  async function loadTile(tile){
    if(!tile.visible||tile.request)return;
    const request=tile.request=new AbortController();
    try{
      const url=await asset(tile.item.id,'preview','image/jpeg',request);
      if(tile.request!==request)return;
      tile.image.src=url;
      tile.image.hidden=false;
    }catch{
      // Preview generation can trail the shutter receipt. Try the next poll.
      if(tile.request===request)clearTile(tile);
    }
  }

  function makeTile(item){
    const entry=document.createElement('div'),button=document.createElement('button'),image=document.createElement('img');
    entry.className='roll-entry';
    const cancel=document.createElement('button');
    cancel.className='roll-cancel';cancel.type='button';cancel.textContent='×';
    cancel.setAttribute('aria-label','Cancel queued '+title(item).toLowerCase());
    cancel.title='Cancel queued render';cancel.hidden=item.status!=='queued';
    button.className='roll-tile';
    button.dataset.id=item.id;
    button.setAttribute('aria-haspopup','dialog');
    button.onclick=()=>open(item.id);
    image.hidden=true;image.alt='';image.decoding='async';
    const frame=document.createElement('span'),badge=document.createElement('span');
    const state=document.createElement('span'),caption=document.createElement('span');
    frame.className='roll-frame';badge.className='roll-video';
    state.className='roll-state';caption.className='roll-caption';
    if(item.kind==='video')badge.textContent='▶ '+duration(item);
    frame.append(image,badge,state);
    caption.textContent=lens(item)+' · '+clock.format(item.created*1000);
    button.append(frame,caption);
    entry.append(button,cancel);
    const tile={entry,button,image,state,item,cancel};
    cancel.onclick=()=>cancelTile(tile);
    tiles.set(item.id,tile);
    observer.observe(button);
    return tile;
  }

  async function cancelTile(tile){
    if(tile.item.status!=='queued'||tile.cancel.disabled)return;
    tile.cancel.disabled=true;
    try{
      const result=await (await api(mediaPath(tile.item.id)+'/cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).json();
      if(result.id!==tile.item.id||result.status!=='cancelled')throw Error('Unconfirmed cancellation');
      // Remove the confirmed entry immediately; the next refresh reconciles the list.
      draw(Array.from(grid.querySelectorAll('.roll-tile')).filter(b=>b.dataset.id!==tile.item.id).map(b=>tiles.get(b.dataset.id).item));
      await refresh();
    }catch{
      await refresh();
      status.textContent='Could not confirm cancellation. Check the current capture status.';
    }finally{tile.cancel.disabled=false}
  }

  function draw(items){
    const ids=new Set(items.map(item=>item.id));
    for(const [id,tile] of tiles)if(!ids.has(id)){
      observer.unobserve(tile.button);
      clearTile(tile);
      tiles.delete(id);
    }
    const changed=items.length!==grid.querySelectorAll('.roll-tile').length ||
      Array.from(grid.querySelectorAll('.roll-tile')).some((b,i)=>b.dataset.id!==items[i].id);
    let lastDay='';
    if(changed)grid.replaceChildren();
    for(const item of items){
      const tile=tiles.get(item.id)||makeTile(item);
      if(tile.item.status!==item.status)clearTile(tile);
      tile.item=item;
      tile.button.dataset.status=item.status;
      tile.state.textContent=phase(item);
      tile.cancel.hidden=item.status!=='queued';
      const date=day.format(item.created*1000);
      tile.button.setAttribute('aria-label',[title(item),tile.button.lastChild.textContent,date,phase(item)].filter(Boolean).join(', '));
      if(changed){
        if(date!==lastDay){
          const header=document.createElement('h3');
          header.textContent=lastDay=date;
          grid.append(header);
        }
        grid.append(tile.entry);
      }
      loadTile(tile);
    }
    empty.hidden=items.length>0;
    const waiting=items.filter(item=>item.status==='queued').length;
    const running=items.filter(item=>item.status==='rendering').length;
    status.textContent=[running&&running+' rendering',waiting&&waiting+' queued',
      (running||waiting)&&'Tap a preview for details'].filter(Boolean).join(' · ');
  }

  async function refresh(){
    clearTimeout(listTimer);
    if(!active||session||document.hidden)return;
    const ticket=++listTicket;
    let delay=12000;
    if(!tiles.size&&empty.hidden)status.textContent='Loading photos and videos…';
    try{
      const list=await (await api('/api/roll',{cache:'no-store'})).json();
      if(ticket!==listTicket)return;
      draw(list.filter(item=>valid(item.id)&&item.status!=='cancelled'));
      if(list.some(pending))delay=3000;
    }catch{
      if(ticket===listTicket)status.textContent='Camera roll unavailable. Try refreshing.';
    }finally{
      if(ticket===listTicket)listTimer=setTimeout(refresh,delay);
    }
  }

  function setActive(value){
    active=value;
    if(active)return refresh();
    clearTimeout(listTimer);listTicket++;
    observer.disconnect();
    for(const tile of tiles.values())clearTile(tile);
    tiles.clear();grid.replaceChildren();
    status.textContent='';empty.hidden=true;
  }

  function magnify(on){
    stage.classList.toggle('original-size',on);
    zoom.setAttribute('aria-pressed',String(on));
    zoom.textContent=on?'Fit':'Actual size';
    if(on){
      stage.scrollLeft=(stage.scrollWidth-stage.clientWidth)/2;
      stage.scrollTop=(stage.scrollHeight-stage.clientHeight)/2;
    }
  }
  function clearViewer(){
    magnify(false);
    zoom.hidden=save.hidden=controls.hidden=photo.hidden=video.hidden=true;
    session?.controlDownload?.abort();
    controls.disabled=false;
    save.removeAttribute('href');photo.removeAttribute('src');
    if(video.hasAttribute('src')){
      video.pause();
      video.removeAttribute('src');
      video.load();
    }
    session?.download?.abort();
    if(session)session.download=null;
  }
  async function showAsset(view,item){
    const master=item.status==='ready', movie=master&&item.kind==='video';
    clearViewer();
    const request=view.download=new AbortController();
    placeholder.textContent=master?'Loading full resolution…':'Waiting for preview';
    quality.textContent=master?'Ray-traced original':'Camera preview';
    try{
      const url=await asset(item.id,master?'master':'preview',movie?'video/mp4':'image/jpeg',request);
      if(view!==session||request!==view.download)return;
      const el=movie?video:photo;
      el.src=url;
      el.hidden=false;
      placeholder.textContent='';
      if(!movie)photo.alt=title(item)+' · '+quality.textContent;
      if(!master)return;
      zoom.hidden=movie;
      save.href=url;
      save.download='Room-'+item.id+'.'+(movie?'mp4':'jpg');
      save.hidden=false;
      controls.hidden=!item.controlData;
    }catch{
      if(view!==session||view.download!==request)return;
      view.download=null;
      if(master){
        placeholder.textContent='Couldn’t load the original.';
        reload.hidden=false;
      }else placeholder.textContent=pending(item)?'Waiting for preview':'No preview available';
    }
  }

  async function inspect(view){
    if(view!==session)return;
    clearTimeout(view.timer);
    const ticket=++view.ticket;
    let delay=0;
    try{
      const item=await (await api(mediaPath(view.id),{cache:'no-store'})).json();
      if(view!==session||ticket!==view.ticket)return;
      if(item.id!==view.id)throw Error('Mismatched capture');
      $('media-title').textContent=title(item);
      $('media-date').textContent=day.format(item.created*1000)+' · '+clock.format(item.created*1000);
      const meta=[lens(item)+' camera'];
      if(item.status==='ready'){
        meta.push(item.width+' × '+item.height);
        if(item.kind==='video')meta.push(item.fps+' fps');
        if(item.phone)meta.push('Saved on phone');
      }
      $('media-meta').textContent=meta.join(' · ');
      retry.hidden=item.status!=='failed';
      retry.disabled=false;
      notice.textContent=renderDetail(item);
      progress.hidden=!pending(item);
      if(item.status==='rendering'&&item.frames>1){
        progress.max=item.frames;
        progress.value=item.completed;
      }else if(item.status==='rendering'&&item.tilesTotal){
        progress.max=item.tilesTotal;
        progress.value=item.tilesDone;
      }else if(item.status==='rendering'&&item.samples){
        progress.max=item.samples;
        progress.value=item.sample;
      }else progress.removeAttribute('value');
      if(view.status!==item.status||!view.download){
        view.status=item.status;
        showAsset(view,item);
      }
      if(pending(item))delay=2500;
    }catch{
      if(view!==session||ticket!==view.ticket)return;
      notice.textContent='Couldn’t load capture details.';
      reload.hidden=false;
      placeholder.textContent='';
    }finally{
      if(delay&&view===session&&ticket===view.ticket)view.timer=setTimeout(()=>inspect(view),delay);
    }
  }

  function release(){
    if(!session)return;
    clearTimeout(session.timer);
    clearViewer();session=null;
    if(active)refresh();
  }
  function open(id){
    if(!valid(id))return;
    release();
    clearTimeout(listTimer);listTicket++;
    session={id,ticket:0};
    retry.hidden=reload.hidden=progress.hidden=true;
    $('media-title').textContent='Camera roll';
    $('media-date').textContent=$('media-meta').textContent=quality.textContent=notice.textContent='';
    placeholder.textContent='Loading…';
    if(!dialog.open)dialog.showModal();
    inspect(session);
  }

  // Give a thumbnail in Messages the same viewer and ownership checks.
  function link(img,id,kind){
    if(!valid(id))return;
    const button=document.createElement('button');
    button.className='media-link';
    button.setAttribute('aria-label',kind==='video'?'Open video':'Open photo');
    button.setAttribute('aria-haspopup','dialog');
    button.onclick=()=>open(id);
    img.replaceWith(button);
    button.append(img);
    const label=document.createElement('span');
    label.textContent=kind==='video'?'▶ Video':'Photo';
    button.append(label);
  }

  controls.onclick=async()=>{
    const view=session;
    if(!view||controls.hidden||controls.disabled)return;
    controls.disabled=true;
    const controller=view.controlDownload=new AbortController();
    try{
      const response=await api(mediaPath(view.id)+'/controls',{signal:controller.signal,cache:'no-store'});
      const blob=await response.blob();
      if(view!==session||controller.signal.aborted)return;
      if(blob.type!=='application/zip'||!blob.size)throw Error('Missing control archive');
      const url=URL.createObjectURL(blob),link=document.createElement('a');
      link.href=url;link.download='Room-'+view.id+'.controls.zip';
      link.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch{
      if(view===session&&!controller.signal.aborted)notice.textContent='Couldn’t download depth and pose data.';
    }finally{
      if(view===session){controls.disabled=false;view.controlDownload=null}
    }
  };
  retry.onclick=async()=>{
    const view=session;
    if(!view||view.status!=='failed'||retry.disabled)return;
    retry.disabled=true;
    try{
      await api(mediaPath(view.id)+'/retry',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
      if(session===view)inspect(view);
    }catch{
      if(session!==view)return;
      retry.disabled=false;
      notice.textContent='Couldn’t confirm the retry. Reload to check progress.';
      reload.hidden=false;
    }
  };
  zoom.onclick=()=>magnify(zoom.getAttribute('aria-pressed')!=='true');
  photo.onclick=()=>{if(!zoom.hidden)zoom.click()};
  $('media-close').onclick=()=>dialog.close();
  dialog.onclose=()=>{if(!dialog.open)release()};
  reload.onclick=()=>{reload.hidden=true;inspect(session)};
  $('roll-refresh').onclick=refresh;
  document.addEventListener('visibilitychange',()=>{if(!document.hidden&&active&&!session)refresh()});
  window.addEventListener('pagehide',()=>{
    const wasActive=active;
    setActive(false);
    dialog.close();release();
    active=wasActive;
  });
  window.addEventListener('pageshow',e=>{if(e.persisted&&active)refresh()});
  return {setActive,open,link};
}
