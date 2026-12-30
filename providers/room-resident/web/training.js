// Owner-only local MFLUX dataset workflow. No training is launched here.
export function mountTraining(api,resourceBudget=()=>null){
  const $=s=>document.querySelector(s), list=$('#training-sources'), status=$('#training-status');
  const form=$('#training-upload'), files=$('#training-files'), photoFiles=$('#training-photo-files'),photoName=$('#training-photo-name'), count=$('#training-count'), trigger=$('#training-trigger');
  let active=false,poll,chunkBytes=32768,epoch=0,refreshing=null,inventoryLoaded=false;
  const openOnArrival=new Set(),knownSources=new Set();
  const sources=new Map(),edits=new Set(),errors=new Map();
  const datasetSelect=$('#training-dataset-select'),runStart=$('#training-run-start'),runFeedback=$('#training-run-feedback'),runsNode=$('#training-runs');let datasets=[],datasetSignature='',runSignature='',trainRequest=null,startingRun=false,parents=[],parentSignature='';const modeSelect=$('#training-mode'),parentSelect=$('#training-parent'),modelName=$('#training-model-name'),historySelect=$('#training-history');
  const post=async(path,obj)=>(await api(path,{method:'POST',signal:undefined,headers:{'Content-Type':'application/json'},body:JSON.stringify(obj)})).json();
  const get=async path=>(await api(path,{signal:undefined})).json();
  mountPromptNavigation();
  let latestInventory=null,latestInventoryEpoch=0;
  const groups=mountTrainingGroups(api,updateGroupViews);
  if($('#training-groups-jump'))$('#training-groups-jump').onclick=()=>$('#training-groups')?.scrollIntoView({block:'start'});
  const imported=mountImportedLoras(api),imagePrompt=mountGlobalImagePrompt(api),scenePrompt=mountSceneDescriptionPrompt(api),compute=mountTrainingCompute(api);
  const quinnModel=mountQuinnModel(api);
  const captionPrompt=$('#training-caption-prompt'),captionSave=$('#training-caption-save'),captionSaveStatus=$('#training-caption-save-status'),recaptionAll=$('#training-recaption-all'),recaptionStatus=$('#training-recaption-status'),recaptionProgress=$('#training-recaption-progress');
  let savedCaptionPrompt=null,captionPromptDirty=false,captionPromptSaving=false,captionPromptPending=null,recaptionRequest=null,recaptionSending=false;
  function saveCaptionPrompt(){
    if(!captionPrompt)return Promise.resolve();
    if(captionPromptPending)return captionPromptPending;
    const prompt=captionPrompt.value;captionPromptSaving=true;captionSave.disabled=true;captionSaveStatus.textContent='Saving caption prompt…';
    const task=(async()=>{
      try{const value=await post('/api/training/caption-prompt',{prompt});savedCaptionPrompt=value.prompt;captionPromptDirty=captionPrompt.value!==savedCaptionPrompt;captionSaveStatus.textContent=captionPromptDirty?'Saved previous draft; current edit is unsaved.':'Caption prompt saved on Mac.';return value}
      catch(e){captionSaveStatus.textContent='Caption prompt not saved: '+e.message;throw e}
      finally{captionPromptSaving=false;captionSave.disabled=false;captionPromptPending=null}
    })();
    captionPromptPending=task;return task;
  }
  if(captionPrompt){
    captionPrompt.oninput=()=>{captionPromptDirty=captionPrompt.value!==savedCaptionPrompt;captionSaveStatus.textContent=captionPromptDirty?'Unsaved caption prompt — press Save':'Saved on Mac'};
    captionSave.onclick=()=>saveCaptionPrompt().catch(()=>{});
    recaptionAll.onclick=async()=>{
      if(recaptionSending)return;recaptionSending=true;recaptionAll.disabled=true;recaptionStatus.textContent='Saving edits and queuing recaption…';
      try{
        if(captionPromptPending)await captionPromptPending;while(captionPromptDirty||captionPrompt.value!==savedCaptionPrompt)await saveCaptionPrompt();
        await flush();if(!recaptionRequest)recaptionRequest=crypto.randomUUID().replaceAll('-','');
        const receipt=await post('/api/training/recaption-all',{requestId:recaptionRequest});recaptionRequest=null;
        recaptionStatus.textContent=receipt.frameCount+' selected frames across '+(receipt.sourceCount??receipt.videoCount)+' sources queued for recaption. Existing captions remain until replacements succeed.';
        await refresh();
      }catch(e){recaptionStatus.textContent='Recaption receipt not confirmed: '+e.message+'. Retry safely; the same request is retained.'}
      finally{recaptionSending=false;recaptionAll.disabled=false}
    };
  }
  const rentedCaptionButton=$('#training-rented-captions'),rentedCaptionStatus=$('#training-rented-captions-status');
  let rentedCaptionState={},rentedCaptionSending=false;
  const rentedSlots=$('#training-rented-caption-parallel'),rentedSlotsSave=$('#training-rented-caption-parallel-save');
  let rentedSlotsDirty=false;
  if(rentedSlots)rentedSlots.oninput=()=>{rentedSlotsDirty=true};
  if(rentedSlotsSave)rentedSlotsSave.onclick=async()=>{
    try{const parallel=Number(rentedSlots.value);if(!Number.isInteger(parallel)||parallel<1)throw new Error('Enter a positive whole number of slots');await post('/api/training/rented-captions',{parallel});rentedSlotsDirty=false;await refresh()}
    catch(e){rentedCaptionStatus.textContent=e.message}
  };
  function renderRentedCaptions(data){
    if(!rentedCaptionButton||!rentedCaptionStatus)return;
    rentedCaptionState=data.rentedCaptions||{};
    if(rentedSlots&&!rentedSlotsDirty&&document.activeElement!==rentedSlots)rentedSlots.value=rentedCaptionState.requestedParallel??8;
    const phase=rentedCaptionState.phase||'idle';
    const running=['preparing','renting','loading','captioning','scaling','stopping','releasing'].includes(phase);
    const pending=(data.sources||[]).some(s=>['queued','running'].includes(s.captionJob?.status)&&(s.captionJob?.pending||[]).length);
    rentedCaptionButton.textContent=running?'Stop rented caption assistance':'Assist pending captions with rented GPU';
    rentedCaptionButton.disabled=rentedCaptionSending||(!running&&(!pending||!data.compute?.configured))||['stopping','releasing'].includes(phase);
    rentedCaptionStatus.textContent='Rented captions: '+phase+' · '+(rentedCaptionState.completed||0)+' saved · '+(rentedCaptionState.activeParallel||0)+' active slots / '+(rentedCaptionState.requestedParallel??8)+' requested'+(rentedCaptionState.queued!=null?' / '+rentedCaptionState.queued+' initial pending':'')+(rentedCaptionState.gpu?' · '+rentedCaptionState.gpu:'')+(rentedCaptionState.error?' · '+rentedCaptionState.error:'');
  }
  if(rentedCaptionButton)rentedCaptionButton.onclick=async()=>{
    if(rentedCaptionSending)return;rentedCaptionSending=true;rentedCaptionButton.disabled=true;
    try{
      await flush();
      const enabled=!['preparing','renting','loading','captioning','scaling','stopping','releasing'].includes(rentedCaptionState.phase);
      await post('/api/training/rented-captions',{enabled,...(enabled&&rentedSlots?{parallel:Number(rentedSlots.value)}:{})});rentedSlotsDirty=false;await refresh();
    }catch(e){rentedCaptionStatus.textContent='Rented caption request not confirmed: '+e.message}
    finally{rentedCaptionSending=false;if(latestInventory)renderRentedCaptions(latestInventory)}
  };
  function renderCaptionSettings(data){
    renderRentedCaptions(data);
    if(!captionPrompt)return;
    const cfg=data.captionSettings;
    if(cfg&&!captionPromptDirty&&!captionPromptSaving&&document.activeElement!==captionPrompt){savedCaptionPrompt=cfg.prompt;captionPrompt.value=cfg.prompt;captionSaveStatus.textContent='Caption prompt saved on Mac';}
    const ready=(data.sources||[]).filter(s=>s.status==='ready'),count=ready.reduce((n,s)=>n+(s.frames||[]).filter(f=>f.selected).length,0);
    recaptionAll.textContent='Recaption all '+count+' selected frames';recaptionAll.disabled=recaptionSending||!count;
    const jobs=ready.map(s=>s.captionJob).filter(j=>j?.recaption);
    if(jobs.length){
      const total=jobs.reduce((n,j)=>n+j.total,0),done=jobs.reduce((n,j)=>n+j.completed,0),pending=jobs.reduce((n,j)=>n+(j.pending||[]).length,0),errors=jobs.reduce((n,j)=>n+(j.errors||[]).length,0),skipped=jobs.reduce((n,j)=>n+(j.skipped||0),0);
      recaptionProgress.textContent='Recaption: '+done+' of '+total+' replacements saved · '+pending+' pending · '+errors+' errors · '+skipped+' skipped.';
    }else recaptionProgress.textContent='';
  }

  const note=text=>{status.textContent=text};
  const sleep=ms=>new Promise(r=>setTimeout(r,ms));
  const encode=buf=>{let s='';for(const b of new Uint8Array(buf))s+=String.fromCharCode(b);return btoa(s)};
  async function fingerprint(file){
    const a=await file.slice(0,65536).arrayBuffer(),b=await file.slice(Math.max(0,file.size-65536)).arrayBuffer();
    const info=new TextEncoder().encode([file.name,file.size,file.lastModified].join('|'));
    const all=new Uint8Array(a.byteLength+b.byteLength+info.length);
    all.set(new Uint8Array(a));all.set(new Uint8Array(b),a.byteLength);all.set(info,a.byteLength+b.byteLength);
    return [...new Uint8Array(await crypto.subtle.digest('SHA-256',all))].map(n=>n.toString(16).padStart(2,'0')).join('');
  }
  function node(tag,text){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n}
  const normalize=angle=>(angle%360+360)%360;
  const uploadProgress=s=>s.status==='uploading'?'Uploaded '+Math.round(s.received/s.size*100)+'% — reselect the same file to resume':s.status==='sampling'?(s.kind==='photos'?'Processing photos ':'Sampling ')+s.progress+'/'+(s.total||s.samples):s.status==='error'?'Processing failed: '+s.error:s.status==='ready'?s.frames.length+(s.kind==='photos'?' photos':' sampled frames')+(s.photoErrors?.length?' · '+s.photoErrors.length+' failed':''):s.status;
  async function flush(){
    while(edits.size)await Promise.all([...edits]);
    if(errors.size)throw errors.values().next().value;
  }
  function draw(v){
    const offset=normalize(v.rotation-v.previewRotation);
    v.img.style.transform='translate(-50%, -50%) rotate('+offset+'deg)';
    v.img.classList.toggle('quarter-turn',offset%180!==0);
  }
  function preview(v,rotation,stamp){
    if(v.loading)return v.loading;
    const load=(async()=>{
      try{
        const response=await api('/api/training/preview/'+v.source+'/'+v.index);
        const url=URL.createObjectURL(await response.blob());
        // Decode before replacing the displayed bitmap. The local CSS
        // rotation remains visible during the fetch, including later taps.
        try{const image=new Image();image.src=url;await image.decode()}
        catch(e){URL.revokeObjectURL(url);throw e}
        if(!v.card.isConnected){URL.revokeObjectURL(url);return}
        const old=v.url;v.url=url;v.img.src=url;v.previewRotation=rotation;v.previewStamp=stamp;draw(v);
        if(old)URL.revokeObjectURL(old);
      }catch(e){v.img.alt='Preview unavailable — refresh'}
    })();
    v.loading=load;
    load.finally(()=>{if(v.loading===load)v.loading=null});
    return load;
  }
  function pending(v){
    v.saved.textContent=v.failed?'Not saved — retry the edit':v.drain?'Saving frame change…':v.receipt||'';
  }
  function queueEdit(v,patch){
    Object.assign(v.unsent,patch);v.localEpoch=++epoch;v.failed=false;errors.delete(v);
    if(v.drain){pending(v);return v.drain}
    const task=(async()=>{
      // Initial or previously acknowledged preview fetch and this frame's
      // writes are ordered, but no other frame waits on them.
      if(v.loading)await v.loading;
      while(Object.keys(v.unsent).length){
        const change=v.unsent;v.unsent={};
        try{
          const saved=await post('/api/training/frame/'+v.source+'/'+v.index,change);
          v.server=saved;v.localEpoch=++epoch;const owner=sources.get(v.source);if(owner){owner.source={...owner.source,frames:(owner.source.frames||[]).map(f=>f.index===saved.index?saved:f)};updateOverview(owner)}
          const receipts=[];if(Object.hasOwn(change,'caption'))receipts.push(saved.caption?'Caption saved':'Caption cleared and saved');if(Object.hasOwn(change,'selected'))receipts.push(saved.selected?'Selected — saved':'Excluded — saved');if(Object.hasOwn(change,'rotation'))receipts.push('Rotation saved');v.receipt=receipts.join(' · ');
          for(const key of Object.keys(v.unsent))if((key==='rotation'?normalize(saved[key]||0):saved[key])===v.unsent[key])delete v.unsent[key];
          if(!Object.hasOwn(v.unsent,'rotation')&&Object.hasOwn(change,'rotation'))v.rotation=normalize(saved.rotation||0);
          if(!Object.hasOwn(v.unsent,'selected')&&Object.hasOwn(change,'selected'))v.box.checked=saved.selected;
          draw(v);
          // Only fetch this card, after its latest queued orientation has
          // settled. Rapid taps coalesce to their absolute final rotation.
          if(!Object.hasOwn(v.unsent,'rotation')&&v.previewRotation!==normalize(saved.rotation||0)){
            await preview(v,normalize(saved.rotation||0),v.stamp);
          }
        }catch(e){
          // Preserve the optimistic edit and show an explicit failed save.
          // A later click retries the latest absolute value, not old deltas.
          v.unsent={...change,...v.unsent};v.failed=true;errors.set(v,e);note('Could not save frame '+v.index+': '+e.message);break;
        }
      }
    })();
    v.drain=task;edits.add(task);pending(v);
    task.finally(()=>{edits.delete(task);if(v.drain===task)v.drain=null;v.localEpoch=++epoch;pending(v)});
    return task;
  }
  function makeFrame(source,f,grid){
    const card=node('div');card.className='training-frame';
    const picture=node('div');picture.className='training-preview';
    const img=node('img');img.alt=f.name||'Frame at '+f.seconds+' seconds';img.loading='lazy';picture.append(img);card.append(picture);
    const label=node('label'),box=node('input');box.type='checkbox';box.checked=f.selected;
    const time=node('span',' '+(f.name||f.seconds+'s'));label.append(box,time);card.append(label);
    const caption=node('textarea');caption.rows=2;caption.value=f.caption||'';caption.placeholder='Describe the image';caption.setAttribute('aria-label','Caption for '+(f.name||'frame '+f.seconds+' seconds'));card.append(caption);
    const controls=node('div');controls.className='training-rotation';
    const saved=node('span');saved.className='training-save-state';saved.setAttribute('role','status');const frameStatus=node('span');frameStatus.className='training-frame-state';
    const v={source,index:f.index,card,img,box,time,caption,saved,frameStatus,receipt:'',rotation:normalize(f.rotation||0),previewRotation:normalize(f.rotation||0),server:f,unsent:{},localEpoch:0,stamp:f.seconds+':'+f.sharpness};
    box.setAttribute('aria-label','Select this frame for source captioning');
    if(groups.enabled)label.append(node('span',' · caption selection'));
    if(groups.enabled){
      const groupLabel=node('label'),groupBox=node('input'),groupText=node('span');groupLabel.className='training-group-member';groupBox.type='checkbox';groupLabel.append(groupBox,groupText);
      card.append(groupLabel);Object.assign(v,{groupLabel,groupBox,groupText});
      groupBox.onchange=()=>groups.edit({source,index:v.index,seconds:v.server.seconds,included:groupBox.checked});
      syncGroupFrame(v);
    }
    box.onchange=()=>queueEdit(v,{selected:box.checked});
    caption.onchange=()=>queueEdit(v,{caption:caption.value});
    for(const [delta,text] of [[-90,'↶ Rotate left'],[90,'↷ Rotate right']]){
      const button=node('button',text);button.type='button';
      button.onclick=()=>{v.rotation=normalize(v.rotation+delta);draw(v);queueEdit(v,{rotation:v.rotation})};
      controls.append(button);
    }
    const clear=node('button','Clear this caption');clear.type='button';clear.onclick=()=>{caption.value='';queueEdit(v,{caption:''})};
    card.append(controls,clear,frameStatus,saved);grid.append(card);draw(v);preview(v,v.rotation,v.stamp);return v;
  }
  function syncFrame(v,f,requestEpoch){
    if(v.drain||v.failed||v.localEpoch>requestEpoch)return;
    v.server=f;v.box.checked=f.selected;syncGroupFrame(v);
    if(document.activeElement!==v.caption)v.caption.value=f.caption||'';
    v.rotation=normalize(f.rotation||0);v.stamp=f.seconds+':'+f.sharpness;v.time.textContent=' '+(f.name||f.seconds+'s');draw(v);
    if(v.previewRotation!==v.rotation||v.previewStamp!==v.stamp)preview(v,v.rotation,v.stamp);
  }
  function syncGroupFrame(v){
    if(!v.groupBox)return;
    const g=groups.current();v.groupLabel.hidden=!g;
    v.groupBox.checked=!!g&&groups.includes(v.source,v.server);
    v.groupBox.disabled=groups.busy();
    v.groupText.textContent=g?' Include in '+g.name:'';
  }
  function syncGroupSource(v){
    if(v.groupActions){
      v.groupActions.hidden=!groups.current();
      for(const button of v.groupButtons)button.disabled=groups.busy()||v.source.status!=='ready';
      if(v.associateButton){const assigned=groups.associated(v.source.id);v.associateButton.textContent=assigned?'Remove source from this group (keep in library)':'Add source to this group';v.associateButton.disabled=groups.busy()}
    }
    for(const f of v.frames.values())syncGroupFrame(f);
  }
  function updateGroupViews(){
    if(latestInventory)reconcileSources(latestInventory,latestInventoryEpoch);
    if(groups.enabled)$('#training-prepare').disabled=!groups.current()||groups.busy();
    if(datasetSelect&&latestInventory)renderRuns(latestInventory);
    const destination=$('#training-upload-destination');if(destination)destination.textContent=groups.current()?'Upload into '+groups.current().name+'. New sampled frames join this group; other groups are unchanged.':'Upload to the source library (no active group).';
  }
  function updateOverview(v){
    const s=v.source,selected=(s.frames||[]).filter(f=>f.selected),filled=selected.filter(f=>(f.caption||'').trim()).length;
    v.summaryCount.textContent=selected.length+' selected · '+filled+' captioned · '+(s.frames||[]).length+(s.kind==='photos'?' total photos':' total frames');
    if(groups.current())v.summaryCount.textContent+=' · '+(s.frames||[]).filter(f=>groups.includes(s.id,f)).length+' in '+groups.current().name;
    v.summaryContext.textContent=v.contextSaved||'No saved source context';v.summaryContext.classList.toggle('training-context-empty',!v.contextSaved);
    const j=s.captionJob;v.summaryStatus.textContent=s.status==='ready'?(j?.recaption?'Recaption: '+j.completed+'/'+j.total+' saved'+(j.status==='paused'?' (paused)':j.status==='complete'?' (finished)':''):v.jobStatus==='running'||v.jobStatus==='queued'?'Captioning in progress':v.jobStatus==='paused'?'Captioning paused':''):uploadProgress(s);
    const first=(groups.current()&&!groups.library()?((s.frames||[]).find(f=>groups.includes(s.id,f))||selected[0]||(s.frames||[])[0]):selected[0]),key=first?s.id+':'+first.index+':'+normalize(first.rotation||0)+':'+first.seconds+':'+first.sharpness:null;
    if(v.thumbWanted===key)return;
    v.thumbWanted=key;v.thumb.hidden=true;v.thumbEmpty.hidden=false;v.thumbEmpty.textContent=first?'Loading…':'No selected frame';
    if(v.thumbUrl){URL.revokeObjectURL(v.thumbUrl);v.thumbUrl=null}
    if(!first)return;
    (async()=>{
      try{
        const response=await api('/api/training/preview/'+s.id+'/'+first.index);
        const url=URL.createObjectURL(await response.blob());
        if(v.thumbWanted!==key||!v.section.isConnected){URL.revokeObjectURL(url);return}
        v.thumbUrl=url;v.thumb.src=url;v.thumb.hidden=false;v.thumbEmpty.hidden=true;
      }catch(e){if(v.thumbWanted===key)v.thumbEmpty.textContent='Preview unavailable'}
    })();
  }
  function setExpanded(v,expanded){
    v.expanded=expanded;v.editor.hidden=!expanded;v.arrow.textContent=expanded?'▾':'▸';
    v.summary.setAttribute('aria-expanded',String(expanded));
    if(expanded)syncSource(v,v.source,epoch);
  }
  function makeSource(s,expanded=false){
    const section=node('article');section.className='training-source';
    const summary=node('button');summary.type='button';summary.className='training-source-summary';summary.setAttribute('aria-expanded',String(expanded));
    const icon=node('div');icon.className='training-source-icon';const thumb=node('img');thumb.alt='First selected frame';thumb.hidden=true;const thumbEmpty=node('span','No selected frame');icon.append(thumb,thumbEmpty);
    const meta=node('div');meta.className='training-source-meta';const title=node('span',s.name);title.className='training-source-name';const summaryCount=node('span');summaryCount.className='training-source-count';const summaryContext=node('span');summaryContext.className='training-source-context';const summaryStatus=node('span');summaryStatus.className='training-source-status';meta.append(title,summaryCount,summaryContext,summaryStatus);
    const arrow=node('span',expanded?'▾':'▸');arrow.className='training-source-arrow';summary.append(icon,meta,arrow);
    const editor=node('div');editor.className='training-source-editor';editor.hidden=!expanded;
    const state=node('p'),contextLabel=node('label',s.kind==='photos'?'Photo set context (optional)':'Video context (optional)'),context=node('textarea'),contextState=node('span'),saveContextButton=node('button',s.kind==='photos'?'Save photo set context':'Save video context'),describe=node('button','Start captions for selected blanks'),pause=node('button','Pause after current caption'),priority=node('button','Prioritize captions'),progress=node('p'),actionState=node('p'),retry=node('button',s.kind==='photos'?'Retry failed photos (keep existing captions)':'Replace sampled frames (re-extract video)'),grid=node('div');
    describe.type=retry.type=pause.type=priority.type=saveContextButton.type='button';grid.className='training-grid';actionState.className='training-action-state';actionState.setAttribute('role','status');progress.className='training-progress';progress.setAttribute('aria-live','polite');
    context.rows=3;context.className='training-context';context.placeholder='Optional facts about the scene; captions describe only visible details';context.setAttribute('aria-label','Optional context for '+s.name);context.value=s.captionContext||'';contextLabel.append(context);contextState.className='training-save-state';contextState.setAttribute('role','status');contextState.textContent=context.value?'Saved on Mac ('+context.value.length+' characters)':'No source context saved';
    const v={section,summary,editor,expanded,thumb,thumbEmpty,thumbWanted:undefined,thumbUrl:null,summaryCount,summaryContext,summaryStatus,arrow,title,state,context,contextState,saveContextButton,contextEpoch:0,contextSaved:context.value,contextPending:null,contextDirty:false,describe,pause,priority,progress,actionState,retry,grid,frames:new Map(),describing:false,jobPaused:false,jobPriority:false,jobStatus:null,jobEpoch:0,source:s};
    const contextKind=s.kind==='photos'?'photo set context':'video context';
    const feedback=(text,error=false)=>{actionState.textContent=text;actionState.classList.toggle('training-error',error)};
    const applyJob=(job,source=v.source)=>{v.jobEpoch=++epoch;syncSource(v,{...source,captionJob:job},epoch)};
    function saveContext(){
      if(v.contextPending)return v.contextPending;
      const task=(async()=>{
        while(v.contextDirty||context.value!==v.contextSaved){
          const value=context.value;v.contextDirty=false;v.contextEpoch=++epoch;contextState.textContent='Saving '+contextKind+'…';
          try{const saved=await post('/api/training/context/'+s.id,{context:value});v.contextSaved=saved.context;v.contextEpoch=++epoch;errors.delete(v);updateOverview(v);contextState.textContent=saved.context?'Saved on Mac ('+saved.context.length+' characters)':'Empty '+contextKind+' saved'}
          catch(e){v.contextDirty=true;errors.set(v,e);contextState.textContent='Not saved — '+e.message;feedback('Context not saved. Try Save '+contextKind+' again.',true);break}
        }
        if(!v.contextDirty)feedback('Context saved. New captions will use it; existing captions remain unchanged.');
      })();
      v.contextPending=task;edits.add(task);task.finally(()=>{edits.delete(task);v.contextPending=null;v.contextEpoch=++epoch});return task;
    }
    context.oninput=()=>{v.contextDirty=true;v.contextEpoch=++epoch;contextState.textContent='Unsaved changes — press Save '+contextKind};
    // Keep the explicit button distinct from starting or changing the queue.
    context.onchange=()=>{};
    saveContextButton.onclick=saveContext;
    v.saveContext=saveContext;
    describe.onclick=async()=>{
      if(v.describing)return;v.describing=true;describe.disabled=true;feedback('Saving edits and updating caption queue…');
      try{
        if(v.contextDirty||context.value!==v.contextSaved)await saveContext();await flush();
        const job=await post('/api/training/describe/'+s.id,{});
        feedback('Caption queue saved: '+job.pending.length+' selected blanks remaining (including current). Existing captions are kept. '+(job.status==='complete'?'Nothing else to describe.':'The current inference is not restarted.'));
        applyJob(job,v.source);refresh().catch(()=>{});
      }catch(e){feedback('Caption queue receipt not confirmed: '+e.message+'. Retry safely; the existing batch and captions are kept.',true)}
      finally{v.describing=false;describe.disabled=false}
    };
    pause.onclick=async()=>{feedback('Requesting pause after the current inference…');try{await flush();pause.disabled=true;const job=await post('/api/training/caption-control/'+s.id,{paused:true});feedback(job.current!==undefined?'Pause requested. Current frame '+(job.current+1)+' will finish; no next frame will start.':'Paused. No new captions will start until you resume.');applyJob(job);await refresh()}catch(e){feedback('Pause not saved: '+e.message,true)}finally{pause.disabled=false}};
    priority.onclick=async()=>{feedback('Saving inference priority…');try{priority.disabled=true;const job=await post('/api/training/caption-priority/'+s.id,{enabled:!v.jobPriority});v.jobPriority=!!job.priority;feedback(job.priority?'Caption priority enabled. Existing resident inferences can finish; new resident inferences wait.':'Caption priority disabled. Resident and captions share the model normally.');applyJob(job);await refresh()}catch(e){feedback('Priority not saved: '+e.message,true)}finally{priority.disabled=false}};
    retry.onclick=async()=>{if(s.kind==='photos'){feedback('Retrying failed photos…');try{await flush();await post('/api/training/retry/'+s.id,{});await refresh()}catch(e){feedback('Photo retry not saved: '+e.message,true)}return}if(!globalThis.confirm('Replace this video’s sampled frames? This discards its existing frame selections, rotations and captions. To regenerate text only, use the caption queue button instead.')){feedback('Frame extraction cancelled. Existing frames kept.');return}feedback('Re-extracting video frames…');try{await flush();await post('/api/training/retry/'+s.id,{samples:Number(count.value)});feedback('Frame extraction requested; new sample previews will appear as it completes.');await refresh()}catch(e){feedback('Frame extraction not started: '+e.message,true)}};
    const guidance=node('p',s.kind==='photos'?'Each original photo is one selectable image. Retrying failed photos keeps existing selections, rotations and captions.':'Caption controls do not change the sampled images. Replace sampled frames is a separate operation and discards this video’s captions and selections.');guidance.className='training-help';
    if(groups.enabled){
      const actions=node('div');actions.className='training-group-actions';v.groupActions=actions;v.groupButtons=[];
      const associate=node('button');associate.type='button';associate.onclick=()=>groups.edit({source:s.id,associate:!groups.associated(s.id)});v.associateButton=associate;actions.append(associate);
      for(const [mode,text] of [['selected','Add source-selected frames to group'],['all','Add all frames to group'],['clear','Clear group frame selection (keep source)']]){
        const b=node('button',text);b.type='button';b.onclick=()=>groups.edit({source:s.id,mode});actions.append(b);v.groupButtons.push(b);
      }
      editor.append(actions);syncGroupSource(v);
    }
    editor.append(state,contextLabel,saveContextButton,contextState,describe,pause,priority,progress,actionState,guidance,retry,grid);section.append(summary,editor);summary.onclick=()=>setExpanded(v,!v.expanded);list.append(section);return v;
  }
  function removeFrame(v){
    v.card.remove();if(v.url)URL.revokeObjectURL(v.url);errors.delete(v);
  }
  function syncSource(v,s,requestEpoch){
    if(v.jobEpoch>requestEpoch)s={...s,captionJob:v.source.captionJob};
    if(v.frames.size)s={...s,frames:(s.frames||[]).map(f=>{const card=v.frames.get(f.index);return card&&(card.drain||card.failed||card.localEpoch>requestEpoch)&&card.server?.seconds===f.seconds&&card.server?.sharpness===f.sharpness?card.server:f})};
    v.source=s;syncGroupSource(v);v.title.textContent=s.name;v.state.textContent=(s.kind==='photos'?'Photo processing: ':'Frame extraction: ')+uploadProgress(s);
    if(!v.contextPending&&!v.contextDirty&&v.contextEpoch<=requestEpoch&&document.activeElement!==v.context){v.contextSaved=s.captionContext||'';v.context.value=v.contextSaved;v.contextState.textContent=v.contextSaved?'Saved on Mac ('+v.contextSaved.length+' characters)':'No source context saved'}
    const job=s.captionJob,describing=job&&['queued','running'].includes(job.status),paused=job&&job.status==='paused';
    v.jobStatus=job?.status;v.jobPriority=!!job?.priority&&!!(describing||paused);
    const selected=(s.frames||[]).filter(f=>f.selected),filled=selected.filter(f=>f.caption.trim()).length,blank=selected.length-filled;
    const replacement=!!job?.recaption;const pending=new Set((job?.pending||[]).map(f=>f.index)),eligible=f=>replacement||!f.caption.trim(),processing=selected.filter(f=>eligible(f)&&pending.has(f.index)&&f.index===job?.current).length,queued=selected.filter(f=>eligible(f)&&pending.has(f.index)&&f.index!==job?.current).length,unqueued=selected.filter(f=>!f.caption.trim()&&!pending.has(f.index)).length;
    const errors=(job?.errors||[]).filter(x=>selected.some(f=>f.index===x.index&&!f.caption.trim())&&!pending.has(x.index));
    v.describe.hidden=s.status!=='ready';v.describe.disabled=v.describing||(!blank&&!describing&&!paused);
    v.describe.textContent=replacement&&(paused||describing)?(paused?'Resume recaptioning '+pending.size+' selected frames':'Update recaption queue'):paused?'Resume captioning '+blank+' selected blanks':describing?'Update caption queue from '+blank+' selected blanks':'Start captioning '+blank+' selected blanks';
    v.jobPaused=!!paused;v.pause.hidden=!describing;v.pause.disabled=false;
    v.priority.hidden=!(describing||paused);v.priority.textContent=v.jobPriority?'Restore normal resident inference':'Prioritize caption inference';
    v.retry.hidden=s.kind==='photos'?!(s.status==='error'||(s.status==='ready'&&s.photoErrors?.length)):!['error','ready'].includes(s.status);v.retry.disabled=!!describing||(paused&&job.current!==undefined);
    const budget=resourceBudget()||{},active=budget.active||{},waiting=budget.waiting||{};
    const captionActive=!!active['training-caption'],residentActive=Object.keys(active).filter(k=>k!=='training-caption').length;
    const draining=v.jobPriority&&residentActive>0&&!captionActive;
    const frame=job?.current!==undefined?'frame '+(job.current+1):'next frame';
    let run='No caption batch running';
    if(paused)run=job.current!==undefined?'Pause requested; finishing '+frame:'Paused — no new captions will start';
    else if(describing)run=draining?'Priority on: finishing '+residentActive+' resident inference'+(residentActive===1?'':'s')+' before captioning':captionActive?'Caption inference active for '+frame:waiting['training-caption']?'Waiting for available model capacity for '+frame:'Preparing '+frame+' for model admission';
    v.progress.hidden=s.status!=='ready';
    v.progress.textContent=(replacement?'Recaption: '+job.completed+' of '+job.total+' replacements saved · '+processing+' current · '+queued+' queued · '+job.errors.length+' errors · '+job.skipped+' skipped. Existing captions remain until replaced. ':filled+' of '+selected.length+' selected captions saved · '+processing+' current · '+queued+' queued · '+unqueued+' blank, not queued. ')+run+'. '+(v.jobPriority?(paused&&job.current===undefined?'Caption priority selected; inactive while paused. ':'Caption priority ON. '):'Normal inference sharing. ')+(errors.length?errors.length+' missing caption(s) need retry.':'');
    updateOverview(v);
    if(!v.expanded)return;
    const present=new Set();
    for(const f of s.frames||[]){
      present.add(f.index);
      if(v.frames.has(f.index))syncFrame(v.frames.get(f.index),f,requestEpoch);
      else v.frames.set(f.index,makeFrame(s.id,f,v.grid));
      const card=v.frames.get(f.index);const isCurrent=job?.current===f.index,queuedFrame=pending.has(f.index);
      card.frameStatus.textContent=!f.selected?'Excluded — no caption job':f.caption.trim()&&!queuedFrame?'Caption saved — review/edit':isCurrent?(captionActive?'Caption inference active':draining?'Waiting for resident inference to finish':'Waiting for model admission'):queuedFrame?'Queued for captioning':'Blank — not queued';
    }
    for(const [index,f] of v.frames)if(!present.has(index)&&!f.drain){removeFrame(f);v.frames.delete(index)}
  }
  const empty=node('p','Upload a video or photo set to begin.');list.append(empty);
  function reconcileSources(data,requestEpoch){
    const present=new Set();let visible=0;
    for(const s of data.sources){
      present.add(s.id);
      if(!groups.showsSource(s.id)){
        if(sources.has(s.id))sources.get(s.id).section.hidden=true;
        continue;
      }
      visible++;
      if(!sources.has(s.id)){sources.set(s.id,makeSource(s,openOnArrival.has(s.id)||(inventoryLoaded&&!knownSources.has(s.id))));openOnArrival.delete(s.id)}
      const v=sources.get(s.id);v.section.hidden=false;syncSource(v,s,requestEpoch);
    }
    for(const id of present)knownSources.add(id);
    inventoryLoaded=true;
    for(const [key,s] of sources)if(!present.has(key)){for(const f of s.frames.values())removeFrame(f);s.thumbWanted=null;if(s.thumbUrl)URL.revokeObjectURL(s.thumbUrl);s.section.remove();sources.delete(key);knownSources.delete(key)}
    empty.hidden=visible>0;
    empty.textContent=groups.current()&&!groups.library()?groups.current().name+' has no assigned sources. Upload into this group or tap Add from source library.':'Upload a video or photo set to begin.';
  }
  function refresh(){
    if(refreshing)return refreshing;
    const requestEpoch=epoch,groupEpoch=groups.version();
    const task=(async()=>{
      const data=await get('/api/training');latestInventory=data;latestInventoryEpoch=requestEpoch;groups.render(data,groupEpoch);chunkBytes=data.chunkBytes;reconcileSources(data,requestEpoch);
      const destination=$('#training-upload-destination');if(destination)destination.textContent=groups.current()?'Upload into '+groups.current().name+'. New sampled frames join this group; other groups are unchanged.':'Upload to the source library (no active group).';
      const groupData=groups.filterDatasets(data.datasets||[]),latest=groupData[groupData.length-1];if(latest)$('#training-dataset').textContent=latest.count+' images and captions ready at '+latest.path;else if(groups.enabled)$('#training-dataset').textContent='No prepared dataset for the active group.';
      compute.render(data.compute||{});renderCaptionSettings(data);if(datasetSelect)renderRuns(data);if(groups.enabled)$('#training-prepare').disabled=!groups.current()||groups.busy();
      return data;
    })();
    refreshing=task;task.finally(()=>{if(refreshing===task)refreshing=null}).catch(()=>{});return task;
  }
  function trainingEstimate(){
    if(!datasetSelect)return;
    const selected=datasets.find(d=>d.id===datasetSelect.value),epochs=Number($('#training-epochs').value),batch=Math.max(1,Number($('#training-batch-size')?.value||1)),mode=modeSelect?.value||'new';
    const parent=parents.find(x=>x.value===parentSelect?.value),fromParent=mode!=='new';
    if(modeSelect){
      $('#training-parent-row').hidden=!fromParent;
      $('#training-history-row').hidden=!fromParent;
      $('#training-model-name-row').hidden=mode==='continue';
      const rank=$('#training-rank');rank.disabled=fromParent;
      if(fromParent&&parent)rank.value=parent.rank;
      const replay=fromParent&&historySelect.checked;
      const help=fromParent?(parent?'Saved weights initialize a new run with a fresh optimizer. Original version is preserved.'+(replay?' Earlier samples are included; duplicate frame IDs are counted once.':' New samples only may shift earlier learned features.')+(selected&&selected.trigger!==parent.trigger?' The selected dataset has a different trigger word than the parent.':''):'Choose a completed adapter or saved checkpoint.'):'Starts a separate model from the base weights.';
      $('#training-lineage-help').textContent=help;
      runStart.textContent=mode==='continue'?'Continue selected model':mode==='fork'?'Train a model fork':'Start new model training';
      $('#training-estimate').textContent=selected?(replay&&parent?'Up to '+(selected.count+parent.historyImageCount)+' unique images × '+epochs+' epochs (actual count on receipt).':selected.count+' images × '+epochs+' epochs, batch '+batch+' = '+(Math.ceil(selected.count/batch)*epochs)+' training updates.')+' Saves a checkpoint each epoch.':'Prepare a dataset before training.';
    }else $('#training-estimate').textContent=selected?selected.count+' images × '+epochs+' epochs, batch '+batch+' = '+(Math.ceil(selected.count/batch)*epochs)+' training updates. Saves a checkpoint each epoch.':'Prepare a dataset before training.';
    runStart.disabled=!selected||startingRun||groups.busy()||(fromParent&&!parent);
  }
  function renderRuns(data){
    datasets=groups.filterDatasets(data.datasets||[]);
    const sig=JSON.stringify([groups.current()?.name||'',datasets.map(d=>[d.id,d.count,d.trigger,d.preparedAt])]);
    if(sig!==datasetSignature){const previous=datasetSelect.value;datasetSignature=sig;datasetSelect.replaceChildren();for(const d of datasets){const opt=node('option',(groups.current()?groups.current().name+' · ':'')+d.count+' images · '+(d.trigger||'no trigger')+' · '+new Date((d.preparedAt||0)*1000).toLocaleString());opt.value=d.id;datasetSelect.append(opt)}datasetSelect.value=datasets.some(d=>d.id===previous)?previous:(datasets.at(-1)?.id||'')}
    const runs=data.runs||[];
    if(parentSelect){
      parents=runs.flatMap(j=>{
        const name=j.modelName||('Model '+j.id.slice(0,8)),version=j.modelVersion||1,
          base={id:j.id,rank:j.settings.rank,trigger:j.trigger||'',historyImageCount:j.historyImageCount||j.images||0};
        const checkpoints=(j.savedCheckpoints||[]).map(step=>({...base,value:j.id+':'+step,step,label:name+' · v'+version+' · checkpoint '+step}));
        return j.adapterReady?[{...base,value:j.id+':final',step:null,label:name+' · v'+version+' · final adapter'},...checkpoints]:checkpoints;
      });
      const signature=JSON.stringify(parents);
      if(signature!==parentSignature){const previous=parentSelect.value;parentSignature=signature;parentSelect.replaceChildren();
        for(const entry of parents){const opt=node('option',entry.label);opt.value=entry.value;parentSelect.append(opt)}
        parentSelect.value=parents.some(x=>x.value===previous)?previous:(parents[0]?.value||'');
      }
    }
    trainingEstimate();
    const next=JSON.stringify(runs);
    if(next===runSignature)return;runSignature=next;runsNode.replaceChildren();
    for(const job of runs){
      const box=node('article');box.className='training-source';const phase=job.checkpointTest?'Checkpoint test (training will resume)':{queued:'Queued',waiting:'Waiting for exclusive model memory',running:'Training',complete:'Adapter saved',failed:'Failed',stopped:'Stopped'}[job.status]||job.status;
      box.append(node('h4',(job.modelName||('Model '+job.id.slice(0,8)))+' · v'+(job.modelVersion||1)+' · '+phase),node('p',job.images+' images · '+job.settings.epochs+' epochs'+' · batch '+(job.settings.batchSize||1)+(job.parentRun?' · '+(job.trainingMode==='fork'?'Fork':'Continuation')+' from '+job.parentRun.slice(0,8)+(job.parentCheckpoint?' checkpoint '+job.parentCheckpoint:' final adapter'):'')),node('p',(job.executionBackend==='rented'?'Rented GPU':job.executionBackend==='local'?'Mac GPU':'')+(job.executionBackend?' · ':'')+job.stage),node('p',(job.stepsCompleted||0)+' / '+job.totalSteps+' updates'+(job.checkpointSteps?' · checkpoint '+job.checkpointSteps:'')+(job.error?' · '+job.error:'')));
      if(job.checkpointTest||['queued','waiting','running'].includes(job.status)){const stop=node('button','Stop this training run');stop.type='button';stop.onclick=async()=>{try{await post('/api/training/run/'+job.id+'/stop',{});runFeedback.textContent='Stop requested. Existing checkpoints retained.';await refresh()}catch(e){runFeedback.textContent='Stop not confirmed: '+e.message}};box.append(stop)}
      if(['stopped','failed'].includes(job.status)&&!job.checkpointTest&&!job.mediaHandoff&&!job.computeHandoff){const editable=!job.checkpointSteps&&!job.stepsCompleted&&!job.remoteStepsCompleted;const batchInput=editable?node('input'):null;if(batchInput){batchInput.type='number';batchInput.min='1';batchInput.value=String(job.settings.batchSize||$('#training-batch-size')?.value||1);const l=node('label','Batch size for retry before training starts');l.append(batchInput);box.append(l)}const resume=node('button',job.checkpointSteps?'Resume training from checkpoint '+job.checkpointSteps:'Retry this training run');resume.type='button';resume.onclick=async()=>{resume.disabled=true;runFeedback.textContent='Requesting same-run resume…';try{const result=await post('/api/training/run/'+job.id+'/resume',batchInput?{batchSize:Number(batchInput.value)}:{});runFeedback.textContent='Resume saved: '+result.stepsCompleted+' / '+result.totalSteps+' updates. '+result.stage+'.';await refresh()}catch(e){try{const data=await refresh(),actual=(data.runs||[]).find(x=>x.id===job.id);if(actual&&['queued','waiting','running','complete'].includes(actual.status)&&!actual.stopRequested){runFeedback.textContent='Resume accepted: '+actual.stepsCompleted+' / '+actual.totalSteps+' updates. '+actual.stage+'.'}else if(actual?.status==='failed'&&actual.error){runFeedback.textContent='Resume failed: '+actual.error}else runFeedback.textContent='Resume not confirmed: '+e.message}catch(check){runFeedback.textContent='Resume receipt uncertain; refresh to see the current run.'}}finally{resume.disabled=false}};box.append(resume)}
       if(job.adapterReady){const save=node('button','Download trained LoRA adapter');save.type='button';save.onclick=async()=>{try{save.disabled=true;const resp=await api('/api/training/run/'+job.id+'/adapter'),blob=await resp.blob(),url=URL.createObjectURL(blob),a=node('a');a.href=url;a.download='Room-LoRA-'+job.id+'.safetensors';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}catch(e){runFeedback.textContent='Download failed: '+e.message}finally{save.disabled=false}};box.append(save)}
      runsNode.append(box)
    }
  }
  let trainingDefaultsInitialized=false;
  function restoreTrainingDefaults(){
    const epochs=$('#training-epochs'),resolution=$('#training-resolution');
    if(epochs)epochs.value='10';if(resolution)resolution.value='768';trainingEstimate();
  }
  const restoreDefaults=$('#training-defaults-reset');if(restoreDefaults)restoreDefaults.onclick=restoreTrainingDefaults;
  if(datasetSelect){
    datasetSelect.onchange=trainingEstimate;$('#training-epochs').oninput=trainingEstimate;if($('#training-batch-size'))$('#training-batch-size').oninput=trainingEstimate;if(modeSelect){modeSelect.onchange=trainingEstimate;parentSelect.onchange=trainingEstimate;historySelect.onchange=trainingEstimate;}
    runStart.onclick=async()=>{if(startingRun)return;startingRun=true;trainingEstimate();
      try{
        await flush();await groups.wait();const mode=modeSelect?.value||'new',parent=parents.find(x=>x.value===parentSelect?.value);const params={trainingMode:mode,modelName:mode==='continue'?'':(modelName?.value||''),parentRun:mode==='new'?null:parent?.id,parentCheckpoint:mode==='new'?null:parent?.step,includeHistory:mode!=='new'&&!!historySelect?.checked,dataset:datasetSelect.value,...(groups.current()?{group:groups.current().id}:{}),epochs:Number($('#training-epochs').value),...($('#training-batch-size')?{batchSize:Number($('#training-batch-size').value)}:{}),rank:Number($('#training-rank').value),resolution:Number($('#training-resolution').value),learningRate:Number($('#training-learning-rate').value)};
        const signature=JSON.stringify(params);if(trainRequest?.signature!==signature)trainRequest={signature,id:crypto.randomUUID().replaceAll('-','')};
        runFeedback.textContent='Requesting training; waiting for the Mac receipt…';
        const job=await post('/api/training/train',{...params,requestId:trainRequest.id});trainRequest=null;
        runFeedback.textContent='Training request saved: '+job.images+' images, '+job.totalSteps+' updates. '+job.stage+'.';
        await refresh()
      }catch(e){runFeedback.textContent='Training start not confirmed: '+e.message+'. Retrying the same settings reuses its receipt.'}
      finally{startingRun=false;trainingEstimate()}
    };
  }
  const uploadQueue=$('#training-video-queue'),uploadQueueStatus=$('#training-video-queue-status'),uploadSubmit=$('#training-upload-submit')||form.querySelector('button');
  let pendingUploads=[],uploadedCount=0;
  const transfers=new Map();
  function updateUploadRow(v){
    if(!uploadQueue)return;
    if(!v.row){
      v.row=node('div');v.row.className='training-video-upload-row';v.label=node('p');v.remove=node('button','Remove');v.remove.type='button';
      v.remove.onclick=()=>{if(v.active)return;pendingUploads=pendingUploads.filter(x=>x!==v);v.row.remove();updateUploadQueue()};v.row.append(v.label,v.remove);uploadQueue.append(v.row);
    }
    const mb=(v.file.size/1e6).toFixed(1)+' MB';
    v.label.textContent=(v.name||v.file.name)+' · '+mb+' · '+(v.destination?' '+v.destination.name+' · ':'')+v.status+(v.received?' · '+Math.round(v.received/v.file.size*100)+'%':'')+(v.error?' · '+v.error:'');
    v.remove.disabled=!!v.active;
  }
  function updateUploadQueue(){
    const videos=pendingUploads.filter(v=>v.kind==='video').length,photos=pendingUploads.filter(v=>v.kind==='photos').length,activeUploads=pendingUploads.filter(v=>v.active).length,ready=pendingUploads.length-activeUploads;
    if(uploadQueueStatus)uploadQueueStatus.textContent=(!pendingUploads.length?'No files selected.':[videos?videos+' video'+(videos===1?'':'s'):null,photos?photos+' photo set'+(photos===1?'':'s'):null].filter(Boolean).join(' · ')+' — '+activeUploads+' uploading, '+ready+' ready or paused.')+(uploadedCount?' '+uploadedCount+' uploaded.':'');
    uploadSubmit.disabled=!ready;
    uploadSubmit.textContent=activeUploads?'Upload additional selected files in parallel':'Upload selected files in parallel';
    for(const v of pendingUploads)updateUploadRow(v)
  }
  function collectVideos(){
    for(const file of Array.from(files.files||[]))if(!pendingUploads.some(v=>v.kind==='video'&&v.file===file))pendingUploads.push({kind:'video',file,status:'Ready',received:0,error:''});
    if(uploadQueue)files.value='';
    updateUploadQueue()
  }
  function collectPhotos(){
    const photos=Array.from(photoFiles?.files||[]);
    if(!photos.length)return;
    // Keep the exact selected File objects in their own resumable set. A later
    // picker selection must never replace a set that was already admitted.
    if(!pendingUploads.some(v=>v.kind==='photos'&&v.photos.length===photos.length&&v.photos.every((f,i)=>f===photos[i]))){
      const defaultName='Photos: '+photos[0].name+(photos.length>1?' + '+(photos.length-1)+' more':'');
      pendingUploads.push({kind:'photos',photos,file:new Blob(photos),name:photoName?.value.trim()||defaultName,defaultName,status:'Ready',received:0,error:''});
    }
    if(uploadQueue)photoFiles.value='';
    updateUploadQueue()
  }
  if(uploadQueue){files.onchange=collectVideos;if(photoFiles)photoFiles.onchange=collectPhotos}
  function send(file,spec,destination,report){
    // Share an identical active transfer across submissions without racing the
    // existing server fingerprint/offset receipts. Different files never wait.
    const key=JSON.stringify([spec.kind,spec.name,spec.size,spec.fingerprint,spec.samples,destination?.id]);
    let entry=transfers.get(key);
    if(entry){entry.reports.add(report);report(entry.received);return entry.promise}
    entry={reports:new Set([report]),received:0};
    const progress=n=>{entry.received=n;for(const notify of entry.reports)notify(n)};
    const transfer=(async()=>{
      let source=await post('/api/training/start',{...spec,...(destination?{group:destination.id}:{})});
      openOnArrival.add(source.id);if(sources.has(source.id))setExpanded(sources.get(source.id),true);
      progress(source.received);
      while(source.received<file.size){
        const start=source.received,end=Math.min(file.size,start+chunkBytes),bytes=encode(await file.slice(start,end).arrayBuffer());
        let failures=0;
        for(;;){
          try{source=await post('/api/training/chunk/'+source.id+'/'+start,{bytes});break}
          catch(err){if(++failures>=3)throw err;await sleep(failures*750)}
        }
        progress(source.received);
      }
      return source;
    })();
    entry.promise=transfer.finally(()=>{if(transfers.get(key)===entry)transfers.delete(key)});
    transfers.set(key,entry);return entry.promise;
  }
  async function upload(v){
    try{
      if(!v.spec){
        if(v.kind==='video')v.spec={name:v.file.name,size:v.file.size,fingerprint:await fingerprint(v.file),samples:v.samples,kind:'video'};
        else{
          const parts=await Promise.all(v.photos.map(async photo=>({name:photo.name,size:photo.size,fingerprint:await fingerprint(photo)})));
          const hash=[...new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify(parts))))].map(n=>n.toString(16).padStart(2,'0')).join('');
          v.spec={name:v.name,size:v.file.size,fingerprint:hash,kind:'photos',files:parts.map(({name,size})=>({name,size}))};
        }
      }
      v.status='Uploading';updateUploadRow(v);
      await send(v.file,v.spec,v.destination,n=>{v.received=n;updateUploadRow(v)});
      v.received=v.file.size;v.status='Uploaded; sampling on Mac';updateUploadRow(v);
      v.row?.remove();pendingUploads=pendingUploads.filter(x=>x!==v);uploadedCount++;
      note(v.spec.name+' uploaded; processing on Mac.');
    }catch(err){v.status='Paused; retry to resume';v.error=err.message;note((v.spec?.name||v.name||v.file.name)+' paused: '+err.message+'. Select Upload to resume.')}
    finally{v.active=false;updateUploadQueue();await refresh().catch(()=>{})}
  }
  form.onsubmit=async e=>{
    e.preventDefault();collectVideos();collectPhotos();
    const destination=groups.current(),sampleCount=Number(count.value);
    const ready=pendingUploads.filter(v=>!v.active);
    if(!ready.length){note(pendingUploads.length?'Selected files are already uploading. Add another set or video to upload in parallel.':'Select at least one video or photo');return}
    const unnamed=ready.filter(v=>v.kind==='photos'&&!v.spec&&v.name===v.defaultName);
    if(unnamed.length===1&&photoName?.value.trim())unnamed[0].name=photoName.value.trim();
    for(const v of ready){
      if(v.destination===undefined){v.destination=destination;v.samples=sampleCount}
      v.active=true;v.status='Preparing';v.error='';
    }
    if(photoName&&ready.some(v=>v.kind==='photos'))photoName.value='';
    updateUploadQueue();
    note('Started '+ready.length+' source'+(ready.length===1?'':'s')+' in parallel. Other transfers continue.');
    await Promise.allSettled(ready.map(upload));
  };
  updateUploadQueue();
  $('#training-refresh').onclick=()=>{imagePrompt.refresh();scenePrompt.refresh();refresh().catch(e=>note(e.message))};
  $('#training-prepare').onclick=async()=>{try{
    // Save visible edits before creating a stable selected dataset.
    await flush();
    await groups.wait();const group=groups.current();if(groups.enabled&&!group)throw new Error('Choose a training group first');
    const result=await post('/api/training/prepare',{trigger:trigger.value,...(group?{group:group.id}:{})});
    if(group){if(latestInventory&&!latestInventory.datasets.some(d=>d.id===result.id))latestInventory.datasets=[...latestInventory.datasets,{...result,preparedAt:Date.now()/1000}];groups.linkPrepared(result,group.id)}
    $('#training-dataset').textContent=result.count+' images and matching captions saved locally: '+result.path;
    note('Dataset ready. No training has been started.');await refresh();if(datasetSelect){datasetSelect.value=result.id;trainingEstimate()}
  }catch(e){note(e.message)}};
  return {setActive(value){quinnModel.setActive(value);imported.setActive(value);imagePrompt.setActive(value);scenePrompt.setActive(value);active=value;clearInterval(poll);if(active){if(!trainingDefaultsInitialized){trainingDefaultsInitialized=true;restoreTrainingDefaults()}refresh().catch(e=>note(e.message));poll=setInterval(()=>refresh().catch(()=>{}),4000)}}}
}

