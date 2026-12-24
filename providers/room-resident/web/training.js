// Owner-only local MFLUX dataset workflow. No training is launched here.
export function mountTraining(api){
  const $=s=>document.querySelector(s), list=$('#training-sources'), status=$('#training-status');
  const form=$('#training-upload'), files=$('#training-files'), count=$('#training-count'), trigger=$('#training-trigger');
  let active=false,busy=false,poll,chunkBytes=32768,epoch=0,refreshing=null;
  const sources=new Map(),edits=new Set(),errors=new Map();
  const post=async(path,obj)=>(await api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(obj)})).json();
  const get=async path=>(await api(path)).json();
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
  const uploadProgress=s=>s.status==='uploading'?'Uploaded '+Math.round(s.received/s.size*100)+'% — reselect the same file to resume':s.status==='sampling'?'Sampling '+s.progress+'/'+(s.total||s.samples):s.status==='error'?'Sampling failed: '+s.error:s.status==='ready'?s.frames.length+' sampled frames':s.status;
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
    v.saved.textContent=v.failed?'Not saved — tap to retry':v.drain?'Saving…':'';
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
          v.server=saved;v.localEpoch=++epoch;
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
    const img=node('img');img.alt='Frame at '+f.seconds+' seconds';img.loading='lazy';picture.append(img);card.append(picture);
    const label=node('label'),box=node('input');box.type='checkbox';box.checked=f.selected;
    const time=node('span',' '+f.seconds+'s');label.append(box,time);card.append(label);
    const caption=node('textarea');caption.rows=2;caption.value=f.caption||'';caption.placeholder='Describe the image';caption.setAttribute('aria-label','Caption for frame '+f.seconds+' seconds');card.append(caption);
    const controls=node('div');controls.className='training-rotation';
    const saved=node('span');saved.className='training-save-state';
    const v={source,index:f.index,card,img,box,time,caption,saved,rotation:normalize(f.rotation||0),previewRotation:normalize(f.rotation||0),server:f,unsent:{},localEpoch:0,stamp:f.seconds+':'+f.sharpness};
    box.onchange=()=>queueEdit(v,{selected:box.checked});
    caption.onchange=()=>queueEdit(v,{caption:caption.value});
    for(const [delta,text] of [[-90,'↶ Rotate left'],[90,'↷ Rotate right']]){
      const button=node('button',text);button.type='button';
      button.onclick=()=>{v.rotation=normalize(v.rotation+delta);draw(v);queueEdit(v,{rotation:v.rotation})};
      controls.append(button);
    }
    const clear=node('button','Clear caption');clear.type='button';clear.onclick=()=>{caption.value='';queueEdit(v,{caption:''})};
    card.append(controls,clear,saved);grid.append(card);draw(v);preview(v,v.rotation,v.stamp);return v;
  }
  function syncFrame(v,f,requestEpoch){
    if(v.drain||v.failed||v.localEpoch>requestEpoch)return;
    v.server=f;v.box.checked=f.selected;
    if(document.activeElement!==v.caption)v.caption.value=f.caption||'';
    v.rotation=normalize(f.rotation||0);v.stamp=f.seconds+':'+f.sharpness;v.time.textContent=' '+f.seconds+'s';draw(v);
    if(v.previewRotation!==v.rotation||v.previewStamp!==v.stamp)preview(v,v.rotation,v.stamp);
  }
  function makeSource(s){
    const section=node('article');section.className='training-source';
    const title=node('h3',s.name),state=node('p'),contextLabel=node('label','Optional video context'),context=node('textarea'),contextState=node('span'),describe=node('button','Describe selected frames'),pause=node('button','Pause descriptions'),priority=node('button','Prioritize descriptions'),progress=node('p'),retry=node('button','Resample'),grid=node('div');
    describe.type=retry.type=pause.type=priority.type='button';grid.className='training-grid';
    context.rows=3;context.className='training-context';context.placeholder='Briefly describe the scene or clarify ambiguous visible details';context.setAttribute('aria-label','Optional context for '+s.name);context.value=s.captionContext||'';contextLabel.append(context);contextState.className='training-save-state';
    const v={section,title,state,context,contextState,contextEpoch:0,contextSaved:context.value,contextPending:null,contextDirty:false,describe,pause,priority,progress,retry,grid,frames:new Map(),describing:false,jobPaused:false,jobPriority:false};
    function saveContext(){
      if(v.contextPending)return v.contextPending;
      const task=(async()=>{
        while(v.contextDirty||context.value!==v.contextSaved){
          const value=context.value;v.contextDirty=false;v.contextEpoch=++epoch;contextState.textContent='Saving context…';
          try{const saved=await post('/api/training/context/'+s.id,{context:value});v.contextSaved=saved.context;v.contextEpoch=++epoch;errors.delete(v);contextState.textContent='Saved'}
          catch(e){v.contextDirty=true;errors.set(v,e);contextState.textContent='Context not saved';note(e.message);break}
        }
      })();
      v.contextPending=task;edits.add(task);task.finally(()=>{edits.delete(task);v.contextPending=null;v.contextEpoch=++epoch});return task;
    }
    context.oninput=()=>{v.contextDirty=true;v.contextEpoch=++epoch;contextState.textContent='Unsaved context'};
    context.onchange=saveContext;
    v.saveContext=saveContext;
    describe.onclick=async()=>{try{if(v.contextDirty||context.value!==v.contextSaved)await saveContext();await flush();v.describing=true;describe.disabled=true;await post('/api/training/describe/'+s.id,{});await refresh()}catch(e){note(e.message)}finally{v.describing=false}};
    pause.onclick=async()=>{try{if(v.contextDirty||context.value!==v.contextSaved)await saveContext();await flush();pause.disabled=true;await post('/api/training/caption-control/'+s.id,{paused:!v.jobPaused});await refresh()}catch(e){note(e.message)}finally{pause.disabled=false}};
    priority.onclick=async()=>{try{priority.disabled=true;await post('/api/training/caption-priority/'+s.id,{enabled:!v.jobPriority});await refresh()}catch(e){note(e.message)}finally{priority.disabled=false}};
    retry.onclick=async()=>{try{await flush();await post('/api/training/retry/'+s.id,{samples:Number(count.value)});await refresh()}catch(e){note(e.message)}};
    section.append(title,state,contextLabel,contextState,describe,pause,priority,progress,retry,grid);list.append(section);return v;
  }
  function removeFrame(v){
    v.card.remove();if(v.url)URL.revokeObjectURL(v.url);errors.delete(v);
  }
  function syncSource(v,s,requestEpoch){
    v.title.textContent=s.name;v.state.textContent=uploadProgress(s);
    if(!v.contextPending&&!v.contextDirty&&v.contextEpoch<=requestEpoch&&document.activeElement!==v.context){v.contextSaved=s.captionContext||'';v.context.value=v.contextSaved}
    const job=s.captionJob,describing=job&&['queued','running'].includes(job.status),paused=job&&job.status==='paused';
    v.describe.hidden=s.status!=='ready';v.describe.disabled=!!describing||!!paused||v.describing;
    v.jobPaused=!!paused;v.pause.hidden=!(describing||paused);v.pause.disabled=false;v.pause.textContent=paused?'Resume selected descriptions':'Pause descriptions';
    v.jobPriority=!!(job&&job.priority);v.priority.hidden=!(describing||paused);v.priority.textContent=v.jobPriority?'Restore resident inference':'Prioritize descriptions';
    v.retry.hidden=!['error','ready'].includes(s.status);v.retry.disabled=!!describing||(paused&&job.current!==undefined);
    v.progress.hidden=!job;
    if(job){const done=job.completed+job.skipped+job.errors.length;v.progress.textContent=(paused?(job.current!==undefined?'Pausing after current frame: ':'Paused: '):describing?'Describing ':'Descriptions: ')+done+'/'+job.total+' ('+job.completed+' saved, '+job.skipped+' skipped, '+job.errors.length+' errors). Existing captions are kept.'+(job.priority?' Caption priority enabled.':'')+(job.errors.length?' '+job.errors.map(x=>'Frame '+x.index+': '+x.error).join('; '):'')}
    const present=new Set();
    for(const f of s.frames||[]){
      present.add(f.index);
      if(v.frames.has(f.index))syncFrame(v.frames.get(f.index),f,requestEpoch);
      else v.frames.set(f.index,makeFrame(s.id,f,v.grid));
    }
    for(const [index,f] of v.frames)if(!present.has(index)&&!f.drain){removeFrame(f);v.frames.delete(index)}
  }
  const empty=node('p','Upload a video to begin.');list.append(empty);
  function refresh(){
    if(refreshing)return refreshing;
    const requestEpoch=epoch;
    const task=(async()=>{
      const data=await get('/api/training');chunkBytes=data.chunkBytes;empty.hidden=!!data.sources.length;
      const present=new Set();
      for(const s of data.sources){present.add(s.id);if(!sources.has(s.id))sources.set(s.id,makeSource(s));syncSource(sources.get(s.id),s,requestEpoch)}
      for(const [key,s] of sources)if(!present.has(key)){for(const f of s.frames.values())removeFrame(f);s.section.remove();sources.delete(key)}
      const latest=data.datasets[data.datasets.length-1];if(latest)$('#training-dataset').textContent=latest.count+' selected images and captions ready at '+latest.path;
      return data;
    })();
    refreshing=task;task.finally(()=>{if(refreshing===task)refreshing=null}).catch(()=>{});return task;
  }
  form.onsubmit=async e=>{
    e.preventDefault();if(busy)return;busy=true;form.querySelector('button').disabled=true;
    try{
      for(const file of files.files){
        note('Opening '+file.name+'…');
        const key=await fingerprint(file);
        let source=await post('/api/training/start',{name:file.name,size:file.size,fingerprint:key,samples:Number(count.value)});
        while(source.received<file.size){
          const start=source.received, end=Math.min(file.size,start+chunkBytes), bytes=encode(await file.slice(start,end).arrayBuffer());
          let failures=0;
          for(;;){
            try{source=await post('/api/training/chunk/'+source.id+'/'+start,{bytes});break}
            catch(err){if(++failures>=3)throw err;await sleep(failures*750)}
          }
          note(file.name+' — '+Math.round(source.received/file.size*100)+'% uploaded');
        }
        note(file.name+' uploaded; sampling on the Mac.');
        await refresh();
      }
    }catch(e){note('Upload paused: '+e.message+'. Select the same file to resume.')}
    finally{busy=false;form.querySelector('button').disabled=false;await refresh().catch(()=>{})}
  };
  $('#training-refresh').onclick=()=>{refresh().catch(e=>note(e.message))};
  $('#training-prepare').onclick=async()=>{try{
    // Save visible edits before creating a stable selected dataset.
    await flush();
    const result=await post('/api/training/prepare',{trigger:trigger.value});
    $('#training-dataset').textContent=result.count+' images and matching captions saved locally: '+result.path;
    note('Dataset ready. No training has been started.');
  }catch(e){note(e.message)}};
  return {setActive(value){active=value;clearInterval(poll);if(active){refresh().catch(e=>note(e.message));poll=setInterval(()=>refresh().catch(()=>{}),4000)}}}
}
