// Owner-only local MFLUX dataset workflow. No training is launched here.
export function mountTraining(api){
  const $=s=>document.querySelector(s), list=$('#training-sources'), status=$('#training-status');
  const form=$('#training-upload'), files=$('#training-files'), count=$('#training-count'), trigger=$('#training-trigger');
  let active=false,busy=false,poll,version='',chunkBytes=32768,previews=[],edits=new Set(),saveError=null;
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
  async function refresh(){
    const data=await get('/api/training');chunkBytes=data.chunkBytes;
    const next=JSON.stringify(data);
    if(edits.size||next===version||list.contains(document.activeElement)&&document.activeElement.tagName==='TEXTAREA')return data;
    version=next;
    for(const u of previews)URL.revokeObjectURL(u);previews=[];
    list.replaceChildren();
    if(!data.sources.length)list.append(node('p','Upload a video to begin.'));
    for(const s of data.sources){
      const section=node('article');section.className='training-source';
      section.append(node('h3',s.name),node('p',s.status==='uploading'?'Uploaded '+Math.round(s.received/s.size*100)+'% — reselect the same file to resume':s.status==='sampling'?'Sampling '+s.progress+'/'+(s.total||s.samples):s.status==='error'?'Sampling failed: '+s.error:s.status==='ready'?s.frames.length+' sampled frames':s.status));
      const job=s.captionJob, describing=job&&['queued','running'].includes(job.status);
      if(s.status==='ready'){
        const describe=node('button','Describe selected frames');describe.type='button';describe.disabled=!!describing;
        describe.onclick=async()=>{try{await Promise.all([...edits]);if(saveError)throw saveError;describe.disabled=true;await post('/api/training/describe/'+s.id,{});version='';await refresh()}catch(e){describe.disabled=false;note(e.message)}};
        section.append(describe);
        if(job){const done=job.completed+job.skipped+job.errors.length;section.append(node('p',(describing?'Describing ':'Descriptions: ')+done+'/'+job.total+' ('+job.completed+' saved, '+job.skipped+' skipped, '+job.errors.length+' errors). Existing captions are kept.'));if(job.errors.length)section.append(node('p',job.errors.map(x=>'Frame '+x.index+': '+x.error).join('; ')));}
      }
      if(s.status==='error'||s.status==='ready'){
        const retry=node('button','Resample');retry.type='button';retry.disabled=!!describing;
        retry.onclick=async()=>{try{await post('/api/training/retry/'+s.id,{samples:Number(count.value)});await refresh()}catch(e){note(e.message)}};section.append(retry);
      }
      const grid=node('div');grid.className='training-grid';section.append(grid);
      for(const f of s.frames||[]){
        const card=node('div');card.className='training-frame';
        const img=node('img'); img.alt='Frame at '+f.seconds+' seconds';img.loading='lazy';card.append(img);
        async function preview(){return api('/api/training/preview/'+s.id+'/'+f.index).then(r=>r.blob()).then(b=>{
          if(!img.isConnected)return;
          const u=URL.createObjectURL(b);previews.push(u);img.src=u;
        }).catch(()=>{img.alt='Preview unavailable — refresh'})}
        preview();
        const label=node('label');const box=node('input');box.type='checkbox';box.checked=f.selected;
        label.append(box,document.createTextNode(' '+f.seconds+'s'));card.append(label);
        const caption=node('textarea');caption.rows=2;caption.value=f.caption||'';caption.placeholder='Describe the image';caption.setAttribute('aria-label','Caption for frame '+f.seconds+' seconds');card.append(caption);
        const edit=obj=>{const promise=post('/api/training/frame/'+s.id+'/'+f.index,obj).then(()=>{version='';saveError=null}).catch(e=>{saveError=e;note('Could not save: '+e.message)}).finally(()=>edits.delete(promise));edits.add(promise);return promise};
        box.onchange=()=>edit({selected:box.checked});caption.onchange=()=>edit({caption:caption.value});
        const controls=node('div');controls.className='training-rotation';let rotation=f.rotation||0;
        for(const [delta,label] of [[-90,'↶ Rotate left'],[90,'↷ Rotate right']]){
          const button=node('button',label);button.type='button';button.onclick=async()=>{for(const b of controls.querySelectorAll('button'))b.disabled=true;rotation=(rotation+delta+360)%360;await edit({rotation});version='';await refresh().catch(e=>note(e.message));for(const b of controls.querySelectorAll('button'))b.disabled=false};controls.append(button);
        }
        card.append(controls);grid.append(card);
      }
      list.append(section);
    }
    const latest=data.datasets[data.datasets.length-1];if(latest)$('#training-dataset').textContent=latest.count+' selected images and captions ready at '+latest.path;
    return data;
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
    finally{busy=false;form.querySelector('button').disabled=false;version='';await refresh().catch(()=>{})}
  };
  $('#training-refresh').onclick=()=>{version='';refresh().catch(e=>note(e.message))};
  $('#training-prepare').onclick=async()=>{try{
    // Save visible edits before creating a stable selected dataset.
    await Promise.all([...edits]);if(saveError)throw saveError;
    const result=await post('/api/training/prepare',{trigger:trigger.value});
    $('#training-dataset').textContent=result.count+' images and matching captions saved locally: '+result.path;
    note('Dataset ready. No training has been started.');
  }catch(e){note(e.message)}};
  return {setActive(value){active=value;clearInterval(poll);if(active){refresh().catch(e=>note(e.message));poll=setInterval(()=>refresh().catch(()=>{}),4000)}}}
}