// Independent frame groups. The source's selected flag is still used for
// captioning; group membership and immutable prepared datasets stay separate.
export function mountTrainingGroups(api,onChange=()=>{}){
  const $=id=>document.getElementById(id);
  if(!$('training-groups'))return {enabled:false,current:()=>null,includes:()=>false,associated:()=>false,showsSource:()=>true,library:()=>true,busy:()=>false,version:()=>0,render(){},filterDatasets:d=>d,wait:()=>Promise.resolve(),edit(){},linkPrepared(){}};
  const overview=$('training-group-overview'),libraryButton=$('training-group-library'),select=$('training-group-select'),summary=$('training-group-summary'),rename=$('training-group-rename-name'),renameButton=$('training-group-rename'),removeMissing=$('training-group-remove-missing'),newName=$('training-group-new-name'),seed=$('training-group-seed'),create=$('training-group-create'),status=$('training-group-status');
  let catalog=[],allDatasets=[],active='',initialized=false,pending=null,revision=0,signature='',seedSignature='',renameDirty=false,createRequest=null,lastError=null,members=new Set(),overviewSignature='',showLibrary=false,sourceIds=new Set();
  const current=()=>catalog.find(g=>g.id===active)||null;
  const key=(source,f)=>JSON.stringify([source,f.index,f.seconds]);
  const includes=(source,f)=>members.has(key(source,f));
  const groupSources=g=>g.sources||[...new Set((g.members||[]).map(f=>f.source))];
  const associated=source=>sourceIds.has(source);
  const library=()=>!current()||showLibrary;
  const showsSource=source=>library()||associated(source);
  const opt=(label,value)=>{const o=document.createElement('option');o.value=value;o.textContent=label;return o};
  function draw(){
    const g=current();members=new Set((g?.members||[]).map(f=>key(f.source,f)));sourceIds=new Set(g?groupSources(g):[]);
    const next=JSON.stringify(catalog.map(x=>[x.id,x.name,groupSources(x).length,x.availableCount,x.missingCount]));
    if(next!==signature){signature=next;select.replaceChildren(opt('Source library / earlier ungrouped datasets',''),...catalog.map(x=>opt(x.name+' · '+groupSources(x).length+' sources · '+x.availableCount+' selected frames'+(x.missingCount?' · '+x.missingCount+' unavailable':''),x.id)))}
    select.value=active;
    if(overview){
      const sig=JSON.stringify([next,active,!!pending]);
      if(sig!==overviewSignature){overviewSignature=sig;overview.replaceChildren(...catalog.map(x=>{const button=document.createElement('button');button.type='button';button.textContent=x.name+' · '+groupSources(x).length+' sources · '+x.availableCount+' selected frames';button.setAttribute('aria-pressed',String(x.id===active));button.disabled=!!pending;button.onclick=()=>choose(x.id);return button}))}
    }
    const seeds=JSON.stringify(allDatasets.map(d=>[d.id,d.count,d.trigger,d.preparedAt]));
    if(seeds!==seedSignature){const previous=seed.value;seedSignature=seeds;seed.replaceChildren(opt('Empty group',''),...allDatasets.map(d=>opt(d.count+' images · '+(d.trigger||'no trigger')+' · '+new Date((d.preparedAt||0)*1000).toLocaleString(),d.id)));seed.value=allDatasets.some(d=>d.id===previous)?previous:''}
    if(!renameDirty)rename.value=g?.name||'';
    summary.textContent=g?g.name+': '+sourceIds.size+' assigned sources · '+g.availableCount+' selected frames · '+g.datasets.length+' prepared snapshots'+(g.missingCount?' · '+g.missingCount+' unavailable memberships (must be resolved before preparing)':''):'Choose or create a group to prepare a new dataset. Earlier ungrouped snapshots remain available for explicit training.';
    if(libraryButton){libraryButton.hidden=!g;libraryButton.disabled=!!pending;libraryButton.setAttribute('aria-pressed',String(showLibrary));libraryButton.textContent=showLibrary?'Back to '+(g?.name||'group'):'Add from source library'}
    select.disabled=!!pending;rename.disabled=renameButton.disabled=!g||!!pending;newName.disabled=seed.disabled=create.disabled=!!pending;
    removeMissing.hidden=!g?.missingCount;removeMissing.disabled=!!pending;
  }
  function adopt(g){
    const i=catalog.findIndex(x=>x.id===g.id);if(i<0)catalog.push(g);else catalog[i]=g;
  }
  async function mutate(path,body,success){
    if(pending)return pending;
    revision++;status.textContent='Saving group change…';
    pending=(async()=>{try{
      const result=await(await api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:undefined})).json();
      adopt(result);success?.(result);lastError=null;status.textContent='Saved '+result.name+' on Mac.';
    }catch(e){lastError=e;status.textContent='Group change not confirmed: '+e.message}
    finally{pending=null;revision++;draw();onChange()}})();
    draw();onChange();return pending;
  }
  function choose(id){active=id;showLibrary=false;renameDirty=false;lastError=null;revision++;draw();onChange()}
  select.onchange=()=>choose(select.value);
  if(libraryButton)libraryButton.onclick=()=>{showLibrary=!showLibrary;draw();onChange()};
  rename.oninput=()=>{renameDirty=true};
  renameButton.onclick=()=>{const g=current();if(g)mutate('/api/training/groups/'+g.id,{name:rename.value},()=>{renameDirty=false})};
  create.onclick=()=>{
    const name=newName.value.trim(),dataset=seed.value||null;if(!name){status.textContent='Enter a group name.';return}
    const sig=JSON.stringify([name,dataset]);if(createRequest?.signature!==sig)createRequest={signature:sig,id:crypto.randomUUID().replaceAll('-','')};
    mutate('/api/training/groups',{requestId:createRequest.id,name,dataset},g=>{active=g.id;showLibrary=false;renameDirty=false;newName.value='';seed.value='';createRequest=null});
  };
  removeMissing.onclick=()=>{const g=current();if(g)mutate('/api/training/groups/'+g.id+'/members',{removeUnavailable:true})};
  function render(data,version){
    allDatasets=data.datasets||[];
    if(!pending&&version===revision){
      catalog=data.groups||[];
      if(!initialized){initialized=true;active=catalog[0]?.id||''}
      else if(active&&!current())active='';
    }
    draw();
  }
  function edit(spec){const g=current();if(g)return mutate('/api/training/groups/'+g.id+'/members',spec)}
  function filterDatasets(data){
    const g=current();if(g)return data.filter(d=>g.datasets.includes(d.id));
    const linked=new Set(catalog.flatMap(x=>x.datasets));return data.filter(d=>!linked.has(d.id));
  }
  function linkPrepared(dataset,groupId){
    const g=catalog.find(x=>x.id===groupId);
    if(g&&!g.datasets.includes(dataset.id)){g.datasets=[...g.datasets,dataset.id];revision++}
    if(!allDatasets.some(x=>x.id===dataset.id))allDatasets=[...allDatasets,{...dataset,preparedAt:Date.now()/1000}];
    draw();onChange();
  }
  draw();
  return {enabled:true,current,includes,associated,library,showsSource,busy:()=>!!pending,version:()=>revision,render,filterDatasets,edit,linkPrepared,wait:async()=>{if(pending)await pending;if(lastError)throw lastError}};

}

