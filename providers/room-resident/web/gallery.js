// Media stays in authenticated requests. Neither access keys nor private URLs
// appear in the DOM, and leaving a view releases its images and video.
const $=id=>document.getElementById(id);
const valid=id=>typeof id==='string' && /^[a-f0-9]{32}$/.test(id);
const day=new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',year:'numeric'});
const clock=new Intl.DateTimeFormat(undefined,{hour:'numeric',minute:'2-digit'});
const title=item=>item.variant==='view-capture'?'3D view capture':item.variant==='photorealistic'?(item.pipelineFinal?'Photorealistic '+item.kind:item.checkpointSteps?'MFLUX checkpoint '+item.checkpointSteps+' test':'MFLUX photorealistic copy'):item.kind==='video'?'Video':item.lens==='front'?'Selfie':'Photo';
const lens=item=>item.lens==='front'?'Front':'Rear';
const pending=item=>item.status==='queued'||item.status==='rendering';
const transforming=job=>['queued','waiting','running'].includes(job.status);
const sampleLabel=item=>item.renderSamples?' · '+item.renderSamples+' ray samples':'';
const transformLabel=item=>(item.sourceVariant==='raw'?'From raw shutter preview':'From ray-traced image'+sampleLabel(item))+(item.checkpointSteps?' · checkpoint '+item.checkpointSteps:'');
const mediaPath=id=>'/api/roll/'+id;
function duration(item){
  const seconds=Math.round(item.frames/item.fps);
  return Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');
}
export function phase(item){
  if(item.status==='queued')return item.queuePosition?'Queued #'+item.queuePosition:'Queued';
  if(item.status==='cancelled')return 'Cancelled';
  if(item.status==='failed')return 'Render failed';
  if(item.status==='ready')return item.pipelineStage&&item.pipelineStage!=='complete'?(item.pipelineStage==='failed'?'Final inference failed':'Final inference '+item.pipelineStage):'';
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

export function transformDetail(job,now=Date.now()/1000){
  const parts=[job.stage||job.status],p=job.workProgress||{};
  const video=job.transformKind==='video';
  if(job.checkpointSteps||job.checkpointTarget)parts.push('Checkpoint '+(job.checkpointSteps||job.checkpointTarget));
  parts.push(job.useControls?'Depth + pose':'RGB-only');
  if(video)parts.push((p.framesCompleted??job.stepsCompleted??0)+'/'+(p.framesTotal??job.totalSteps??0)+' frames');
  if(Number.isFinite(p.denoiseTotal))parts.push((video?'Current frame: ':'')+'step '+p.denoiseCompleted+'/'+p.denoiseTotal);
  else if(!video&&job.status==='running'&&Number.isFinite(job.totalSteps))parts.push((job.stepsCompleted||0)+'/'+job.totalSteps+' steps');
  if(Number.isFinite(p.lastLogAt)){const age=Math.max(0,Math.round(now-p.lastLogAt));parts.push('Last output '+(age<60?age+'s':Math.floor(age/60)+'m')+' ago')}
  if(Number.isFinite(p.etaSeconds)&&job.status==='running')parts.push('~'+Math.ceil(p.etaSeconds/60)+' min remaining');
  if(job.error)parts.push(job.error);
  return parts.join(' · ');
}

function transformTitle(job){
  const media=job.transformKind==='video'?(job.sampleOneSecond?'Video sample':'Video'):'Photo';
  return media+(job.autoPipeline?' final inference · ':' inference · ')+(job.sourceVariant==='raw'?'Unrendered':'Ray-traced');
}

export function mountGallery(api){
  const roll=$('roll'), grid=$('roll-grid'), status=$('roll-status'), empty=$('roll-empty');
  const workPanel=$('roll-work'),workSummary=$('roll-work-summary'),workList=$('roll-work-list'),mediaWork=$('media-work');
  const dialog=$('media-dialog'), photo=$('media-photo'), video=$('media-video'), stage=$('media-stage');
  const zoom=$('media-zoom'), save=$('media-save'), controls=$('media-controls'), retry=$('media-retry'), progress=$('media-progress');
  const quality=$('media-quality'), notice=$('media-status'), placeholder=$('media-placeholder'), reload=$('media-refresh');
  const checkpointNow=$('media-checkpoint-now'),checkpointTest=$('media-checkpoint-test'),transform=$('media-transform'),transformResult=$('media-transform-result'),transformStatus=$('media-transform-status'),loraLabel=$('media-lora-label'),lora=$('media-lora');
  const promptPanel=$('media-prompt-panel'),promptText=$('media-prompt-text'),promptTrigger=$('media-prompt-trigger'),promptPreview=$('media-prompt-preview'),promptSave=$('media-prompt-save'),promptStatus=$('media-prompt-status'),usedPrompt=$('media-used-prompt'),deleteButton=$('media-delete');
  const inferenceControls=$('media-inference-controls'),useControls=$('media-use-controls'),controlStatus=$('media-control-status'),depthStrength=$('media-depth-strength'),poseStrength=$('media-pose-strength');
  const prioritizeButton=$('media-prioritize');
  const videoTest=$('media-video-test'),videoSource=$('media-video-source'),videoTemporal=$('media-video-temporal'),videoSummary=$('media-video-summary'),videoSample=$('media-video-sample'),videoFull=$('media-video-full');
  const tiles=new Map();
  let active=false, listTimer, listTicket=0, session;


  const hfPanel=$('media-hf-panel'),hfURL=$('media-hf-url'),hfBrowse=$('media-hf-browse'),hfFilter=$('media-hf-filter'),hfFiles=$('media-hf-files'),hfImport=$('media-hf-import'),hfStatus=$('media-hf-status'),hfRows=$('media-hf-rows');
  function hfFileList(view){
    if(!hfFiles)return;
    const existing=hfFiles.value,term=hfFilter.value.toLowerCase();
    hfFiles.replaceChildren();
    const files=(view.hfFiles||[]).filter(x=>x.filename.toLowerCase().includes(term));
    for(const f of files){
      const option=document.createElement('option');option.value=f.url;
      option.textContent=f.filename+(f.bytes!=null?' · '+(f.bytes/1e6).toFixed(1)+' MB':'');
      hfFiles.append(option);
    }
    if(files.some(f=>f.url===existing))hfFiles.value=existing;
    hfFiles.disabled=hfImport.disabled=!files.length;
    hfFilter.disabled=!(view.hfFiles||[]).length;
  }
  function showImported(view,items){
    if(!hfRows)return;
    view.hfSelection??=new Map();
    const signature=JSON.stringify(items);
    if(view.hfSignature===signature)return;
    view.hfSignature=signature;hfRows.replaceChildren();
    for(const item of items){
      const row=document.createElement('div');row.className='media-hf-row';
      const label=document.createElement('label');const checked=document.createElement('input');checked.type='checkbox';
      checked.disabled=item.status!=='ready';
      const selected=view.hfSelection.get(item.id)||{enabled:false,scale:1};
      if(view.hfWanted?.has(item.id)&&item.status==='ready'){selected.enabled=true;view.hfWanted.delete(item.id);}
      view.hfSelection.set(item.id,selected);
      checked.checked=selected.enabled;
      label.append(checked,document.createTextNode(' '+item.filename));row.append(label);
      const progress=document.createElement('p');progress.textContent=item.status==='ready'?'Downloaded · '+item.repo+' · '+(item.bytes/1e6).toFixed(1)+' MB':item.stage+(item.error?' · '+item.error:'');row.append(progress);
      const sl=document.createElement('label');sl.textContent='Strength ';
      const scale=document.createElement('input');scale.type='number';scale.step='any';scale.value=String(selected.scale);scale.disabled=item.status!=='ready';
      checked.onchange=()=>{selected.enabled=checked.checked;};
      scale.oninput=()=>{selected.scale=scale.valueAsNumber;};
      sl.append(scale);row.append(sl);hfRows.append(row);
    }
  }
  if(hfPanel){
    hfFilter.oninput=()=>{if(session)hfFileList(session)};
    hfBrowse.onclick=async()=>{const view=session;if(!view)return;hfBrowse.disabled=true;hfStatus.textContent='Finding available adapter files…';
      try{const result=await(await api('/api/lora/browse',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:hfURL.value})})).json();
        if(session!==view)return;view.hfFiles=result.files||[];hfFilter.value='';hfFileList(view);
        hfStatus.textContent='Found '+view.hfFiles.length+' safetensors files in '+result.repo+'. Choose one to download.';
      }catch(e){if(session===view)hfStatus.textContent='Lookup failed: '+e.message;}finally{hfBrowse.disabled=false;}
    };
    hfImport.onclick=async()=>{const view=session;if(!view||!hfFiles.value)return;hfImport.disabled=true;hfStatus.textContent='Queueing selected adapter…';
      try{const result=await(await api('/api/lora/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:hfFiles.value})})).json();
        if(session!==view)return;view.hfWanted??=new Set();view.hfWanted.add(result.id);view.hfSignature=null;hfStatus.textContent=result.stage+': '+result.filename;await inspect(view);
      }catch(e){if(session===view)hfStatus.textContent='Download not confirmed: '+e.message}
      finally{if(session===view)hfImport.disabled=!hfFiles.value;}
    };
  }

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
    tile.rawRequest?.abort();tile.rawRequest=null;if(tile.rawImage){tile.rawImage.hidden=true;tile.rawImage.removeAttribute('src')}
    tile.image.hidden=true;
    tile.image.removeAttribute('src');
  }

  async function loadRaw(tile){
    if(!tile.visible||!tile.item.preRender||tile.rawRequest)return;
    const request=tile.rawRequest=new AbortController();
    try{
      const url=await asset(tile.item.id,'raw','image/jpeg',request);
      if(tile.rawRequest!==request)return;
      tile.rawImage.src=url;tile.rawImage.hidden=false;
    }catch{if(tile.rawRequest===request){tile.rawRequest.abort();tile.rawRequest=null}}
  }

  async function loadTile(tile){
    if(!tile.visible)return;
    loadRaw(tile);
    if(tile.request||tile.item.preRender&&tile.item.status!=='ready')return;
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
    const pair=document.createElement('div'),rawButton=document.createElement('button'),rawImage=document.createElement('img'),rawFrame=document.createElement('span'),rawCaption=document.createElement('span'),transformBadge=document.createElement('span');
    entry.className='roll-entry';pair.className='roll-source-pair';rawButton.type='button';rawButton.className='roll-raw-tile';rawButton.setAttribute('aria-label','Open raw shutter preview');rawButton.setAttribute('aria-haspopup','dialog');rawButton.onclick=()=>open(item.id,'raw');rawImage.hidden=true;rawImage.alt='';rawImage.decoding='async';rawFrame.className='roll-frame';rawFrame.append(rawImage);rawCaption.className='roll-caption';rawCaption.textContent='Raw · '+clock.format(item.created*1000);rawButton.append(rawFrame,rawCaption);transformBadge.className='roll-transform-state';
    const cancel=document.createElement('button');
    cancel.className='roll-cancel';cancel.type='button';cancel.textContent='×';
    cancel.setAttribute('aria-label','Cancel queued '+title(item).toLowerCase());
    cancel.title='Cancel queued render';cancel.hidden=item.status!=='queued';
    button.className='roll-tile';
    button.dataset.id=item.id;
    button.setAttribute('aria-haspopup','dialog');
    button.onclick=()=>open(item.id,tiles.get(item.id)?.item.rawOnly?'raw':'rendered');
    image.hidden=true;image.alt='';image.decoding='async';
    const frame=document.createElement('span'),badge=document.createElement('span');
    const state=document.createElement('span'),caption=document.createElement('span');
    frame.className='roll-frame';badge.className='roll-video';
    state.className='roll-state';caption.className='roll-caption';
    if(item.kind==='video')badge.textContent='▶ '+duration(item);
    frame.append(image,badge,state);
    caption.textContent=item.variant==='photorealistic'?transformLabel(item):item.preRender?(item.autoPipelineJob?'Lighting pass':'Ray-traced')+sampleLabel(item)+' · '+clock.format(item.created*1000):lens(item)+' · '+clock.format(item.created*1000);
    button.append(frame,caption);
    pair.append(rawButton,button);entry.append(pair,cancel,transformBadge);rawButton.hidden=!item.preRender;entry.classList.toggle('roll-paired',!!item.preRender);
    const tile={entry,button,image,state,item,cancel,rawButton,rawImage,transformBadge};
    cancel.onclick=()=>tile.item.status==='queued'?cancelTile(tile):deletePhoto(tile.item);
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

  async function deletePhoto(item){
    if(!item||!['photo','video'].includes(item.kind)||item.status==='cancelled')return;
    const kind=item.kind==='video'?'video':'photo';
    const wording=item.variant==='photorealistic'?'Delete this test '+kind+' from the Room camera roll? The original is kept.':'Delete this '+kind+' from the Room camera roll?'+(pending(item)?' Its unfinished rendering will be cancelled.':'');
    if(!window.confirm(wording))return;
    const current=session;
    if(deleteButton)deleteButton.disabled=true;
    try{
      const result=await (await api(mediaPath(item.id)+'/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).json();
      if(result.id!==item.id||result.status!=='deleted')throw Error('Deletion not confirmed');
      if(session?.id===item.id){dialog.close();release()}
      draw(Array.from(grid.querySelectorAll('.roll-tile')).filter(b=>b.dataset.id!==item.id).map(b=>tiles.get(b.dataset.id).item));await refresh();
    }catch(e){if(current===session&&session)notice.textContent='Deletion not confirmed: '+e.message;else status.textContent='Deletion not confirmed. Refresh the camera roll.'}
    finally{if(deleteButton)deleteButton.disabled=false}
  }

  function workRow(label,description,fraction,action){
    const row=document.createElement('div');row.className='media-work-row';
    const heading=document.createElement(action?'button':'strong');heading.textContent=label;
    if(action){heading.type='button';heading.onclick=action;}
    const body=document.createElement('p');body.textContent=description;row.append(heading,body);
    if(fraction&&Number.isFinite(fraction[1])&&fraction[1]>0){const progress=document.createElement('progress');progress.max=fraction[1];progress.value=fraction[0]||0;progress.setAttribute('aria-label',label+' progress');row.append(progress)}
    return row;
  }
  function transformFraction(job){
    const p=job.workProgress||{};
    return job.transformKind==='video'?[p.framesCompleted??job.stepsCompleted??0,p.framesTotal??job.totalSteps]:Number.isFinite(p.denoiseTotal)?[p.denoiseCompleted,p.denoiseTotal]:job.status==='running'?[job.stepsCompleted,job.totalSteps]:null;
  }
  function drawWork(items,work){
    if(!workPanel)return;
    const byId=new Map(items.map(item=>[item.id,item]));
    const transforms=work?.transforms||items.flatMap(item=>(item.transformJobs||[]).filter(transforming));
    const renders=items.filter(pending),training=work?.training||[];
    const active=transforms.length+renders.length+training.length;
    workPanel.hidden=!active;
    workSummary.textContent='Media activity · '+transforms.length+' inference · '+renders.length+' render'+(training.length?' · training':'');
    const rows=[];
    for(const job of [...transforms].sort((a,b)=>Number(b.status==='running')-Number(a.status==='running')||a.created-b.created)){
      const item=byId.get(job.sourceCaptureId);
      rows.push(workRow(transformTitle(job),transformDetail(job),transformFraction(job),item?()=>open(item.id,item.kind==='video'?'rendered':job.sourceVariant):null));
    }
    for(const job of training)rows.push(workRow('LoRA training',job.stage+' · '+(job.stepsCompleted||0)+'/'+job.totalSteps+' updates'+(job.checkpointSteps?' · saved checkpoint '+job.checkpointSteps:''),[job.stepsCompleted,job.totalSteps]));
    for(const item of renders)rows.push(workRow((item.kind==='video'?'Video':'Photo')+' Blender render',renderDetail(item)+(work?.blenderPaused&&item.status==='queued'?' · Paused for local model work':''),item.status==='rendering'?[item.completed,item.frames]:null,()=>open(item.id)));
    workList.replaceChildren(...rows);
  }
  function draw(items,work=null){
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
      if(tile.item.status!==item.status){tile.request?.abort();tile.request=null;tile.image.hidden=true;tile.image.removeAttribute('src')}
      tile.item=item;
      tile.button.dataset.status=item.status;
      tile.state.textContent=phase(item);tile.rawButton.hidden=!item.preRender;tile.entry.classList.toggle('roll-paired',!!item.preRender);
      const current=(item.transformJobs||[]).find(transforming);tile.transformBadge.textContent=current?transformDetail(current):'';
      const deletable=['photo','video'].includes(item.kind)&&item.status!=='cancelled';tile.cancel.hidden=!deletable;tile.cancel.title=item.status==='queued'?'Cancel queued render':'Delete this '+item.kind;tile.cancel.setAttribute('aria-label',tile.cancel.title);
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
    empty.hidden=items.length>0;drawWork(items,work);
    const waiting=items.filter(item=>item.status==='queued').length;
    const running=items.filter(item=>item.status==='rendering').length;
    const tests=items.reduce((sum,item)=>sum+(item.transformJobs||[]).filter(transforming).length,0);
    status.textContent=[running&&running+' rendering',waiting&&waiting+' queued',tests&&tests+' photorealistic test(s)',
      (running||waiting)&&'Tap a preview for details'].filter(Boolean).join(' · ');
  }

  async function refresh(){
    clearTimeout(listTimer);
    if(!active||session||document.hidden)return;
    const ticket=++listTicket;
    let delay=12000;
    if(!tiles.size&&empty.hidden)status.textContent='Loading photos and videos…';
    try{
      const payload=await (await api('/api/roll?work=1',{cache:'no-store'})).json(),list=Array.isArray(payload)?payload:payload.items;
      if(ticket!==listTicket)return;
      draw(list.filter(item=>valid(item.id)&&item.status!=='cancelled'),Array.isArray(payload)?null:payload);
      if(payload.transforms?.length||payload.training?.length||list.some(item=>pending(item)||(item.transformJobs||[]).some(transforming)))delay=3000;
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
    const raw=view.variant==='raw',master=item.status==='ready'&&!raw,movie=master&&item.kind==='video';
    clearViewer();
    const request=view.download=new AbortController();
    placeholder.textContent=master?'Loading full resolution…':raw?'Loading raw shutter preview…':'Waiting for ray-traced output';
    quality.textContent=raw?'Raw shutter preview — before ray tracing':item.variant==='photorealistic'?'MFLUX copy · '+transformLabel(item):master?'Ray-traced original'+sampleLabel(item):'Camera preview';
    try{
      if(!raw&&item.preRender&&!master){placeholder.textContent='Ray-traced photo not ready';return}
      const url=await asset(item.id,raw?'raw':master?'master':'preview',movie?'video/mp4':'image/jpeg',request);
      if(view!==session||request!==view.download)return;
      const el=movie?video:photo;
      el.src=url;
      el.hidden=false;
      placeholder.textContent='';
      if(!movie)photo.alt=title(item)+' · '+quality.textContent;
      if(!master&&!raw)return;
      zoom.hidden=movie;
      save.href=url;
      save.download='Room-'+item.id+(raw?'-raw':'')+'.'+(movie?'mp4':'jpg');
      save.hidden=false;
      controls.hidden=(raw&&item.variant!=='view-capture')||!item.controlData;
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
      $('media-title').textContent=view.variant==='raw'?(item.rawOnly?'3D view capture':'Raw shutter preview'):title(item);
      $('media-date').textContent=day.format(item.created*1000)+' · '+clock.format(item.created*1000);
      const meta=[lens(item)+' camera'];
      if(item.status==='ready'&&view.variant!=='raw'){
        meta.push(item.width+' × '+item.height);
        if(item.kind==='video')meta.push(item.fps+' fps');
        if(item.phone)meta.push('Saved on phone');
        if(item.importedLoras?.length)meta.push(item.importedLoras.map(x=>x.filename+' × '+x.scale).join(', '));
      }
      $('media-meta').textContent=meta.join(' · ');
      retry.hidden=item.status!=='failed'&&item.pipelineStage!=='failed'&&item.pipelineStage!=='stopped';
      retry.disabled=false;
      notice.textContent=renderDetail(item)+(item.autoPipelineError?' · '+item.autoPipelineError:'');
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
      view.item=item;if(prioritizeButton){prioritizeButton.hidden=item.status!=='queued';prioritizeButton.disabled=item.queuePosition===1;prioritizeButton.textContent=item.queuePosition===1?'At front of render queue':'Move render to front'}if(deleteButton){deleteButton.hidden=!['photo','video'].includes(item.kind)||item.status==='cancelled';deleteButton.textContent='Delete this '+item.kind;deleteButton.disabled=false}
      showTransform(view,item);
      if(view.status!==item.status||!view.download){
        view.status=item.status;
        showAsset(view,item);
      }
      if(pending(item)||(item.transformJobs||[]).some(transforming)||(item.checkpointOptions||[]).some(x=>x.active)||(item.importedLoraOptions||[]).some(x=>['queued','downloading'].includes(x.status)))delay=2500;
    }catch{
      if(view!==session||ticket!==view.ticket)return;
      notice.textContent='Couldn’t load capture details.';
      reload.hidden=false;
      placeholder.textContent='';
    }finally{
      if(delay&&view===session&&ticket===view.ticket)view.timer=setTimeout(()=>inspect(view),delay);
    }
  }

  function showTransform(view,item){
    const isVideo=item.kind==='video',vopt=item.videoOptions||{},hasVideo=isVideo&&(vopt.raw||vopt.rendered);
    if(videoTest){
      videoTest.hidden=!hasVideo;
      if(hasVideo){
        videoSource.options[0].disabled=!vopt.raw;videoSource.options[1].disabled=!vopt.rendered;
        if(!view.videoInitialized){view.videoInitialized=true;videoSource.value=vopt.rendered?'rendered':'raw';}
        if(!vopt[videoSource.value])videoSource.value=vopt.raw?'raw':'rendered';
        const selectedFrames=view.sampleOneSecond?Math.min(item.fps,item.frames):item.frames;
        if(videoSample){videoSample.setAttribute('aria-pressed',String(!!view.sampleOneSecond));videoFull.setAttribute('aria-pressed',String(!view.sampleOneSecond));}
        videoSummary.textContent=(selectedFrames/item.fps).toFixed(2)+' s · '+item.fps+' fps · '+selectedFrames+' frames. '+(view.sampleOneSecond?'First-second sample; original video stays unchanged.':'Converts the entire video.');
      }
    }
    const variant=isVideo&&hasVideo?videoSource.value:view.variant,raw=variant==='raw',eligible=hasVideo||item.kind==='photo'&&(raw?(item.preRender||item.rawOnly):item.status==='ready');
    transform.hidden=loraLabel.hidden=!eligible;
    transform.textContent=isVideo?(view.sampleOneSecond?(raw?'Test first second (unrendered)':'Test first second (ray-traced)'):(raw?'Transform unrendered video':'Transform ray-traced video')):(raw?'Photorealistic transform of raw preview':'Photorealistic transform of rendered photo');
    if(promptPanel)promptPanel.hidden=!eligible;
    if(hfPanel){hfPanel.hidden=!eligible;if(eligible)showImported(view,item.importedLoraOptions||[]);}
    if(inferenceControls){
      inferenceControls.hidden=!eligible;const option=isVideo?{available:!!vopt[variant+'Controls'],weightsReady:item.controlOptions?.weightsReady,faceCount:0}:item.controlOptions?.byVariant?.[variant]||item.controlOptions||{available:false};
      if(isVideo){if(!view.videoControlInitialized){view.videoControlInitialized=true;useControls.checked=false}if(!option.available)useControls.checked=false;}else if(view.controlAvailable!==option.available){view.controlAvailable=option.available;useControls.checked=false}
      useControls.disabled=!option.available;depthStrength.disabled=poseStrength.disabled=!option.available||!useControls.checked;
      controlStatus.textContent=option.available?(option.faceCount?'Aligned depth + body pose + '+option.faceCount+' facial landmarks.':'Aligned depth + body pose; this older capture has no dense facial geometry.')+(option.weightsReady?'':' Union weights are installing; guided requests wait.'): 'No aligned pose/depth on this capture. RGB-only.';
      if(isVideo&&hasVideo)controlStatus.textContent=useControls.checked?'Frame-matched depth and pose enabled.':'RGB-only video inference (previous model settings). No ControlNet. Temporal guidance remains adjustable.';
      if(!isVideo&&option.available&&!useControls.checked)controlStatus.textContent='RGB-only photo inference. Captured depth and pose are available if you enable them.';
      if(item.controlsUsed?.length)controlStatus.textContent+=' This result used '+item.controlsUsed.join(' and ')+' controls.';
      view.controlOption=option;
    }
    if(mediaWork){const active=(item.transformJobs||[]).filter(transforming);mediaWork.hidden=!active.length;mediaWork.replaceChildren(...active.map(job=>workRow(transformTitle(job),transformDetail(job),transformFraction(job))));}
    if(!eligible){checkpointNow.hidden=checkpointTest.hidden=true;transformResult.hidden=true;transformStatus.textContent=isVideo&&item.variant!=='photorealistic'?'No recorded timeline or completed aligned depth/pose archive is available for this video yet.':'';return}
    if(promptText&&!view.promptInitialized){
      view.promptInitialized=true;promptText.value=item.imagePrompt?.text??'Natural photograph of the same scene and visible subjects. Preserve existing clothing, pose, hair, composition and framing. Realistic diffuse lighting, natural colors, photographic detail.';
      promptTrigger.checked=item.imagePrompt?.includeTrigger??true;promptStatus.textContent='';
    }
    if(usedPrompt){usedPrompt.hidden=!item.generationPrompt;usedPrompt.textContent=item.generationPrompt?'Prompt used to create this photo: '+item.generationPrompt:''}
    const opts=item.transformOptions||[],signature=JSON.stringify(opts);
    if(view.optionSignature!==signature){const previous=lora.value;view.optionSignature=signature;lora.replaceChildren();const none=document.createElement('option');none.value='';none.textContent='No LoRA (base model)';lora.append(none);for(const option of opts){const o=document.createElement('option');o.value=option.id;o.textContent=option.label;lora.append(o)}lora.value=opts.some(x=>x.id===previous)?previous:''}
    const jobs=(item.transformJobs||[]).filter(j=>j.sourceVariant===variant&&(!isVideo||!!j.sampleOneSecond===!!view.sampleOneSecond));
    const activeJob=jobs.find(transforming),latest=activeJob||jobs[0];
    transform.disabled=!!activeJob||!!view.requesting;
    const checkpoint=(item.checkpointOptions||[]).find(x=>x.active)||(item.checkpointOptions||[])[0];
    view.checkpointOption=checkpoint;view.transformOptions=opts;updatePromptPreview();checkpointTest.hidden=!checkpoint?.active;checkpointNow.hidden=!checkpoint?.savedSteps;
    checkpointNow.disabled=checkpointTest.disabled=!!activeJob||!!view.requesting;
    if(checkpoint){const scope=isVideo?(view.sampleOneSecond?' 1-second sample':' full video'):'';checkpointTest.textContent='Test'+scope+' next checkpoint ('+checkpoint.targetSteps+'/'+checkpoint.totalSteps+')';checkpointNow.textContent='Test'+scope+' saved checkpoint now ('+checkpoint.savedSteps+'/'+checkpoint.totalSteps+')'}
    transformResult.hidden=!latest?.resultId&&!item.finalCaptureId;
    transformResult.onclick=()=>{if(latest?.resultId||item.finalCaptureId)open(latest?.resultId||item.finalCaptureId)};
    if(view.requesting)return;
    if(latest){
      transformStatus.textContent=transformDetail(latest);
    }else if(checkpoint?.active&&checkpoint.savedSteps)transformStatus.textContent='Test saved checkpoint now: replay '+Math.max(0,checkpoint.completedSteps-checkpoint.savedSteps)+' completed unsaved updates plus any in-progress update when training resumes. Test next checkpoint avoids that replay.';
    else transformStatus.textContent=checkpoint?.active?'Checkpoint tests wait for a saved training boundary, then resume training automatically. Original captures stay unchanged.':'Test only: fixed model, seed and strength. Original captures stay unchanged.';
  }
  function updatePromptPreview(){
    if(!promptPreview||!session)return;
    const text=promptText.value,include=promptTrigger.checked;
    const trigger=session.transformOptions?.find(x=>x.id===lora.value)?.trigger||'';
    const checkpoint=session.checkpointOption?.trigger||'';
    const full=t=>include&&t?t+(text?', '+text:''):text;
    promptPreview.textContent='Actual normal-transform prompt: '+full(trigger)+(session.checkpointOption&&full(checkpoint)!==full(trigger)?'\nCheckpoint-test prompt: '+full(checkpoint):'');
  }
  if(promptText){promptText.oninput=updatePromptPreview;promptTrigger.onchange=updatePromptPreview;lora.onchange=updatePromptPreview;
    promptSave.onclick=async()=>{const view=session;if(!view)return;const sent={text:promptText.value,includeTrigger:promptTrigger.checked};promptSave.disabled=true;
      try{const result=await (await api(mediaPath(view.id)+'/prompt',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(sent)})).json();if(session===view){promptStatus.textContent='Saved as default for future tests.';if(promptText.value===sent.text&&promptTrigger.checked===sent.includeTrigger){promptText.value=result.text;promptTrigger.checked=result.includeTrigger;updatePromptPreview()}}}
      catch(e){if(session===view)promptStatus.textContent='Save not confirmed: '+e.message}
      finally{promptSave.disabled=false}
    }
  }
  if(useControls)useControls.onchange=()=>{depthStrength.disabled=poseStrength.disabled=useControls.disabled||!useControls.checked;if(session?.item)showTransform(session,session.item)};
  if(deleteButton)deleteButton.onclick=()=>deletePhoto(session?.item);
  if(prioritizeButton)prioritizeButton.onclick=async()=>{const view=session;if(!view)return;prioritizeButton.disabled=true;
    try{await api(mediaPath(view.id)+'/prioritize',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});await inspect(view)}
    catch(e){if(view===session)notice.textContent='Queue priority not confirmed: '+e.message;prioritizeButton.disabled=false}
  };
  async function submitTransform(checkpointTrain=null,now=false){
    const view=session;if(!view||transform.hidden||view.requesting||(checkpointTrain?(now?checkpointNow.disabled:checkpointTest.disabled):transform.disabled))return;
    view.requesting=true;transform.disabled=checkpointTest.disabled=checkpointNow.disabled=true;
    transformStatus.textContent=checkpointTrain?'Queueing checkpoint test…':'Queueing photorealistic test…';
    const selected=checkpointTrain?null:lora.value;
    const custom=promptText?{promptText:promptText.value,includeTrigger:promptTrigger.checked}:{};
    if(hfPanel){const chosen=[...(view.hfSelection||new Map())].filter(([id,v])=>v.enabled).map(([id,v])=>({id,scale:v.scale}));if(chosen.some(v=>!Number.isFinite(v.scale))){view.requesting=false;transform.disabled=checkpointTest.disabled=checkpointNow.disabled=false;transformStatus.textContent='Enter a numeric strength for each selected LoRA.';return}custom.importedLoras=chosen;}
    if(useControls)Object.assign(custom,{useControls:useControls.checked&&!useControls.disabled,depthStrength:Number(depthStrength.value),poseStrength:Number(poseStrength.value)});
    const isVideo=view.item?.kind==='video',variant=isVideo?videoSource.value:view.variant;
    if(isVideo)Object.assign(custom,{sampleOneSecond:!!view.sampleOneSecond,temporalStrength:Number(videoTemporal.value)});
    const signature=JSON.stringify({selected,checkpointTrain,now,variant,...custom});
    if(!view.transformRequest||view.transformRequest.signature!==signature)view.transformRequest={id:crypto.randomUUID().replaceAll('-',''),lora:selected,checkpointTrain,checkpointNow:now,signature,...custom};
    try{
      const result=await (await api(mediaPath(view.id)+'/transform',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({requestId:view.transformRequest.id,variant,lora:view.transformRequest.lora||null,checkpointTrain,checkpointNow:now,...custom})})).json();
      if(session!==view)return;
      view.transformRequest=null;view.requesting=false;transformStatus.textContent='Test accepted: '+result.stage;await inspect(view);
    }catch(e){if(session===view)transformStatus.textContent='Request not confirmed. Retry to reuse this receipt. '+e.message}
    finally{if(session===view){view.requesting=false;if(view.transformRequest)transform.disabled=checkpointTest.disabled=checkpointNow.disabled=false}}
  }
  if(videoTest)for(const el of [videoSource,videoTemporal])el.oninput=()=>{if(session?.item)showTransform(session,session.item)};
  if(videoSample){videoSample.onclick=()=>{if(session?.item){session.sampleOneSecond=true;showTransform(session,session.item)}};videoFull.onclick=()=>{if(session?.item){session.sampleOneSecond=false;showTransform(session,session.item)}};}
  transform.onclick=()=>submitTransform();
  checkpointTest.onclick=()=>{if(session?.checkpointOption) return submitTransform(session.checkpointOption.id)};
  checkpointNow.onclick=()=>{if(session?.checkpointOption?.savedSteps) return submitTransform(session.checkpointOption.id,true)};

  function release(){
    if(!session)return;
    clearTimeout(session.timer);
    clearViewer();session=null;
    if(active)refresh();
  }
  function open(id,variant='rendered'){
    if(!valid(id))return;
    release();
    clearTimeout(listTimer);listTicket++;
    session={id,ticket:0,variant};
    checkpointNow.hidden=checkpointTest.hidden=transform.hidden=transformResult.hidden=loraLabel.hidden=true;transformStatus.textContent='';if(promptPanel)promptPanel.hidden=true;if(hfPanel){hfPanel.hidden=true;hfPanel.open=false;hfRows.replaceChildren();hfFiles.replaceChildren();hfFiles.disabled=hfFilter.disabled=hfImport.disabled=true;hfStatus.textContent='';}if(inferenceControls)inferenceControls.hidden=true;if(videoTest)videoTest.hidden=true;if(deleteButton)deleteButton.hidden=true;if(prioritizeButton)prioritizeButton.hidden=true;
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
      const response=await api(mediaPath(view.id)+'/controls'+(view.variant==='raw'&&view.item?.variant==='view-capture'?'?variant=raw':''),{signal:controller.signal,cache:'no-store'});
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
    if(!view||(view.status!=='failed'&&!['failed','stopped'].includes(view.item?.pipelineStage))||retry.disabled)return;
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