// The editors stay expanded. Jump buttons scroll directly to the existing
// fields without creating duplicate settings or modifying the saved values.
export function mountPromptNavigation(root=document){
  const panel=root.getElementById('training-prompts');if(!panel)return;
  for(const button of panel.querySelectorAll('[data-training-prompt]')){
    button.onclick=()=>root.getElementById(button.dataset.trainingPrompt)?.scrollIntoView({block:'start'});
  }
}

// One owner-controlled training backend preference; actual run status is separate.
export function mountTrainingCompute(api){
  const toggle=document.getElementById('training-rented-gpu'),status=document.getElementById('training-compute-status');
  if(!toggle||!status)return {render(){}};
  let saving=false,current=null;
  function render(data){
    if(saving)return;current=data;toggle.checked=data.target==='rented';toggle.disabled=!data.configured;
    const money=data.credit==null?'':' · Vast credit '+(data.billingDelayed?'(last verified) ':'')+'$'+Number(data.credit).toFixed(2)+(data.billingDelayed&&data.estimatedCredit!=null?' · estimated $'+Number(data.estimatedCredit).toFixed(2):'');
    status.textContent=(data.target==='rented'?'Rented GPU selected':'Mac selected')+money+(data.reason?' · '+data.reason:'');
  }
  toggle.onchange=async()=>{
    if(saving)return;saving=true;toggle.disabled=true;status.textContent='Saving compute preference…';
    try{const result=await(await api('/api/training/compute',{method:'POST',signal:undefined,headers:{'Content-Type':'application/json'},body:JSON.stringify({target:toggle.checked?'rented':'local'})})).json();saving=false;render(result)}
    catch(e){saving=false;if(current)render(current);status.textContent='Selection not saved: '+e.message}
  };
  return {render};
}

// One owner setting shared by every newly admitted image/video transform.
export function mountGlobalImagePrompt(api){
  const $=id=>document.getElementById(id);
  const panel=$('training-image-prompt-panel');if(!panel)return {setActive(){},refresh(){}};
  const field=$('training-image-prompt'),trigger=$('training-image-trigger'),save=$('training-image-prompt-save'),status=$('training-image-prompt-status');
  let baseline=null,saving=false,loading=null,revision=0;
  const value=()=>({text:field.value,includeTrigger:trigger.checked});
  const equal=(a,b)=>!!a&&!!b&&a.text===b.text&&a.includeTrigger===b.includeTrigger;
  const dirty=()=>!!baseline&&!equal(value(),baseline);
  function feedback(message){
    field.disabled=trigger.disabled=!baseline&&!saving;
    save.disabled=!baseline||!dirty()||saving;
    status.textContent=message||(saving?'Saving global prompt…':dirty()?'Unsaved changes — tap Save global image prompt.':baseline?'Saved for future photo and video transformations.':'Loading saved prompt…');
  }
  function apply(item){field.value=item.text;trigger.checked=item.includeTrigger}
  async function refresh(){
    if(loading)return loading;
    const start=revision;
    loading=(async()=>{try{
      const r=await (await api('/api/image-prompt')).json();
      if(typeof r.text!=='string'||typeof r.includeTrigger!=='boolean')throw Error('Invalid prompt receipt');
      if(!saving&&revision===start&&!dirty()){baseline=r;apply(r);feedback()}
    }catch(e){feedback('Could not load global prompt: '+e.message)}})();
    try{await loading}finally{loading=null}
  }
  function changed(){revision++;feedback()}
  field.oninput=changed;trigger.onchange=changed;
  save.onclick=async()=>{
    if(!baseline||saving||!dirty())return;
    const sent=value();saving=true;revision++;feedback();
    try{
      const r=await (await api('/api/image-prompt',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(sent)})).json();
      if(!equal(r,sent))throw Error('Saved prompt differs from submitted text');
      const unchanged=equal(value(),sent);baseline=r;
      if(unchanged)apply(r);
      saving=false;feedback();
    }catch(e){saving=false;feedback('Save not confirmed: '+e.message)}
  };
  feedback();
  return {setActive(active){if(active)refresh()},refresh};
}

// Separate owner-controlled instruction for the vision description, not
// the image generator or training caption model.
export function mountSceneDescriptionPrompt(api){
  const $=id=>document.getElementById(id);
  if(!$('training-scene-prompt-panel'))return {setActive(){},refresh(){}};
  const field=$('training-scene-prompt'),save=$('training-scene-prompt-save'),status=$('training-scene-prompt-status');
  let baseline=null,saving=false,loading=null,revision=0;
  const dirty=()=>baseline!==null&&field.value!==baseline;
  function feedback(message){
    field.disabled=baseline===null;
    save.disabled=baseline===null||!dirty()||saving;
    status.textContent=message||(saving?'Saving scene-description prompt…':dirty()?'Unsaved changes — tap Save scene-description prompt.':baseline!==null?'Saved for newly queued scene descriptions.':'Loading saved prompt…');
  }
  async function refresh(){
    if(loading)return loading;
    const start=revision;
    loading=(async()=>{try{
      const r=await(await api('/api/scene-description-prompt')).json();
      if(typeof r.prompt!=='string')throw Error('Invalid prompt receipt');
      if(!saving&&revision===start&&!dirty()){baseline=r.prompt;field.value=baseline;feedback()}
    }catch(e){feedback('Could not load scene-description prompt: '+e.message)}})();
    try{await loading}finally{loading=null}
  }
  field.oninput=()=>{revision++;feedback()};
  save.onclick=async()=>{
    if(baseline===null||saving||!dirty())return;
    const sent=field.value;saving=true;revision++;feedback();
    try{
      const r=await(await api('/api/scene-description-prompt',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({prompt:sent})})).json();
      if(r.prompt!==sent)throw Error('Saved prompt differs from submitted text');
      baseline=r.prompt;saving=false;feedback();
    }catch(e){saving=false;feedback('Save not confirmed: '+e.message)}
  };
  feedback();return {setActive(active){if(active)refresh()},refresh};
}

// Shared imported LoRA selection, persisted by the owner on the Mac.
// Shared ordered stack editor used by saved production defaults and a single manual transform.
export function drawAdapterRows(node,stack,{catalog,modelOptions,model,disabled=false,change,redraw}){
  node.replaceChildren();
  const labelFor=value=>modelOptions.find(v=>v.value===value)?.label||value;
  stack.forEach((layer,index)=>{
    const row=document.createElement('div');row.className='media-hf-row';
    const title=document.createElement('strong');title.textContent=(index+1)+'. '+(layer.kind==='primary'?'Default model — '+labelFor(model):layer.kind==='trained'?labelFor(layer.model):catalog.find(v=>v.id===layer.id)?.filename||layer.id);row.append(title);
    const label=document.createElement('label'),enabled=document.createElement('input');enabled.type='checkbox';enabled.checked=layer.enabled!==false;enabled.disabled=disabled;label.append(enabled,document.createTextNode(' Enabled'));row.append(label);
    enabled.onchange=()=>{layer.enabled=enabled.checked;change(layer);redraw()};
    const sl=document.createElement('label');sl.textContent='Strength ';const scale=document.createElement('input');scale.type='number';scale.step='any';scale.value=String(layer.scale);scale.disabled=disabled;sl.append(scale);row.append(sl);
    scale.oninput=()=>{layer.scale=scale.valueAsNumber;change(layer)};
    if(layer.kind==='imported'){
      const tokenLabel=document.createElement('label'),token=document.createElement('input');tokenLabel.textContent='Trigger word(s), optional ';token.type='text';token.value=layer.trigger||'';token.placeholder='Only if known';token.disabled=disabled;tokenLabel.append(token);row.append(tokenLabel);token.oninput=()=>{layer.trigger=token.value;change(layer)};
    }else{
      const exact=modelOptions.find(v=>v.value===(layer.kind==='primary'?model:layer.model))?.trigger;
      if(exact){const token=document.createElement('p');token.textContent='Trained trigger: '+exact;row.append(token)}
    }
    for(const [text,delta] of [['Move up',-1],['Move down',1]]){const b=document.createElement('button');b.type='button';b.textContent=text;b.disabled=disabled||index+delta<0||index+delta>=stack.length;b.onclick=()=>{[stack[index],stack[index+delta]]=[stack[index+delta],stack[index]];change();redraw()};row.append(b)}
    if(layer.kind!=='primary'){const remove=document.createElement('button');remove.type='button';remove.textContent='Remove layer';remove.disabled=disabled;remove.onclick=()=>{stack.splice(index,1);change();redraw()};row.append(remove)}
    node.append(row);
  });
}

export function mountImportedLoras(api){
  const $=id=>document.getElementById(id);
  const panel=$('training-hf-panel');if(!panel)return {setActive(){},refresh(){}};
  const url=$('training-hf-url'),browse=$('training-hf-browse'),filter=$('training-hf-filter'),files=$('training-hf-files'),download=$('training-hf-import'),status=$('training-hf-status'),rows=$('training-hf-rows'),save=$('training-hf-save'),receipt=$('training-hf-receipt'),trainedWeight=$('training-hf-trained-weight'),defaultModel=$('training-hf-default-model');
  const stackRows=$('training-hf-stack-rows'),stackModel=$('training-hf-stack-model'),stackAdd=$('training-hf-stack-add'),unified=!!$('training-hf-unified');
  let choices=[],catalog=[],selection=new Map(),weight=1,model='auto',modelOptions=[],modelSignature='',loaded=false,dirty=false,saving=false,active=false,poll,loading=null,signature='',stack=[],stackSignature='',importedInputs=new Map();
  function legacyStack(){return [{kind:'primary',scale:weight,enabled:true},...[...selection].filter(([,v])=>v.enabled).map(([id,v])=>({kind:'imported',id,scale:v.scale,enabled:true}))]}
  function syncStack(){
    if(!stackRows)return;
    if(unified){for(const v of stack)if(v.kind==='primary')v.scale=weight;return}
    const known=new Set();
    for(const v of stack){
      if(v.kind==='primary')v.scale=weight;
      if(v.kind==='imported'){const selected=selection.get(v.id);v.enabled=!!selected?.enabled;if(selected)v.scale=selected.scale;known.add(v.id)}
    }
    for(const [id,v] of selection)if(v.enabled&&!known.has(id))stack.push({kind:'imported',id,scale:v.scale,enabled:true});
  }
  function drawStack(){
    if(!stackRows)return;
    if(unified){drawAdapterRows(stackRows,stack,{catalog,modelOptions,model,disabled:!loaded||saving,change(layer){if(layer?.kind==='primary'){weight=layer.scale;trainedWeight.value=String(weight)}dirty=true;updateSave()},redraw:drawStack});if(stackAdd)stackAdd.disabled=!loaded||saving||!stackModel?.value;return}
    stackRows.replaceChildren();
    const labelFor=model=>modelOptions.find(v=>v.value===model)?.label||model;
    stack.forEach((layer,index)=>{
      const row=document.createElement('div');row.className='media-hf-row';
      const title=document.createElement('strong');title.textContent=(index+1)+'. '+(layer.kind==='primary'?'Default model — '+labelFor(model):layer.kind==='trained'?labelFor(layer.model):catalog.find(v=>v.id===layer.id)?.filename||layer.id);row.append(title);
      if(layer.kind!=='primary'||unified){
        const label=document.createElement('label'),enabled=document.createElement('input');enabled.type='checkbox';enabled.checked=layer.enabled!==false;enabled.disabled=!loaded||saving;label.append(enabled,document.createTextNode(' Enabled'));row.append(label);
        enabled.onchange=()=>{layer.enabled=enabled.checked;if(layer.kind==='imported'&&!unified){const v=selection.get(layer.id)||{scale:layer.scale};v.enabled=enabled.checked;selection.set(layer.id,v)}dirty=true;draw(true)};
      }
      const sl=document.createElement('label');sl.textContent='Strength ';const scale=document.createElement('input');scale.type='number';scale.step='any';scale.value=String(layer.scale);scale.disabled=!loaded||saving;sl.append(scale);row.append(sl);
      scale.oninput=()=>{layer.scale=scale.valueAsNumber;if(layer.kind==='primary'){weight=layer.scale;trainedWeight.value=String(weight)}if(layer.kind==='imported'&&!unified){const val=selection.get(layer.id);if(val)val.scale=layer.scale;const input=importedInputs.get(layer.id);if(input)input.value=String(layer.scale)}dirty=true;updateSave()};
      if(unified&&layer.kind==='imported'){
        const promptLabel=document.createElement('label');promptLabel.textContent='Trigger word(s), optional ';
        const token=document.createElement('input');token.type='text';token.value=layer.trigger||'';token.placeholder='Only if known';token.disabled=!loaded||saving;
        promptLabel.append(token);row.append(promptLabel);
        token.oninput=()=>{layer.trigger=token.value;dirty=true;updateSave()};
      }
      for(const [text,delta] of [['Move up',-1],['Move down',1]]){
        const b=document.createElement('button');b.type='button';b.textContent=text;b.disabled=saving||index+delta<0||index+delta>=stack.length;b.onclick=()=>{[stack[index],stack[index+delta]]=[stack[index+delta],stack[index]];dirty=true;drawStack();updateSave()};row.append(b)
      }
      if(layer.kind!=='primary'){const remove=document.createElement('button');remove.type='button';remove.textContent='Remove layer';remove.disabled=saving;remove.onclick=()=>{if(layer.kind==='imported'&&!unified){const v=selection.get(layer.id);if(v)v.enabled=false}stack.splice(index,1);dirty=true;draw(true)};row.append(remove)}
      if(unified&&layer.kind!=='imported'){
        const exact=modelOptions.find(v=>v.value===(layer.kind==='primary'?model:layer.model))?.trigger;
        if(exact){const token=document.createElement('p');token.textContent='Trained trigger: '+exact;row.append(token)}
      }
      stackRows.append(row);
    });
    if(stackAdd)stackAdd.disabled=!loaded||saving||!stackModel?.value;
  }
  const get=async(path)=>(await api(path)).json();
  const post=async(path,body)=>(await api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})).json();
  function listFiles(){
    const previous=files.value,term=filter.value.toLowerCase();files.replaceChildren();
    const found=choices.filter(x=>x.filename.toLowerCase().includes(term));
    for(const f of found){const opt=document.createElement('option');opt.value=f.url;opt.textContent=f.filename+(f.bytes!=null?' · '+(f.bytes/1e6).toFixed(1)+' MB':'');files.append(opt)}
    if(found.some(f=>f.url===previous))files.value=previous;
    files.disabled=download.disabled=!found.length;filter.disabled=!choices.length;
  }
  function drawModels(){
    if(!defaultModel)return;
    const options=modelOptions.length?modelOptions:[{value:'auto',label:'Automatic — newest usable model'},{value:'base',label:'Base model (no trained adapter)'}];
    const visible=options.some(x=>x.value===model)?options:[...options,{value:model,label:'Unavailable saved selection — '+model}];
    const sig=JSON.stringify(visible);
    if(sig!==modelSignature){modelSignature=sig;defaultModel.replaceChildren(...visible.map(x=>{const o=document.createElement('option');o.value=x.value;o.textContent=x.label;return o}))}
    defaultModel.value=model;
    if(stackModel){
      const layers=options.filter(x=>x.value!=='auto'&&x.value!=='base');
      if(unified)layers.push(...catalog.filter(x=>x.status==='ready').map(x=>({value:'imported:'+x.id,label:'Imported — '+x.filename})));
      const next=JSON.stringify(layers);
      if(next!==stackSignature){stackSignature=next;const old=stackModel.value;stackModel.replaceChildren(...JSON.parse(next).map(x=>{const o=document.createElement('option');o.value=x.value;o.textContent=x.label;return o}));if(JSON.parse(next).some(x=>x.value===old))stackModel.value=old;else if(JSON.parse(next).length)stackModel.value=JSON.parse(next)[0].value}
    }
  }
  function updateSave(){if(defaultModel)defaultModel.disabled=!loaded||saving;trainedWeight.disabled=!loaded||saving;save.disabled=!loaded||!dirty||saving;receipt.textContent=saving?'Saving shared settings…':dirty?'Unsaved changes — tap Save shared LoRA settings.':loaded?(unified?'Saved · '+stack.filter(v=>v.enabled!==false&&(v.kind!=='primary'||model!=='base')).length+' active layers.':'Saved · trained weight '+weight+' · '+[...selection.values()].filter(v=>v.enabled).length+' active imported LoRAs.'):'Loading shared settings…'}
  function draw(force=false){
    const next=JSON.stringify(catalog);if(!force&&next===signature)return;signature=next;rows.replaceChildren();importedInputs.clear();
    if(!catalog.length){const p=document.createElement('p');p.textContent='No downloaded adapters yet.';rows.append(p)}
    for(const item of catalog){
      const row=document.createElement('div');row.className='media-hf-row';
      if(unified){
        const title=document.createElement('strong');title.textContent=item.filename;row.append(title);
        const progress=document.createElement('p');progress.textContent=item.status==='ready'?'Downloaded · '+item.repo:item.stage+(item.error?' · '+item.error:'');row.append(progress);rows.append(row);continue;
      }
      const selected=selection.get(item.id)||{enabled:false,scale:stack.find(v=>v.kind==='imported'&&v.id===item.id)?.scale??1};selection.set(item.id,selected);
      const label=document.createElement('label'),checked=document.createElement('input');checked.type='checkbox';checked.checked=selected.enabled;checked.disabled=!loaded||item.status!=='ready'||saving;label.append(checked,document.createTextNode(' '+item.filename));row.append(label);
      const progress=document.createElement('p');progress.textContent=item.status==='ready'?'Downloaded · '+item.repo+(item.bytes!=null?' · '+(item.bytes/1e6).toFixed(1)+' MB':''):item.stage+(item.error?' · '+item.error:'');row.append(progress);
      const sl=document.createElement('label');sl.textContent='Strength ';const scale=document.createElement('input');scale.type='number';scale.step='any';scale.value=String(selected.scale);scale.disabled=checked.disabled;importedInputs.set(item.id,scale);
      checked.onchange=()=>{selected.enabled=checked.checked;syncStack();dirty=true;drawStack();updateSave()};
      scale.oninput=()=>{selected.scale=scale.valueAsNumber;syncStack();dirty=true;drawStack();updateSave()};sl.append(scale);row.append(sl);rows.append(row);
    }
    syncStack();drawStack();updateSave();
  }
  async function refresh(){
    if(loading)return loading;
    loading=(async()=>{try{
      const [items,settings]=await Promise.all([get('/api/lora'),get('/api/lora/settings')]);
      catalog=items;modelOptions=settings.defaultModelOptions||modelOptions;if(!dirty&&!saving){model=settings.defaultModel??"auto";drawModels();const old=JSON.stringify([...selection].filter(([,v])=>v.enabled));const chosen=(settings.importedLoras||[]).map(v=>[v.id,{enabled:true,scale:v.scale}]);const savedWeight=settings.trainedAdapterWeight??1;const changed=old!==JSON.stringify(chosen)||!loaded;if(changed)selection=new Map(chosen);if(savedWeight!==weight||!loaded){weight=savedWeight;trainedWeight.value=String(weight)}if(stackRows){const fresh=settings.adapterStack||legacyStack();if(JSON.stringify(stack)!==JSON.stringify(fresh)||!loaded){stack=structuredClone(fresh);loaded=true;draw(true)}else{loaded=true;draw(changed)}}else{loaded=true;draw(changed)}updateSave()}else{drawModels();draw();}
    }catch(e){status.textContent='Could not load LoRA library: '+e.message}})();
    try{await loading}finally{loading=null}
  }
  trainedWeight.oninput=()=>{weight=trainedWeight.valueAsNumber;syncStack();dirty=true;drawStack();updateSave()};
  if(stackModel)stackModel.onchange=()=>{if(stackAdd)stackAdd.disabled=!loaded||saving||!stackModel.value};
  if(stackAdd)stackAdd.onclick=()=>{if(!stackModel.value)return;const value=stackModel.value;stack.push(value.startsWith('imported:')?{kind:'imported',id:value.slice(9),scale:1,enabled:true}:{kind:'trained',model:value,scale:1,enabled:true});dirty=true;drawStack();updateSave()};
  if(defaultModel)defaultModel.onchange=()=>{model=defaultModel.value;dirty=true;drawStack();updateSave()};
  filter.oninput=listFiles;
  browse.onclick=async()=>{browse.disabled=true;status.textContent='Finding available adapters…';try{const r=await post('/api/lora/browse',{url:url.value});choices=r.files||[];filter.value='';listFiles();status.textContent='Found '+choices.length+' files in '+r.repo+'. Select one to download.'}catch(e){status.textContent='Lookup failed: '+e.message}finally{browse.disabled=false}};
  download.onclick=async()=>{if(!files.value)return;download.disabled=true;status.textContent='Queueing selected adapter…';try{const r=await post('/api/lora/import',{url:files.value});status.textContent=r.stage+': '+r.filename;await refresh()}catch(e){status.textContent='Download not confirmed: '+e.message}finally{download.disabled=!files.value}};
  save.onclick=async()=>{if(!loaded||!dirty||saving)return;const importedLoras=unified?stack.filter(v=>v.kind==='imported'&&v.enabled!==false).map(v=>({id:v.id,scale:v.scale})):[...selection].filter(([,v])=>v.enabled).map(([id,v])=>({id,scale:v.scale}));
    if(!Number.isFinite(weight)){receipt.textContent='Enter a numeric trained adapter weight.';return}
    if((stackRows&&stack.some(x=>!Number.isFinite(x.scale)))||importedLoras.some(x=>!Number.isFinite(x.scale))){receipt.textContent='Enter a numeric strength for each selected adapter.';return}
    saving=true;draw(true);
    try{const r=await post('/api/lora/settings',{importedLoras,trainedAdapterWeight:weight,defaultModel:model,...(stackRows?{adapterStack:stack}:{})});if(stackRows)stack=r.adapterStack||stack;selection=new Map((r.importedLoras||[]).map(v=>[v.id,{enabled:true,scale:v.scale}]));weight=r.trainedAdapterWeight??1;trainedWeight.value=String(weight);model=r.defaultModel??model;drawModels();dirty=false}
    catch(e){saving=false;draw(true);receipt.textContent='Settings not saved: '+e.message;return}
    saving=false;draw(true);receipt.textContent=stackRows?'Saved ordered adapter stack for new photo and video jobs.':'Saved default photo/video model, trained weight '+weight+' and imported LoRAs.'};
  return {refresh,setActive(value){active=value;clearInterval(poll);if(active){refresh();poll=setInterval(refresh,4000)}}};
}

// The two controls share one server-owned resource priority, not the pause switch.
export function mountModelPriority(api,getState,applyState){
  const buttons=[...document.querySelectorAll('[data-model-priority]')],labels=[...document.querySelectorAll('[data-model-priority-status]')];
  let sending=false,error='';
  function render(priority={}){
    for(const b of buttons){b.disabled=sending;b.setAttribute('aria-pressed',String(!!priority.enabled));b.textContent=priority.enabled?'Restore normal inference priority':'Prioritize queued model work'}
    for(const el of labels)el.textContent=error||(priority.active?'Owner-priority model work · '+priority.yielded+' resident thoughts yielded. Normal inference resumes when queued work finishes.':priority.enabled?'Armed for the next queued model workload. Resident continues until work is queued.':'Give queued image, caption or training work the model now instead of waiting for resident thoughts.');
  }
  for(const button of buttons)button.onclick=async()=>{
    if(sending)return;sending=true;error='';const current=getState()||{};render(current);
    try{const result=await(await api('/api/model-work-priority',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:!current.enabled})})).json();applyState(result);sending=false;render(result)}
    catch(e){sending=false;error='Priority not confirmed: '+e.message;render(current)}
  };
  render(getState());return {render};
}

// This owner-only operation uses the existing versioned Quinn configuration.
export function mountQuinnModel(api){
  const select=document.querySelector('#training-quinn-model'),apply=document.querySelector('#training-quinn-model-apply'),status=document.querySelector('#training-quinn-model-status');
  if(!select||!apply||!status)return {setActive(){}};
  let active=false,poll,generation=null,current=null,dirty=false,busy=false,inflight=null,available=false;
  const call=async data=>(await api('/api/personality-instructions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),signal:undefined})).json();
  function buttons(){select.disabled=busy||generation===null;apply.disabled=busy||!available||!dirty||select.value===current;}
  function render(r){
    if(!r||!Array.isArray(r.options))throw Error('Model status unavailable');
    generation=r.generation;current=r.selected;available=r.inventoryAvailable;
    const previous=select.value;
    select.replaceChildren(...r.options.map(m=>{const o=document.createElement('option');o.value=m.model;o.textContent=m.label+(m.available?'':' (not currently available)');o.disabled=!m.available&&m.model!==current;return o}));
    select.value=dirty&&r.options.some(m=>m.model===previous&&m.available)?previous:current;
    dirty=select.value!==current;
    const name=key=>r.options.find(m=>m.model===key)?.label||key||'None';
    const loaded=(r.loaded||[]).map(m=>name(m.model)+(m.context?' · '+m.context.toLocaleString()+' tokens':'' )).join(', ');
    status.textContent='Selected: '+name(current)+' · '+r.phase+(r.inventoryAvailable?' · Loaded: '+(loaded||'none'):' · Native inventory unavailable');
    buttons();
  }
  async function refresh(){
    if(inflight||busy)return;
    inflight=call({operation:'read-quinn-model'});
    try{render(await inflight)}catch(e){status.textContent='Model status not confirmed: '+e.message;available=false;buttons()}finally{inflight=null}
  }
  select.onchange=()=>{dirty=select.value!==current;buttons()};
  apply.onclick=async()=>{
    if(busy||!dirty||!available||select.value===current)return;
    const model=select.value;
    busy=true;buttons();status.textContent='Saving model selection…';
    try{const r=await call({operation:'select-quinn-model',generation,model});dirty=false;render(r)}
    catch(e){status.textContent='Model selection not confirmed: '+e.message}
    finally{busy=false;buttons()}
  };
  return {setActive(value){active=value;clearInterval(poll);if(active){refresh();poll=setInterval(refresh,4000)}}};
}
