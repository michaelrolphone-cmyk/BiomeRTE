import {encodePhysicalValue,decodePhysicalValue,mergeInteractivePattern,encodePhysicalBinary,encodePhysicalDelta,physicalDeltaBase,decodePhysicalBinary,restorePhysical,cutOrigin,completedCaptureBoundary} from './host_checkpoint.js';
import {nativeContactSolver} from './native_contact_client.js';
import {RemoteTextileDriver} from './textile_remote_client.js';
import {LocalPhysicalDriver} from './textile_local_trial.js';
import {sceneVersion} from './textile_async.js';
import {PhysicalRecovery,canRestoreWardrobe,retainedIdleMaterialKey,terminalPhysicalRejection,dormantAcceptedKey,dormantBodyKey,passiveBodyProposal,heldSleepingPresentation,pendingPhysicalWork} from './physical_recovery.js';
import {observerSender, observerReceiver, readLive} from './observer_rtc.js';
import {residentEyeExposure,installEyeBasis,observerDimensions, publisher, presentationChannel, posePlayer,prepareObserverMaterials,observerOrbitDrag,retainedPresentationDemand,presentationSchedule,publishAcceptedFrames,captureDemand} from './observer_scene.js';
import {mountSenseNovaRoom} from "./sensenova-ui.js";
import {watchThread} from "./room_thread.js";
import * as T from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { buildBedroom } from './bedroom.js';
import { ownerFabricInput,CATCH_UP } from './room_fabric.js';
import { sweptBounds } from './textile_physics.js';
import { islandBounds } from './physical_sleep.js';
import { buildBody } from './body.js';
import {bindCaptureRig} from './garments.js';
import { setLens } from './optics.js';
import { mountGallery } from './gallery.js';
import { mountTraining,mountModelPriority } from './training.js';
import {freezeScene,storeScene} from './capture_scene.js';
import {projectPose,projectReflections} from './film.js';
import {captureViewBuffers,captureCameraFromSource,observerCutaway} from './view_capture.js';
import { eyeFeedback, mountFit, fabricReplay, renderedOutfit, pinchSteps } from './fit.js';
let gallery,fit,training;

const $=s=>document.querySelector(s);
const hash=new URLSearchParams(location.hash.slice(1)), source=hash.has('render');
const presentation=source&&hash.get('presentation');
const localDisplay=!!(presentation&&hash.get('localPresentationSession'));
const localSession=source&&(hash.get('localPresentationSession')||hash.get('presentationSession')||hash.get('renderSession'));
const metrics=source?(globalThis.__roomPerformance={role:presentation?'observer':'simulation',updates:0,senses:0,draws:0,jpegs:0,phone:0,eyes:0,poses:0}):{};
const role=source?'render':'owner';
let key=hash.get(role)||sessionStorage.getItem(role)||(!source&&localStorage.getItem('paired'))||'';
if(location.hash)history.replaceState(null,'','/');
// Retain the renderer role and its presentation session through a retry.
// The fragment stays local to this tab and is stripped again on startup.
function reloadScene(){
  if(source)history.replaceState(null,'','/#'+hash.toString());
  location.reload();
}
async function api(path,opts={}){
  const signal=path.startsWith('/api/')?AbortSignal.timeout?.(12000):undefined;
  const result=await fetch(path,{signal,...opts,headers:{Authorization:'Bearer '+key,...opts.headers}});
  if(!result.ok){
    const error=new Error('HTTP '+result.status);
    if(path==='/api/screen.png')error.blocked=result.headers.get('X-Android-Blocked');
    if(localDisplay&&['/api/presentation-demand','/api/observer'].includes(path)){
      try{const reason=(await result.json()).error;if(typeof reason==='string')error.presentationReason=reason}catch{}
    }
    throw error;
  }
  return result;
}
// Presentation reports are independent of physical progress and actual pixels.
const presentationReported=new Map();
function presentationError(error){return String(error?.presentationReason||error?.message||error||'unknown error').slice(0,180)}
function presentationReport(stage,detail={}){
  if(!source||!localSession)return;
  const {captureSource:privateSource,...fields}=detail;for(const key of Object.keys(fields))if(fields[key]===undefined||fields[key]===null)delete fields[key];
  if(localDisplay)fields.child=presentation;
  // First/changed semantic outcomes are immediate; steady frames are sampled
  // separately from the actual rendering cadence to avoid diagnostic traffic.
  const {publication,poseAt,bodyClock,frameBytes,...meaning}=fields;
  const identity=JSON.stringify(meaning),now=performance.now(),previous=presentationReported.get(stage);
  if(previous?.identity===identity&&now-previous.at<10000)return;
  presentationReported.set(stage,{identity,at:now});
  void api('/api/presentation-status',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({session:localSession,source:localDisplay?'child':'parent',stage,...fields})}).catch(()=>{});
}
presentationReport('boot');
// Only the managed physical renderer may renew the work journal. A phase
// marker is not a camera frame, tactile receipt, or task completion.
const rendererSession=source&&!presentation&&hash.get('renderSession');
let renderSeq=0,workPosted=0,workPhase='';
let frameTiming=null,lastFrameTiming=null;
async function renderWork(phase,stage,force=false){
  if(!rendererSession)return;
  const now=performance.now();
  if(!force&&now-workPosted<1000)return;
  workPosted=now;workPhase=phase;
  try{await api('/api/renderer-progress',{method:'PUT',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({session:rendererSession,seq:++renderSeq,phase,stage,frameTiming:lastFrameTiming})});}catch{}
}
const nativeContact=source&&!presentation?nativeContactSolver(packet=>fetch('/api/native-contact',{method:'POST',headers:{Authorization:'Bearer '+key,'Content-Type':'application/octet-stream'},body:packet}),receipt=>{metrics.nativeContact=receipt;void renderWork('physical','Native material contact solved')}):null;
if(nativeContact)nativeContact.progress=stage=>renderWork('physical',stage);
const remoteTextiles=source&&!presentation?new RemoteTextileDriver(
  q=>api('/api/textile-session',{method:'POST',signal:undefined,headers:{'Content-Type':'application/json'},body:JSON.stringify(q)}).then(r=>r.json()),
  receipt=>{metrics.textileTransport=receipt;void renderWork('physical','Room textile result received')},{adaptive:true}):null;
const makePhysicalDomain=domain=>source&&!presentation?new LocalPhysicalDriver(
  q=>api('/api/textile-local-physical',{method:'POST',signal:undefined,headers:{'Content-Type':'application/json'},body:JSON.stringify({...q,domain})}).then(r=>r.json()),
  receipt=>{metrics.localPhysical={...receipt,domain};const stage=receipt.mode==='superseded'?'Physical owner changed; stale candidate discarded':receipt.mode==='numerical-rejected'?'Native numerical proposal rejected':receipt.mode==='local'?'Native device unavailable; exact local fallback':receipt.mode==='local-device'||receipt.mode==='local-device-cross-clock'?'Native physical candidate accepted':'Native physical operation';void renderWork('physical',stage)}):null;
const localPhysical=makePhysicalDomain('wardrobe'),localRoomPhysical=makePhysicalDomain('room'),localCrossPhysical=makePhysicalDomain('cross');
function invalidateLocalPhysical(){localPhysical?.invalidate();localRoomPhysical?.invalidate();localCrossPhysical?.invalidate();}
const wait=ms=>new Promise(r=>setTimeout(r,ms));
if(!source){
 const control=$('#physics-device-mode'),notice=$('#physics-device-status');
 if(control)control.addEventListener('change',async()=>{
   control.disabled=true;notice.textContent='Saving physical compute preference…';
   try{const r=await api('/api/physics-device',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:control.value})}).then(r=>r.json());control.value=r.mode;notice.textContent='Saved; applies at the next physical boundary.';}
   catch(error){notice.textContent='Preference not saved: '+error.message;}
   finally{control.disabled=false;}
 });
}

const captureQueue=new Map();
const captureQueueKey='room-owner-capture-requests-v1';
let captureNotice;
function persistCaptureQueue(){
  try{localStorage.setItem(captureQueueKey,JSON.stringify([...captureQueue.values()].map(r=>r.spec)));}catch{}
}
function captureFeedback(message){
  if(message)captureNotice=message;
  const status=$('#view-capture-status'),button=$('#view-capture');
  if(!status||!button)return;
  // A waiting shutter never disables another independent click.
  button.disabled=false;
  const count=captureQueue.size;
  status.hidden=!count&&!captureNotice;
  const queue=count?count+' capture'+(count===1?'':'s')+' queued · processing exact accepted scenes.':'';
  status.textContent=[queue,captureNotice].filter(Boolean).join(' ');
}
async function monitorCapture(spec,recover=false){
  if(captureQueue.has(spec.id))return;
  captureQueue.set(spec.id,{spec});persistCaptureQueue();captureFeedback();
  let receipt;
  try{
    let submitted=false;
    while(!receipt){
      try{
        if(recover||submitted){
          receipt=await (await api('/api/view-capture/'+spec.id,{cache:'no-store'})).json();
        }else{
          submitted=true;
          receipt=await (await api('/api/view-capture',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(spec)})).json();
          // The pose was displayed before its full shutter archive reached disk.
          // Keep the exact click and camera in the durable browser queue.
          if(receipt.status==='archiving'){
            receipt=null;submitted=false;recover=false;
            captureFeedback('Saving the displayed scene for this photo…');await wait(500);
          }
        }
      }catch(e){
        if(/^HTTP (400|409)$/.test(e.message))throw e;
        if(/^HTTP (401|403)$/.test(e.message)){
          captureFeedback('Capture saved for retry after sign-in.');await wait(3000);continue;
        }
        // Unknown transport outcome: reconcile original id. 404 permits
        // retry of the exact same immutable request, never a new shutter.
        if(/^HTTP 404$/.test(e.message)){recover=false;submitted=false;}
        captureFeedback('Waiting for capture request acknowledgement…');await wait(1250);
      }
    }
    while(receipt.status==='queued'){
      await wait(750);
      try{receipt=await (await api('/api/view-capture/'+spec.id,{cache:'no-store'})).json()}
      catch{captureFeedback('Waiting for the Mac capture receipt…');await wait(1500)}
    }
    if(receipt.status!=='ready')throw Error(receipt.error||'Capture did not complete');
    captureFeedback(receipt.renderQueued?'Saved raw capture with depth and pose. Ray-trace queued.':'Saved raw capture. '+(receipt.error||''));
  }catch(e){captureFeedback('Capture '+spec.id.slice(0,6)+' not confirmed: '+e.message)}
  finally{captureQueue.delete(spec.id);persistCaptureQueue();captureFeedback()}
}
function restoreCaptureQueue(){
  let saved=[];try{saved=JSON.parse(localStorage.getItem(captureQueueKey)||'[]')}catch{}
  if(Array.isArray(saved))for(const spec of saved)if(spec?.id)void monitorCapture(spec,true);
}
function requestViewCapture(which,view,sourceReceipt=null){
  const id=crypto.randomUUID?.().replaceAll('-','')??
    Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('');
  const requestedAt=Date.now()/1000,display=sourceReceipt?.display;
  // The next drag can already be in flight. Bind the camera actually
  // rendered with these pixels, including its exact projection aspect.
  if(display?.lens===which){
    void monitorCapture({id,requestedAt,...display,sourceId:sourceReceipt.id,sourceClock:sourceReceipt.clock});
    return;
  }
  const aspect=which==='phone'?9/16:view.aspect;
  const width=Math.max(16,16*Math.round(1024*Math.min(aspect,1)/16)),height=Math.max(16,16*Math.round(1024/Math.max(aspect,1)/16));
  // Freeze the requested angle against the actual accepted source shown
  // in this viewer, even when the live solver has since moved on.
  let resolved=view,source=display?null:sourceReceipt;
  try{if(source)resolved={...view,...captureCameraFromSource(source,which,view,width,height)}}
  catch{source=null;}
  void monitorCapture({id,requestedAt,lens:which,width,height,view:resolved,sourceId:source?.id??null,sourceClock:source?.clock??null});
}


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
    s=await (await api('/api/state')).json();presentationReport('state-ready');
  }catch(e){presentationReport('state-error',{error:presentationError(e)});
    if(source||sessionStorage.getItem('room-reset-ticket')){setTimeout(start,1500);return}
    return showLogin('Could not open this room.')
  }
  $('#login').hidden=true;
  sessionStorage.setItem(role,key);$('#unlock').reset();
  if(!source){
    restoreCaptureQueue();
    $('#home').hidden=false;
    controls();
    watchThread(thread,wait,()=>observing);
    watchOwner();
  }
  screen();
  // A private resident with an independent renderer already has a physical
  // authority. Avoid running a second synchronous cloth loop in the same
  // event loop as the owner's chat and phone controls, even on desktop.
  if(!source && (s.independentView || key==='signed-in-site' || navigator.userAgentData?.mobile || /Android/i.test(navigator.userAgent)
      || !window.WebGL2RenderingContext || !window.crypto?.subtle || !window.DecompressionStream)){
    return observeRoom();
  }
  if(!source)$('#view').addEventListener('webglcontextlost',observeRoom,{once:true});
  try{presentationReport('mount-start');await mount()}
  catch(e){
    presentationReport('mount-error',{error:presentationError(e)});console.error(e);
    if(!source)observeRoom();
    else setTimeout(reloadScene,5000);
  }
}
let modelPriority,renderSleep,senseNovaRoom;
function controls(){
  modelPriority=mountModelPriority(api,()=>s?.brain?.modelWorkPriority,result=>{if(s?.brain)s.brain.modelWorkPriority=result});
  renderSleep=mountSleep(api);
  senseNovaRoom=mountSenseNovaRoom(api);
  gallery=mountGallery(api);
  training=mountTraining(api,()=>s?.brain?.resourceBudget);
  fit=mountFit(api,()=>s,()=>lens);
  fit.refresh();
  playControls();
  phoneControls();
  memoryControls();
  resetControls();
  modelLogControls();
  portraitControls();
  layoutControls();
  const profiles=mountTikTokStudy(api);
  const direct=mountTikTokDM(api);
  const showProfiles=()=>{
    const visible=!document.hidden&&!$('#workspace > aside').hidden;
    profiles.setActive(tab==='profiles'&&visible);
    direct.setActive(tab==='direct'&&visible);
  };
  document.addEventListener('visibilitychange',showProfiles);
  for(const b of document.querySelectorAll('#room-layout button'))b.addEventListener('click',showProfiles);
  for(const b of document.querySelectorAll('[data-tab]'))b.onclick=()=>{
    tab=b.dataset.tab;
    if(tab!=='display')cancelOwnerContact?.();
    gallery.setActive(tab==='roll');
    training.setActive(tab==='training');
    senseNovaRoom.setActive(tab==='sensenova',s);
    for(const t of document.querySelectorAll('[data-tab]')){
      t.setAttribute('aria-pressed',String(t===b));
      t.classList.toggle('selected',t===b);$('#'+t.dataset.tab).hidden=t!==b;
    }
    showProfiles();
    refreshPhone();
    if(tab==='thread')$('#conversation').scrollTop=$('#conversation').scrollHeight;
    if(tab==='memory')loadNotes();
    else{noteRequest++;clearTimeout(noteDebounce);$('#notes').replaceChildren()}
  };
  bindOwnerControl();
  $('#compose').onsubmit=async e=>{
    e.preventDefault();
    const el=$('#compose textarea'),text=el.value.trim();
    if(!text||el.disabled)return;
    if(!pendingId||pendingId.text!==text)pendingId={id:Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-'),text};
    el.disabled=true;
    try{await api('/api/thread',{method:'POST',body:JSON.stringify(pendingId)});el.value='';pendingId=null;await thread()}
    catch{$('#receipt').textContent='Send unconfirmed. Retry to check.'}
    finally{el.disabled=false;el.focus()}
  };
  $('#compose textarea').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('#compose').requestSubmit()}};
}

// Owner-only. Bind the separate agreement review and install click to the
// same revision. A cancelled review, failed fetch or changed offer resets it.
let refreshPlay;
function playControls(){
  const setup=$('#play-setup'),review=$('#play-review'),status=$('#play-state');
  const dialog=$('#play-dialog'),terms=$('#play-terms'),error=$('#play-error');
  const accept=$('#play-accept'),install=$('#play-install'),close=$('#play-close');
  let ticket=0,version=null,sending=false;
  const offer=()=>s.handset?.apps?.includes('com.android.vending')?null:s.playSetup;
  const canReview=p=>!!p?.version&&['ready','failed'].includes(p.state);
  function reset(){
    ticket++;version=null;
    accept.checked=false;
    accept.disabled=install.disabled=true;
  }
  refreshPlay=()=>{
    const p=offer();
    setup.hidden=!p;
    review.hidden=!canReview(p);
    review.disabled=sending;
    const label={ready:'',installing:'Installing Google Play',failed:'Setup failed',active:'Google Play is active'}[p?.state];
    const message=[label,p?.message].filter(Boolean).join(' · ');
    if(status.textContent!==message)status.textContent=message;
    if(dialog.open&&(!canReview(p)||p.version!==version)){
      reset();
      dialog.close();
    }
  };
  close.onclick=()=>dialog.close();
  dialog.onclose=()=>{reset();terms.textContent=error.textContent=''};
  review.onclick=async()=>{
    const p=offer();
    if(!canReview(p)||sending||dialog.open)return;
    reset();
    const request=ticket;
    version=p.version;
    terms.textContent='Loading both agreements…';
    error.textContent='';
    dialog.showModal();
    dialog.scrollTop=0;
    try{
      const response=await api('/api/play-terms',{cache:'no-store'});
      const text=await response.text();
      if(request!==ticket||!dialog.open)return;
      if(!response.headers.get('Content-Type')?.startsWith('text/plain')||!text.trim())throw Error('Missing terms');
      terms.textContent=text;
      terms.scrollTop=0;
      accept.disabled=false;
    }catch{
      if(request!==ticket)return;
      terms.textContent='';
      error.textContent='Couldn’t load the agreements. Close this window and try again.';
    }
  };
  accept.onchange=()=>{install.disabled=!accept.checked||accept.disabled||sending};
  install.onclick=async()=>{
    const p=offer();
    if(!dialog.open||sending||!canReview(p)||version!==p.version||accept.disabled||!accept.checked)return;
    sending=true;
    install.disabled=accept.disabled=true;
    close.textContent='Close';
    try{
      await api('/api/play-setup',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({accept:true,version})});
      dialog.close();
      notifyPhone('Setup request accepted. Check progress here.');
    }catch{
      accept.checked=false;
      const msg='Setup unconfirmed. Check the Android tab before trying again.';
      if(dialog.open)error.textContent=msg;
      else notifyPhone(msg);
    }finally{
      sending=false;
      close.textContent='Not now';
      refreshPlay();
    }
  };
}

const noteQuery=$('#note-query'),noteHistory=[];
let noteDebounce,noteRequest=0;
function shortDate(value){
  if(value==null)return '';
  const d=new Date(typeof value==='number'?value*1000:value);
  if(!Number.isFinite(d.getTime()))return '';
  return d.toLocaleString([],{month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit'});
}
function memoryControls(){
  noteQuery.oninput=()=>{
    noteHistory.length=0;noteRequest++;
    $('#note-back').hidden=true;
    clearTimeout(noteDebounce);
    noteDebounce=setTimeout(()=>loadNotes(),240);
  };
  $('#note-back').onclick=()=>{
    const previous=noteHistory.pop();
    if(!previous)return;
    noteQuery.value=previous.query;
    loadNotes(previous.scroll);
  };
  $('#note-refresh').onclick=()=>loadNotes();
  $('#note-new').onclick=()=>editMemory(null);
  ownerAppControls();
  personalityControls();systemPromptControls();quinnConfigControls();
  $('#note-cancel').onclick=()=>closeMemoryEditor();
  $('#note-dialog').oncancel=e=>{e.preventDefault();closeMemoryEditor()};
  window.addEventListener('resize',sizeEditor);
  window.visualViewport?.addEventListener('resize',sizeEditor);
  window.visualViewport?.addEventListener('scroll',sizeEditor);
  $('#note-editor').onsubmit=e=>{e.preventDefault();void saveMemory(false)};
  $('#note-delete').onclick=()=>{
    if(editingMemory&&confirm('Permanently delete “'+editingMemory.title+'” from her notebook? This cannot be undone.'))void saveMemory('delete');
  };
  $('#note-archive').onclick=()=>{
    if(editingMemory&&confirm('Archive this memory? She will no longer recall it.'))void saveMemory(true);
  };
}
function ownerAppControls(){
  const dlg=$('#app-instructions-dialog'),pkg=$('#app-instructions-package'),field=$('#app-instructions-text'),
        status=$('#app-instructions-status'),save=$('#app-instructions-save'),cancel=$('#app-instructions-cancel'),load=$('#app-instructions-load');
  let busy=false,current='',saved='';
  const call=async body=>(await api('/api/personality-instructions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})).json();
  async function read(packageName){
    const response=await call({operation:'read-owner-app-instructions'});
    if(!response.apps||typeof response.apps!=='object')throw Error('Invalid settings');
    current=packageName;pkg.value=packageName;field.value=saved=response.apps[packageName]||'';
    status.textContent='';save.disabled=false;
  }
  $('#note-tiktok').onclick=async()=>{
    if(busy)return;busy=true;
    try{await read(current||'com.zhiliaoapp.musically');dlg.showModal();sizeEditor()}
    catch{$('#note-status').textContent='Could not open app instructions. Try again.'}
    finally{busy=false}
  };
  pkg.oninput=()=>{save.disabled=pkg.value.trim()!==current;status.textContent=save.disabled?'Load the selected app before saving.':''};
  load.onclick=async()=>{
    if(busy||!pkg.value.trim())return;
    if(field.value!==saved&&!confirm('Discard this unsaved draft?'))return;
    busy=true;
    try{await read(pkg.value.trim())}
    catch{status.textContent='Could not load this app. Your draft is still here.'}
    finally{busy=false}
  };
  const close=()=>{if(!busy)dlg.close()};cancel.onclick=close;dlg.oncancel=e=>{e.preventDefault();close()};
  $('#app-instructions-form').onsubmit=async e=>{
    e.preventDefault();if(busy||pkg.value.trim()!==current)return;
    busy=true;save.disabled=load.disabled=cancel.disabled=pkg.disabled=field.disabled=true;status.textContent='Saving…';
    const draft=field.value;
    try{
      const response=await call({operation:'save-owner-app-instructions',package:current,instructions:draft});
      if(!response.apps||typeof response.apps!=='object'||(response.apps[current]||'')!==draft)throw Error('Save not confirmed');
      saved=draft;dlg.close();$('#note-status').textContent='Owner app instructions saved separately from memory.';
    }catch{status.textContent='Save not confirmed. Your draft is still here.'}
    finally{busy=save.disabled=load.disabled=cancel.disabled=pkg.disabled=field.disabled=false}
  };
}
let personalitySaving=false,personalityLoading=false;
function personalityControls(){
  const dlg=$('#personality-dialog'),field=$('#personality-text'),status=$('#personality-status'),save=$('#personality-save'),cancel=$('#personality-cancel');
  $('#personality-edit').onclick=async()=>{
    if(personalityLoading||personalitySaving)return;
    personalityLoading=true;$('#personality-edit').disabled=true;
    try{
      const result=await (await api('/api/personality-instructions')).json();
      if(typeof result.instructions!=='string')throw Error('Invalid saved instructions');
      field.value=result.instructions;status.textContent='';dlg.showModal();sizeEditor();
    }catch{$('#note-status').textContent='Could not open personality instructions. Try again.'}
    finally{personalityLoading=false;$('#personality-edit').disabled=false}
  };
  const close=()=>{if(!personalitySaving)dlg.close()};
  cancel.onclick=close;dlg.oncancel=e=>{e.preventDefault();close()};
  $('#personality-form').onsubmit=async e=>{
    e.preventDefault();if(personalitySaving)return;
    personalitySaving=true;save.disabled=cancel.disabled=field.disabled=true;status.textContent='Saving…';
    const draft=field.value;
    try{
      const result=await (await api('/api/personality-instructions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({instructions:draft})})).json();
      if(result.instructions!==draft)throw Error('Save not confirmed');
      dlg.close();$('#note-status').textContent='Personality instructions saved. Applied to her next thought.';
    }catch{status.textContent='Save not confirmed. Your draft is still here.'}
    finally{personalitySaving=false;save.disabled=cancel.disabled=field.disabled=false}
  };
}
const THINKING_PROMPT_LABELS={quick:'Quick thinking',reflect:'Reflective thinking',critical:'Critical thinking',deep:'Deep thinking',full:'Full system prompt template'};
function thinkingPromptRange(template,layer){
  if(!['quick','reflect','critical','deep'].includes(layer))return null;
  const open='{{#'+layer+'}}',close='{{/'+layer+'}}';
  const a=template.indexOf(open),b=template.indexOf(close);
  if(a===-1&&b===-1)return {missing:true};
  if(a===-1||b<a+open.length||template.indexOf(open,a+open.length)!==-1||template.indexOf(close,b+close.length)!==-1)return {ambiguous:true};
  return {start:a+open.length,end:b};
}
function updateThinkingPrompt(template,layer,text){
  if(layer==='full')return text;
  const range=thinkingPromptRange(template,layer);
  if(!range||range.ambiguous)throw Error('Use the full template to edit this layer.');
  if(range.missing)return text?template+'\n{{#'+layer+'}}'+text+'{{/'+layer+'}}':template;
  return template.slice(0,range.start)+text+template.slice(range.end);
}
function systemPromptControls(){
  const button=$('#system-prompt-edit'),dlg=$('#system-prompt-dialog'),field=$('#system-prompt-text'),status=$('#system-prompt-status'),save=$('#system-prompt-save'),cancel=$('#system-prompt-cancel'),layer=$('#system-prompt-layer'),label=$('#system-prompt-text-label'),help=$('#system-prompt-layer-help');
  let busy=false,draft='',view='quick',initial='';
  const call=async payload=>(await api('/api/personality-instructions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)})).json();
  function show(which){
    const range=which==='full'?null:thinkingPromptRange(draft,which);
    if(range?.ambiguous){
      view='full';layer.value=view;field.value=draft;
      help.textContent='This layer has multiple or incomplete template sections. Edit them directly in the full template to preserve their exact structure.';
    }else{
      view=which;layer.value=which;
      field.value=which==='full'?draft:range.missing?'':draft.slice(range.start,range.end);
      help.textContent=which==='full'?'All shared instructions and conditional sections; live observations and action schema remain separate.':range.missing?'No separate section exists for this layer. Entering text will add one.':'Only this layer’s section changes; other sections are preserved.';
    }
    label.textContent=THINKING_PROMPT_LABELS[view]+' prompt';initial=field.value;
  }
  function retain(){
    if(field.value===initial)return;
    draft=updateThinkingPrompt(draft,view,field.value);
    initial=field.value;
  }
  layer.onchange=()=>{
    if(busy)return;
    const next=layer.value;
    try{retain();show(next);status.textContent='';sizeEditor()}
    catch{layer.value=view;status.textContent='Could not switch layers. Your text is still here.'}
  };
  button.onclick=async()=>{
    if(busy)return;
    busy=button.disabled=true;
    try{
      const result=await call({operation:'read-system-prompt'});
      if(typeof result.template!=='string')throw Error('Invalid template');
      draft=result.template;show('quick');status.textContent='';dlg.showModal();sizeEditor();
    }catch{$('#note-status').textContent='Could not open system prompt. Try again.'}
    finally{busy=button.disabled=false}
  };
  const close=()=>{if(!busy)dlg.close()};
  cancel.onclick=close;dlg.oncancel=e=>{e.preventDefault();close()};
  $('#system-prompt-form').onsubmit=async e=>{
    e.preventDefault();if(busy)return;
    try{retain()}catch{status.textContent='Could not retain this edit. Your draft is still here.';return}
    busy=save.disabled=cancel.disabled=field.disabled=layer.disabled=true;
    const saving=draft;status.textContent='Saving…';
    try{
      const result=await call({operation:'save-system-prompt',template:saving});
      if(result.template!==saving)throw Error('Save not confirmed');
      dlg.close();$('#note-status').textContent='System prompt saved. Applied to her next thought.';
    }catch{status.textContent='Save not confirmed. Your draft is still here.'}
    finally{busy=save.disabled=cancel.disabled=field.disabled=layer.disabled=false}
  };
}

let quinnConfigurationProgress=()=>{};
function quinnConfigControls(){
  const button=$('#quinn-config-edit'),dlg=$('#quinn-config-dialog'),field=$('#quinn-config-field'),status=$('#quinn-config-status'),save=$('#quinn-config-save'),close=$('#quinn-config-cancel');
  if(!button||!dlg)return;
  let generation=null,busy=false,showProgress=false;
  const call=async payload=>{
    const response=await fetch('/api/personality-instructions',{method:'POST',signal:AbortSignal.timeout?.(12000),headers:{Authorization:'Bearer '+key,'Content-Type':'application/json'},body:JSON.stringify(payload)});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||'HTTP '+response.status);
    return result;
  };
  function receipt(r){
    const a=r.applied;
    const info=['Desired generation '+r.desired.generation,a?'Applied generation '+a.appliedGeneration:'Not yet applied'];
    if(a?.native)info.push('Actual '+a.native.backend+' · '+a.native.slots+' native slots · '+a.native.contextPerSlot+' context per slot');
    if(a?.draining?.length)info.push(a.draining.length+' draining');
    if(a?.restartRequired?.length)info.push('Native changes pending: '+a.restartRequired.join(', '));
    if(a?.routeSwitchRequired)info.push('Backend switch pending');
    if(a?.unresolvedPrompts?.length)info.push('Unresolved prompts: '+a.unresolvedPrompts.join(', '));
    if(a?.configurationError)info.push(a.configurationError);
    status.textContent=info.join(' · ');
  }
  quinnConfigurationProgress=applied=>{if(dlg.open&&showProgress&&!busy&&generation!==null&&applied)receipt({desired:{generation},applied})};
  button.onclick=async()=>{
    if(busy)return;busy=button.disabled=true;
    try{const r=await call({operation:'read-quinn-config'});generation=r.desired.generation;field.value=JSON.stringify(r.desired.config,null,2);showProgress=true;receipt(r);dlg.showModal();sizeEditor()}
    catch{$('#note-status').textContent='Could not open thinking configuration.'}
    finally{busy=button.disabled=false}
  };
  close.onclick=()=>{if(!busy)dlg.close()};
  dlg.oncancel=e=>{e.preventDefault();if(!busy)dlg.close()};
  $('#quinn-config-form').onsubmit=async e=>{
    e.preventDefault();if(busy||generation===null)return;
    let config;try{config=JSON.parse(field.value)}catch{showProgress=false;status.textContent='Invalid JSON. Your draft is unchanged.';return}
    busy=save.disabled=close.disabled=true;
    try{
      const r=await call({operation:'save-quinn-config',config,generation});
      if(!r.desired||r.desired.generation!==generation+1)throw Error(r.error||'Save was not confirmed');
      generation=r.desired.generation;showProgress=true;receipt(r);
    }catch(e){showProgress=false;status.textContent=(e.message||'Save not confirmed')+'. Your draft is unchanged.'}
    finally{busy=save.disabled=close.disabled=false}
  };
}
let editingMemory=null,memorySaving=false;
function sizeEditor(){
  const dialog=$('#note-dialog[open],#personality-dialog[open],#reset-dialog[open],#app-instructions-dialog[open],#system-prompt-dialog[open],#quinn-config-dialog[open]');
  if(!dialog)return;
  const v=window.visualViewport,h=v?.height||window.innerHeight;
  dialog.style.setProperty('--note-space',h+'px');
  dialog.style.setProperty('--note-center',((v?.offsetTop||0)+h/2)+'px');
  const field=document.activeElement;
  if(field?.closest('.note-fields'))field.scrollIntoView({block:'nearest'});
}
function editMemory(item){
  if(memorySaving)return;
  editingMemory=item;
  $('#note-editor-title').textContent=item?'Edit memory':'Add memory';
  $('#note-title').value=item?.title||'';
  $('#note-kind').value=item?.kind||'fact';
  $('#note-body').value=item?.note||'';
  $('#note-edit-status').textContent='';
  $('#note-delete').hidden=$('#note-archive').hidden=!item;
  $('#note-conflict').hidden=true;
  $('#note-conflict').open=false;
  $('#note-save').textContent='Save';
  $('#note-dialog').showModal();
  sizeEditor();
  $('.note-fields').scrollTop=0;
}
function closeMemoryEditor(){
  if(memorySaving)return;
  editingMemory=null;
  $('#note-dialog').close();
  $('#note-editor').reset();
  $('#note-conflict p').textContent='';
}
async function saveMemory(archive){
  if(memorySaving||!$('#note-dialog').open)return;
  const item=editingMemory, fields={title:$('#note-title').value.trim(),body:$('#note-body').value.trim(),kind:$('#note-kind').value};
  const deleting=archive==='delete';
  const payload=archive?{op:deleting?'delete':'archive',id:item.id,version:item.version}:
    item?{op:'revise',id:item.id,version:item.version,...fields}:{op:'save',...fields};
  if(!archive&&(!fields.title||!fields.body)){ $('#note-edit-status').textContent='Enter a title and a memory.';return; }
  memorySaving=true;
  const controls=Array.from($('#note-editor').elements),status=$('#note-edit-status');
  for(const field of controls)field.disabled=true;
  status.textContent=deleting?'Deleting…':archive?'Archiving…':'Saving…';
  try{
    const reply=await (await api('/api/memory',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({...payload,format:'editor-v2'})})).json();
    if(reply.error==='changed'&&deleting){
      status.textContent='Memory changed. Close and reopen it before deleting.';
      $('#note-delete').hidden=true;
      return;
    }
    if(reply.error==='changed'&&item){
      const [latest]=await (await api('/api/memory?q=%23'+item.id)).json();
      if(!latest||latest.id!==item.id){status.textContent='This memory was archived. Your draft is still here.';return}
      editingMemory=latest;
      const conflict=$('#note-conflict');
      $('#note-conflict p').textContent=latest.title+' · '+human(latest.kind)+' — '+latest.note;
      conflict.hidden=false;conflict.open=true;
      $('#note-save').textContent='Save my edit';
      status.textContent='It changed. Review the saved version before replacing it.';
      $('.note-fields').scrollTop=$('.note-fields').scrollHeight;
      return;
    }
    if(reply.error){
      status.textContent=({private:'Remove codes, credentials, contact details, links or markup.',
        duplicate:'That title exists. Choose another or edit the existing memory.',
        missing:'This memory was archived. Your draft is still here.'})[reply.error]||
        'Check the title (1–96 characters), memory (1–700) and type.';
      return;
    }
    if(!reply.result)throw Error('Unconfirmed');
    memorySaving=false; closeMemoryEditor();
    if(!item||archive)noteQuery.value='';
    else noteQuery.value='#'+item.id;
    void loadNotes(0,deleting?'Deleted':archive?'Archived':'Saved');
  }catch(e){
    $('#note-edit-status').textContent=e.message==='HTTP 409'?
      'Memory changed or is invalid. Cancel, refresh and check your text before trying again.':
      'Could not confirm the change. Refresh before retrying.';
  }finally{memorySaving=false;for(const field of controls)field.disabled=false;}
}
function linkedNotes(article,label,items){
  if(!items?.length)return;
  const row=document.createElement('div');
  row.className='connections';
  const caption=document.createElement('small');
  caption.textContent=label;
  row.append(caption);
  for(const item of items){
    const button=document.createElement('button');
    button.textContent=item.title;
    button.onclick=()=>{
      noteHistory.push({query:noteQuery.value,scroll:$('#memory').scrollTop});
      if(noteHistory.length>50)noteHistory.shift();
      noteQuery.value='#'+item.id;
      loadNotes();
    };
    row.append(button);
  }
  article.append(row);
}
async function loadNotes(scroll=0,confirmation=''){
  clearTimeout(noteDebounce);
  const n=++noteRequest,query=noteQuery.value.trim(),status=$('#note-status');
  $('#note-back').hidden=!noteHistory.length;
  $('#notes').replaceChildren();
  status.textContent='Looking through her notes…';
  try{
    const items=await (await api('/api/memory?q='+encodeURIComponent(query))).json();
    if(n!==noteRequest||tab!=='memory')return;
    status.textContent=!items.length?(query?'No matching notes.':'She hasn’t written any notes yet.'):
      (query?'Matches':'Recent notes')+' · '+items.length;
    if(confirmation)status.textContent=confirmation+' · '+status.textContent;
    for(const item of items){
      const article=document.createElement('article');
      const meta=document.createElement('small'),title=document.createElement('h2'),note=document.createElement('p');
      meta.textContent=[human(item.kind||'note'),shortDate(item.when)].filter(Boolean).join(' · ');
      title.textContent=item.title;
      // All note contents, including wiki text, are inert in the owner view.
      note.textContent=item.note;
      article.append(meta,title,note);
      if(item.version){
        const edit=document.createElement('button');
        edit.type='button';edit.className='note-edit';edit.textContent='Edit';
        edit.onclick=()=>editMemory(item);
        article.append(edit);
      }
      linkedNotes(article,'Links',item.links);
      linkedNotes(article,'Linked from',item.backlinks);
      $('#notes').append(article);
    }
    $('#memory').scrollTop=scroll;
  }catch(e){
    if(n===noteRequest)status.textContent=(confirmation?confirmation+'. ':'')+'Her notes are unavailable. Tap refresh to retry.';
  }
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
// Forward the real pointer samples as they occur, rather than classifying a gesture on release.
function livePointerStream(img,api,tab,begin,notice,displayFor=()=>undefined){
  const active=new Set(),queue=[];
  let gesture=null,view=null,position=null,sending=false,display;
  const id=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
  function projection(){
    const rect=img.getBoundingClientRect(),scale=Math.min(rect.width/img.naturalWidth,rect.height/img.naturalHeight);
    const width=img.naturalWidth*scale,height=img.naturalHeight*scale;
    if(!width||!height)return null;
    const left=rect.left+(rect.width-width)/2,top=rect.top+(rect.height-height)/2;
    const unit=n=>Math.max(0,Math.min(1,n))*1000;
    return e=>({x:unit((e.clientX-left)/width),y:unit((e.clientY-top)/height),
      inside:e.clientX>=left&&e.clientX<=left+width&&e.clientY>=top&&e.clientY<=top+height});
  }
  function push(phase,e,g=gesture,v=view){
    const p=e?position?.(e):{x:0,y:0};
    if(!p||!g)return;
    const row={phase,id:e?.pointerId??0,x:p.x,y:p.y,t:e?.timeStamp??performance.now(),pressure:e?.pressure??0};
    const tail=queue[queue.length-1];
    if(tail&&tail.gesture===g)tail.events.push(row);
    else queue.push({gesture:g,view:v,display,events:[row]});
    flush();
  }
  let flushWaiters=[];
  async function flush(){
    if(sending)return;
    sending=true;
    try{
      while(queue.length){
        const first=queue[0],events=[];
        // Split only to fit the existing HTTP request body capacity; retain all samples in order.
        while(first.events.length){
          const row=first.events[0];
          const test={rawTouch:true,tab,gesture:first.gesture,view:first.view,events:[...events,row]};
          if(events.length&&new TextEncoder().encode(JSON.stringify(test)).length>12000)break;
          events.push(first.events.shift());
        }
        if(!first.events.length)queue.shift();
        const data={rawTouch:true,tab,gesture:first.gesture,view:first.view,display:first.display,events};
        try{
          await api('/api/phone-control',{method:'POST',cache:'no-store',keepalive:true,
            headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
        }catch{
          // Unknown submission is never replayed; tell Android to release any
          // contact it may have received, then allow the next deliberate press.
          for(let i=queue.length-1;i>=0;i--)if(queue[i].gesture===first.gesture)queue.splice(i,1);
          if(gesture===first.gesture){active.clear();gesture=view=position=null;}
          try{await api('/api/phone-control',{method:'POST',keepalive:true,headers:{'Content-Type':'application/json'},
            body:JSON.stringify({rawTouch:true,tab,gesture:first.gesture,view:first.view,
              events:[{phase:'cancel',id:0,x:0,y:0,t:performance.now(),pressure:0}]})})}catch{}
          notice('Android touch delivery interrupted. Try a new press.');
        }
      }
    }finally{sending=false;for(const done of flushWaiters.splice(0))done()}
  }
  function settled(){return sending||queue.length?new Promise(resolve=>flushWaiters.push(resolve)):Promise.resolve()}
  function cancel(){
    if(!active.size)return;
    push('cancel',null);
    active.clear();gesture=view=position=null;
  }
  function down(e){
    if(e.button!==0)return false;
    if(!active.size){
      const v=begin(),p=projection();
      if(!v||!p||!p(e).inside)return false;
      gesture=id();view=v;position=p;display=displayFor();
    }else if(!position?.(e)?.inside)return false;
    if(active.has(e.pointerId))return false;
    e.preventDefault();img.setPointerCapture(e.pointerId);
    active.add(e.pointerId);push('down',e);
    return true;
  }
  function move(e){
    if(!active.has(e.pointerId))return false;
    e.preventDefault();
    const samples=e.getCoalescedEvents?.()||[];
    for(const sample of samples.length?samples:[e])push('move',sample);
    return true;
  }
  function up(e){
    if(!active.has(e.pointerId))return false;
    e.preventDefault();push('up',e);active.delete(e.pointerId);
    if(!active.size)gesture=view=position=null;
    return true;
  }
  window.addEventListener('pagehide',cancel);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)cancel()});
  return {down,move,up,cancel,settled,lost:e=>{if(active.has(e.pointerId))cancel()},active:()=>active.size>0};
}
let pendingPhone=false,phoneNotice='',noticeTimer,controlChange=null,ownerPauseAck=null,ownerPauseAckAt=-Infinity;
function ownerPaused(){return ownerPauseAck===null?!!s?.paused:ownerPauseAck}
function ownerRawAvailable(){
  const h=s?.handset;
  return !!(ownerPaused()&&h?.rawTouch&&!protectedPhone(h)&&screenUrl&&screenDisplay&&!$('#screen').hidden&&!controlChange?.returning);
}
function renderOwnerControl(){
  $('#pause').textContent=controlChange?.returning?'Returning control…':controlChange?.requesting?'Taking control…':ownerPaused()?'Return control':'Take control';
}
function bindOwnerControl(){
  $('#pause').onclick=async()=>{
    // Owner control is an independent acknowledged operation, not a frame event.
    if(controlChange?.requesting)return;
    const paused=controlChange?.returning?true:!ownerPaused();
    controlChange={requesting:true,returning:!paused};
    $('#pause').textContent=paused?'Taking control…':'Returning control…';
    try{
      if(!paused)await settleOwnerContact?.();
      const response=await api('/api/pause',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({paused})});
      const result=await response.json();ownerPauseAck=!!result.paused;ownerPauseAckAt=performance.now();
      controlChange=result.returning?{requesting:false,returning:true}:null;
    }catch(e){
      controlChange=null;
      const msg=e.message==='HTTP 409'?'Control is changing hands.':'Check your connection and try again.';
      $('#action').textContent=msg;notifyPhone(msg);
    }finally{renderOwnerControl();refreshPhone()}
  };
}
function phoneProgress(){
  const task=s.phoneTask,line=$('#phone-progress'),label=$('#phone-state'),stop=$('#phone-stop');
  line.hidden=!task;
  if(!task)return;
  const running=['active','retrying','waiting','blocked'].includes(task.status);
  const step=typeof task.step==='number'?'Step '+task.step:task.step;
  const message=[human(task.status),task.goal,step].filter(Boolean).join(' · ');
  if(label.textContent!==message)label.textContent=message;
  stop.hidden=!running;
  stop.disabled=pendingPhone;
}
function notifyPhone(msg){
  clearTimeout(noticeTimer);
  phoneNotice=msg;
  noticeTimer=setTimeout(()=>{phoneNotice='';refreshPhone()},4000);
  refreshPhone();
}
// Paint directly into the Android panel. This image never becomes a scene texture.
function ownerDisplay(api,state,point,notice){
  const tab=Array.from(crypto.getRandomValues(new Uint8Array(24)),n=>n.toString(16).padStart(2,'0')).join('');
  const img=document.createElement('img');
  img.id='owner-display';img.alt='Android';img.hidden=true;img.draggable=false;
  document.querySelector('#glass').append(img);
  const current=()=>{
    const s=state(),h=s?.handset;
    return !document.hidden&&!screenView&&s?.paused&&h?.sensitive&&h.device==='play'&&!h.physical&&
      ['private','authentication'].includes(h.blocked)&&h.view;
  };
  let active,object,touch,generation=0,running=false,busy=false,lastFrame=0;
  function clear(){
    generation++;active=touch=null;
    if(!current())raw.cancel();
    img.hidden=true;img.removeAttribute('src');
    if(object)URL.revokeObjectURL(object);
    object=null;
  }
  const request=(view,target,input)=>api('/api/phone-control',{
    method:'POST',cache:'no-store',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({ownerDisplay:true,view,tab,target,input})
  });
  async function poll(){
    running=true;
    while(current()){
      const view=current(),epoch=generation;
      let url;
      try{
        const r=await request(view,'display');
        if(r.headers.get('Content-Type')?.startsWith('image/jpeg')){
          url=URL.createObjectURL(await r.blob());
          const frame=new Image();frame.src=url;await frame.decode();
          if(epoch===generation&&view===current()){
            if(object&&(frame.naturalWidth!==img.naturalWidth||frame.naturalHeight!==img.naturalHeight)){
              raw.cancel();touch=null;
            }
            if(object)URL.revokeObjectURL(object);
            img.src=object=url;active=view;img.hidden=false;lastFrame=performance.now();
          }
        }else if(!active)await new Promise(resolve=>setTimeout(resolve,100));
      }catch{
        clear();
        await new Promise(resolve=>setTimeout(resolve,600));
      }finally{if(url&&url!==object)URL.revokeObjectURL(url)}
      await new Promise(resolve=>setTimeout(resolve,90));
    }
    clear();running=false;
  }
  function sync(){
    if(active&&(current()!==active||performance.now()-lastFrame>3000))clear();
    if(current()&&!running)poll();
  }
  document.addEventListener('visibilitychange',sync);
  window.addEventListener('pagehide',clear);
  const raw=livePointerStream(img,api,tab,()=>state()?.handset?.rawTouch&&active===current()?active:null,notice);
  img.oncontextmenu=e=>e.preventDefault();
  img.onpointermove=e=>raw.move(e);
  img.onpointerdown=e=>{
    if(state()?.handset?.rawTouch){raw.down(e);return;}
    if(busy||!e.isPrimary||e.button!==0||!active||active!==current())return;
    const project=point(img),start=project?.(e);
    if(!start?.inside)return;
    img.setPointerCapture(e.pointerId);
    touch={view:active,id:e.pointerId,project,start,t:e.timeStamp,left:e.clientX,top:e.clientY};
  };
  img.onpointercancel=e=>{raw.lost(e);touch=null};
  img.onlostpointercapture=e=>{raw.lost(e);touch=null};
  img.onpointerup=async e=>{
    if(raw.up(e))return;
    if(!touch||touch.id!==e.pointerId)return;
    const {view,project,start:{x,y},t,left,top}=touch;
    touch=null;
    if(!active||view!==current()||busy)return;
    const end=(point(img)||project)(e),swipe=Math.hypot(e.clientX-left,e.clientY-top)>7;
    busy=true;
    try{
      await request(view,swipe?'swipe':e.timeStamp-t>=500?'hold':'tap',
        swipe?{x,y,x2:end.x,y2:end.y}:{x,y});
    }catch{notice('Check the Android screen before trying again.')}
    finally{busy=false}
  };
  return sync;
}

let refreshOwnerDisplay;
function refreshPhone(){
  refreshOwnerDisplay?.();
  const h=s.handset,manual=!!(ownerPaused()&&h);
  const locked=pendingPhone||h?.busy,inRoom=h?.package==='org.biomerte.room';
  phoneProgress();
  refreshPlay();
  refreshTikTok();
  const focus=screenView&&screenView===h?.view?h.focusWindow:null;
  const foreground=screenPackage||(screenUrl?'Android':h?.package)||'Android';
  $('#foreground').textContent=screenUnpaired?foreground+' · display only':focus?.resumedPackage&&focus.resumedPackage!==foreground?
    foreground+' over '+focus.resumedPackage:foreground;
  const play=h?.apps?.includes('com.android.vending');
  $('#device-kind').textContent=h?[h.physical?'Device':h.device==='play'?'Emulator':'Android',play?'Play Store':'',h.internet?'Online':'Local'].filter(Boolean).join(' · '):'Offline';
  $('#manual').hidden=!manual;
  $('#screen').classList.toggle('interactive',ownerRawAvailable()||!!(manual&&!controlChange?.returning&&!h?.sensitive&&screenView&&!locked&&!inRoom&&screenView===h.view));
  $('#disconnected').textContent=h?.sensitive?(h.blocked==='unavailable'?'Android display unavailable.':(h.device==='play'?(manual?'Connecting to Android…':'Take control to use this screen.'):'Private Android screen.')):'Waiting for the Android display';
  $('#phone-result').textContent=phoneNotice||(!manual?'':screenUrl&&!screenView?'Waiting for a current screen…':locked?'Waiting for Android…':
    h.sensitive?(h.device==='play'&&h.blocked!=='unavailable'?'Use the Android keyboard to sign in.':'Use Back or Home to leave this screen.'):h.result||(inRoom?'Use Home to leave the room app.':'Tap, hold or swipe the screen.'));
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
  mode.querySelector('[value=search]').hidden=mode.querySelector('[value=store]').hidden=!h.internet||!play;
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
    const label=action==='browse'?'https://…':action==='search'?'App name':action==='store'?'App package':'Text for Android';
    field.placeholder=label;field.setAttribute('aria-label',label);
    field.type=action==='browse'?'url':'text';
    if(action==='browse'||action==='store')field.maxLength=action==='browse'?1000:180;else field.removeAttribute('maxlength');
  }
  $('#run-phone').textContent={open:'Open',install:'Install',browse:'Go',type:'Type',store:'View',search:'Find'}[action];
  $('#run-phone').disabled=!!locked||!!(choices&&!packages.value);
}
// A shortcut starts one resident task. Its receipts and cancellation belong
// to the existing phone panel, including after the viewer reconnects.
let refreshTikTok;
function tikTokControls(send){
  const panel=$('#tiktok'),create=$('#tt-create'),current=$('#tt-current');
  const count=$('#tt-count'),query=$('#tt-query'),follow=$('#tt-follow');
  const media=$('#tt-media'),preview=$('#tt-preview'),caption=$('#tt-caption'),status=$('#tt-media-status');
  const packages=['com.zhiliaoapp.musically','com.ss.android.ugc.trill'];
  const comment=$('#tt-comment'),postComment=$('#tt-send-comment');
  let waiting,previewUrl,ticket=0,draftItem;
  comment.oninput=()=>{
    if(!comment.value)draftItem=null;
    else if(!draftItem&&visible())draftItem=s.handset?.videoItem;
    refreshTikTok();
  };
  postComment.onclick=()=>{
    refreshTikTok();
    if(postComment.disabled||!visible()||!draftItem||draftItem!==s.handset?.videoItem)return;
    run({kind:'comment',text:comment.value});
  };
  function reason(){
    if(s.paused)return 'You have control.';
    if(pendingPhone||waiting||s.handset?.busy)return 'Waiting for Android…';
    return '';
  }
  const visible=()=>screenView&&screenView===s.handset?.view&&!$('#screen').hidden;
  const handle=()=>/^@[a-z0-9_](?:[a-z0-9_.]{0,22}[a-z0-9_])?$/i.test(query.value.trim());
  refreshTikTok=()=>{
    const h=s.handset;
    if(waiting&&waiting.id!==s.phoneTask?.id)waiting=null;
    panel.hidden=!h||h.sensitive||h.physical||h.device!=='play'||!packages.some(id=>h.apps?.includes(id));
    create.hidden=panel.hidden||!h.canCompose;
    if(create.hidden)create.open=false;
    if(panel.hidden||!panel.open)return;
    const why=reason(),busy=!!why;
    if($('#tt-status').textContent!==why)$('#tt-status').textContent=why;
    $('#tt-browse').disabled=busy;
    current.hidden=!packages.includes(h.package);
    for(const b of current.children)b.disabled=busy||!visible();
    $('#tt-comment-row').hidden=current.hidden;
    const stale=!!draftItem&&draftItem!==h.videoItem;
    const text=comment.value;
    comment.disabled=busy||current.hidden;
    postComment.disabled=busy||current.hidden||!visible()||!draftItem||stale||!text;
    if(!why&&comment.value){
      if(stale)$('#tt-status').textContent='Video changed. Clear the draft to comment on another video.';
      else if(!draftItem)$('#tt-status').textContent='Wait for a visible video, then edit your comment.';

    }
    $('#tt-search').disabled=busy||!query.value.trim();
    follow.hidden=!handle();
    follow.disabled=busy;
    const label='Follow '+query.value.trim();
    if(!follow.hidden&&follow.textContent!==label)follow.textContent=label;
    $('#tt-draft').disabled=$('#tt-post').disabled=busy||!previewUrl||!media.value;
  };
  panel.ontoggle=()=>{
    if(!panel.open)create.open=false;
    refreshTikTok();
  };
  async function run(routine){
    if(panel.hidden||!panel.open||reason())return;
    const before=s.phoneTask?.id;
    const request={action:'tiktok',view:s.handset.view,routine};
    if(routine.kind==='comment')request.item=draftItem;
    if(!await send('phone-goal',request))return;
    if(routine.kind==='comment'&&comment.value===routine.text){comment.value='';draftItem=null}
    // Keep the controls locked between the POST response and the state poll.
    waiting={id:before};
    if(routine.media){caption.value='';create.open=false}
    notifyPhone('TikTok task requested.');
    $('#display').scrollTop=0;
  }
  $('#tt-browse').onclick=()=>{
    if(count.reportValidity())run({kind:'browse',tab:$('#tt-feed').value,count:count.valueAsNumber});
  };
  for(const button of current.children){
    let pressed;
    button.onpointerdown=()=>{pressed=screenView};
    button.onclick=e=>{
      if(current.hidden||!visible()||(e.detail&&pressed!==screenView))return notifyPhone('Check the current TikTok screen and try again.');
      run({kind:button.dataset.ttCurrent});
    };
  }
  query.oninput=refreshTikTok;
  query.onkeydown=e=>{
    if(e.key==='Enter'&&!e.isComposing){e.preventDefault();$('#tt-search').click()}
  };

  $('#tt-search').onclick=()=>{
    const text=query.value;

    if(text)run({kind:'search',query:text});
  };
  follow.onclick=()=>{if(handle())run({kind:'follow',handle:query.value.trim().toLowerCase()})};

  // Never preselect the most recent capture. Invalidate the previous choice
  // immediately, even if its preview is still loading.
  function clearPreview(){
    ++ticket;
    if(previewUrl)URL.revokeObjectURL(previewUrl);
    previewUrl=null;preview.removeAttribute('src');$('#tt-selected').hidden=true;
    status.textContent='';
    refreshTikTok();
    return ticket;
  }
  async function loadMedia(){
    const token=clearPreview();
    media.replaceChildren(new Option('Loading…',''));
    try{
      const items=await (await api('/api/roll')).json();
      if(token!==ticket)return;
      const synced=items.filter(item=>item.status==='ready'&&item.phone===true&&
        /^[a-f0-9]{32}$/.test(item.id)&&['photo','video'].includes(item.kind));
      media.replaceChildren(new Option('Choose a photo or video',''),...synced.map(item=>{
        const name=item.kind==='video'?'Video':item.lens==='front'?'Selfie':'Photo';
        return new Option(name+' · '+shortDate(item.created),item.id+(item.kind==='video'?'.mp4':'.jpg'));
      }));
      if(!synced.length)status.textContent='Only finished photos and videos synced to Android appear here.';
    }catch{
      if(token!==ticket)return;
      media.replaceChildren(new Option('Unavailable',''));
      status.textContent='Couldn’t load Gallery. Tap refresh to retry.';
    }
  }
  create.ontoggle=()=>{if(create.open)loadMedia();else clearPreview()};
  $('#tt-refresh').onclick=loadMedia;
  media.onchange=async()=>{
    const token=clearPreview();
    if(!media.value)return;
    status.textContent='Loading preview…';
    let blob;
    try{
      blob=await url('/api/roll/'+media.value.slice(0,32)+'/preview');
      if(token!==ticket)return;
      preview.src=blob;
      await preview.decode();
      if(token!==ticket)return;
      previewUrl=blob;$('#tt-selected').hidden=false;
      status.textContent='Posting uses the current TikTok account and audience settings.';
      refreshTikTok();
    }catch{
      if(token===ticket)status.textContent='Preview unavailable. Refresh and select the item again.';
    }finally{if(blob&&blob!==previewUrl)URL.revokeObjectURL(blob)}
  };
  for(const kind of ['draft','post'])$('#tt-'+kind).onclick=()=>{
    if(create.hidden||!create.open||!previewUrl||!media.value)return;
    const text=caption.value;
    run({kind,media:media.value,caption:text});
  };
}
function phoneControls(){
  if(!source)refreshOwnerDisplay=ownerDisplay(api,()=>tab==='display'?s:null,displayPoint,notifyPhone);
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
  tikTokControls(send);
  $('#phone-stop').onclick=()=>{
    const id=s.phoneTask?.id;
    if(id!=null)send('phone-goal',{id,action:'cancel'});
  };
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

    if(target==='browse'&&!field.value.startsWith('https://'))
      return notifyPhone('Use a public HTTPS address.');
    const input=target==='type'?{text:field.value}:target==='search'?{text:field.value}:target==='browse'?{url:field.value.trim()}:
      {package:target==='store'?field.value.trim():$('#packages').value};
    if(await control(target==='search'?'store':target,input))field.value='';
  };
  let touch;
  const rawTab=Array.from(crypto.getRandomValues(new Uint8Array(24)),n=>n.toString(16).padStart(2,'0')).join('');
  const raw=livePointerStream(img,api,rawTab,()=>ownerRawAvailable()?'owner-public-display':null,notifyPhone,()=>screenDisplay);
  cancelOwnerContact=()=>{raw.cancel();touch=null};
  settleOwnerContact=()=>{cancelOwnerContact();return raw.settled()};
  img.oncontextmenu=e=>e.preventDefault();
  img.onpointermove=e=>raw.move(e);
  img.onpointerdown=e=>{
    if(s.handset?.rawTouch){raw.down(e);return;}
    if(!e.isPrimary||e.button!==0||!img.classList.contains('interactive'))return;
    const point=displayPoint(img),start=point?.(e);
    if(!start?.inside)return;
    img.setPointerCapture(e.pointerId);
    touch={id:e.pointerId,view:screenView,point,start,t:e.timeStamp,left:e.clientX,top:e.clientY};
  };
  img.onpointercancel=e=>{raw.lost(e);touch=null};
  img.onlostpointercapture=e=>{raw.lost(e);touch=null};
  img.onpointerup=e=>{
    if(raw.up(e))return;
    if(!touch||touch.id!==e.pointerId)return;
    const {view,point,start:{x,y},t,left,top}=touch;
    touch=null;
    if(!screenView||screenView!==view||img.hidden)return;
    const end=(displayPoint(img)||point)(e);
    if(Math.hypot(e.clientX-left,e.clientY-top)>7)control('swipe',{x,y,x2:end.x,y2:end.y},view);
    else control(e.timeStamp-t>=500?'hold':'tap',{x,y},view);
  };
}
let threadRequest=0;
async function thread(){
  const n=++threadRequest;
  const items=await (await api('/api/thread')).json();
  if(n!==threadRequest)return;
  const digest=JSON.stringify(items.map(m=>[m.id,m.from,m.text,m.quality]));if(digest===latestThread)return;
  latestThread=digest;
  const pane=$('#conversation');
  for(const img of pane.querySelectorAll('img')) URL.revokeObjectURL(img.src);
  pane.replaceChildren();
  for(const m of items){
    const msg=document.createElement('div'),sender=document.createElement('strong');
    msg.className='bubble';
    sender.className='sender';
    switch(m.from){
      case 'owner': msg.classList.add('mine');sender.textContent='You';break;
      case 'coach': msg.classList.add('coach');sender.textContent='Routine Coach';break;
      case 'resident': sender.textContent='Sophia';break;
      default: sender.textContent='Unknown sender';
    }
    msg.append(sender,m.text);
    const when=document.createElement('time');when.textContent=stamp(m.time);msg.append(when);
    pane.append(msg);
    if(m.photo){
      const img=document.createElement('img');img.alt='Shared photo';sender.after(img);
      if(m.mediaId)gallery.link(img,m.mediaId,m.kind);
      url('/api/image/'+m.id).then(src=>{
        if(img.isConnected)img.src=src;
        else URL.revokeObjectURL(src);
      }).catch(()=>{img.alt='Photo unavailable'});
    }
  }
  pane.scrollTop=pane.scrollHeight;
}
let portraitOptionsKey='', portraitSwitching=false;
function refreshPortraitPicker(){
  const panel=$('#portrait-picker'),select=$('#portrait-version'),button=$('#portrait-select');
  if(!panel||!select||!button)return;
  const variants=Array.isArray(s.portraitVersions)?s.portraitVersions:[];
  panel.hidden=!variants.length;
  const signature=JSON.stringify(variants);
  if(signature!==portraitOptionsKey){
    const prior=select.value;
    select.replaceChildren(...variants.map(v=>new Option(v.label,v.digest)));
    select.value=variants.some(v=>v.digest===prior)?prior:s.portraitDigest;
    portraitOptionsKey=signature;
  }
  button.disabled=portraitSwitching||!select.value||select.value===s.portraitDigest;
}
function portraitControls(){
  const select=$('#portrait-version'),button=$('#portrait-select'),status=$('#portrait-status');
  if(!select||!button)return;
  select.onchange=()=>{status.textContent='';refreshPortraitPicker()};
  button.onclick=async()=>{
    if(button.disabled)return;
    const digest=select.value;
    portraitSwitching=true;refreshPortraitPicker();status.textContent='Loading selected resident model…';
    try{
      const result=await(await api('/api/style',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'select_portrait',digest})})).json();
      if(result.digest!==digest)throw Error('Selection was not confirmed');
      status.textContent='Selected. The room view will reload the new model.';
      await nextState();refreshRig?.();
    }catch(e){status.textContent='Model was not switched. Wait for the current action to finish and try again.'}
    finally{portraitSwitching=false;refreshPortraitPicker()}
  };
  refreshPortraitPicker();
}
// Owner tools only. Never put the question in Sophia's conversation or goal queue.
function mountTikTokDM(api){
  const list=$('#dm-list'),scan=$('#dm-scan'),status=$('#dm-state'),error=$('#dm-error');
  const histories=new Map();
  let active=false,timer,serial=0,edits=0,queue=Promise.resolve(),snapshot='';
  function noteLink(id,text){
    const button=document.createElement('button');
    button.textContent=text;
    button.onclick=()=>{
      noteQuery.value='#'+id;
      $('[data-tab="memory"]').click();
    };
    return button;
  }
  function savedMessages(row){
    const prior=histories.get(row.id);
    const same=prior&&prior.account===row.account&&prior.handle===row.handle;
    if(same&&prior.version===row.version)return prior.details;
    const details=document.createElement('details'),summary=document.createElement('summary');
    const messages=document.createElement('div');
    summary.textContent='Saved messages';
    messages.className='dm-history';
    details.append(summary,messages);
    histories.set(row.id,{account:row.account,handle:row.handle,version:row.version,details});
    let revision=0;
    details.ontoggle=async()=>{
      const token=++revision;
      const current=()=>active&&token===revision&&details.open&&histories.get(row.id)?.details===details;
      messages.replaceChildren();
      if(!current())return;
      messages.textContent='Loading saved messages…';
      try{
        const result=await request('history',{id:row.id});
        if(!current())return;
        const peer=result.conversation;
        messages.textContent=result.messages.length?'':'No saved messages yet.';
        for(const message of result.messages){
          const bubble=document.createElement('p'),sender=document.createElement('span'),body=document.createElement('span');
          const outgoing=message.direction==='out';
          bubble.className=outgoing?'bubble mine':'bubble';
          sender.className='sender';
          sender.textContent=outgoing?peer.account:peer.handle||peer.name;
          body.textContent=message.text;
          bubble.append(sender,body);
          messages.append(bubble);
        }
        messages.scrollTop=messages.scrollHeight;
      }catch(e){
        if(current())messages.textContent='Could not load saved messages. '+e.message;
      }
    };
    if(same&&prior.details.open)details.open=true;
    return details;
  }
  function item(row,problem,asleep){
    const article=document.createElement('article'),label=document.createElement('label');
    const toggle=document.createElement('input'),identity=document.createElement('span');
    toggle.type='checkbox';
    toggle.checked=row.enabled;
    toggle.disabled=!!row.ambiguous&&!row.enabled;
    toggle.onchange=()=>change('set',{id:row.id,enabled:toggle.checked});
    identity.textContent=row.name||row.handle;
    const account=document.createElement('small');
    account.textContent=[row.handle!==row.name&&row.handle,'via '+row.account].filter(Boolean).join(' · ');
    identity.append(account);
    label.append(identity,toggle);
    article.append(label);
    if(row.preview){
      const preview=document.createElement('p');
      preview.textContent=row.preview;
      preview.className='dm-preview';
      article.append(preview);
    }
    const detail=document.createElement('small');
    const state=row.ambiguous?'Duplicate name · waiting for a distinct TikTok identity':
      !row.visible?'Outside the latest inbox':
      !row.enabled?'Replies off':
      row.uncertain?'Send unconfirmed · checking the thread before replying':
      !row.initialized?'Waiting for first read':
      asleep?(row.pending?row.pending+' new · ':'')+'Replies start when Sophia wakes':
      row.pending?row.pending+' new · waiting for Qwen':'Replies on';
    detail.textContent=[row.unread&&'Unread',state,problem].filter(Boolean).join(' · ');
    article.append(detail);
    if(row.note||row.initialized)article.append(savedMessages(row));
    if(row.note)article.append(noteLink(row.note,'Conversation memory'));
    if(row.profile)article.append(noteLink(row.profile,'Profile'));
    return article;
  }
  function render(result){
    const rows=result.conversations,enabled=rows.filter(row=>row.enabled).length;
    scan.disabled=result.active;
    status.textContent=result.status.phase+(result.checkedAt?' · Last check '+new Date(result.checkedAt*1000)
      .toLocaleTimeString([],{hour:'numeric',minute:'2-digit'}):'');
    const key=JSON.stringify([rows,result.status.errors,result.status.asleep]);
    if(key===snapshot)return;
    snapshot=key;
    $('#dm-count').textContent=rows.length?enabled+' enabled · '+rows.length+' total':'';
    $('#dm-empty').hidden=!!rows.length;
    $('#dm-empty').textContent=result.checkedAt?'No conversations in the last inbox check.':'Check the paired phone for conversations.';
    const focus=[...list.children].find(a=>a.contains(document.activeElement))?.dataset.id;
    const retained=new Set(rows.filter(row=>row.note||row.initialized).map(row=>row.id));
    for(const id of histories.keys())if(!retained.has(id))histories.delete(id);
    list.replaceChildren(...rows.map(row=>{
      const article=item(row,result.status.errors?.[row.id],result.status.asleep);
      article.dataset.id=String(row.id);
      return article;
    }));
    if(focus)list.querySelector('[data-id="'+focus+'"] input')?.focus({preventScroll:true});
  }
  async function request(action,data={}){
    const response=await api('/api/memory',{method:'POST',body:JSON.stringify({operation:'tiktok-dm',action,...data})});
    const result=await response.json();
    if(result.error)throw Error(result.error);
    return result;
  }
  async function refresh(){
    clearTimeout(timer);
    if(!active||edits)return;
    const token=++serial;
    try{
      const result=await request('list');
      if(token!==serial||!active)return;
      render(result);
    }catch(e){
      if(token===serial)status.textContent='Could not reach the Room. Retrying…';
    }finally{
      if(active&&token===serial)timer=setTimeout(refresh,3000);
    }
  }
  function change(action,data={}){
    ++serial;
    ++edits;
    clearTimeout(timer);
    error.textContent='';
    scan.disabled=true;
    queue=queue.then(async()=>{
      try{
        const result=await request(action,data);
        if(active&&edits===1)render(result);
      }catch(e){
        snapshot='';
        error.textContent='Change unconfirmed. '+e.message;
      }finally{
        --edits;
        if(!edits)await refresh();
      }
    });
    return queue;
  }
  scan.onclick=()=>change('scan');
  return {setActive(value){
    if(active===value)return;
    active=value;
    ++serial;
    clearTimeout(timer);
    if(active)return refresh();
    list.replaceChildren();
    histories.clear();
    snapshot='';
  }};
}

function mountTikTokStudy(api){
  const username=$('#profiles-username'),picker=$('#profiles-account'),question=$('#profiles-question');
  const refresh=$('#profiles-refresh'),remove=$('#profiles-remove'),send=$('#profiles-send');
  const status=$('#profiles-status'),feedback=$('#profiles-feedback'),replyState=$('#profiles-reply-state');
  const labels={posts:'Posts',following:'Following',likes:'Likes',reposts:'Reposts'};
  const bulkRow=document.createElement('p'),bulkLabel=document.createElement('span'),bulkLocal=document.createElement('button'),bulkEnable=document.createElement('button');
  bulkRow.hidden=true;bulkLocal.type=bulkEnable.type='button';bulkLocal.textContent='Use local Quinn instead';bulkEnable.textContent='Enable retained GPU bursts';
  bulkRow.append(bulkLabel,document.createTextNode(' '),bulkLocal,bulkEnable);status.after(bulkRow);
  function renderBulk(mode){
    bulkRow.hidden=!(mode?.enabled||mode?.available||mode?.reason);
    bulkLocal.hidden=!mode?.enabled;bulkEnable.hidden=!mode?.available||!!mode?.enabled;
    const rate=Number.isFinite(mode?.hourlyRate)?' · $'+mode.hourlyRate.toFixed(3)+'/hour compute':'';
    bulkLabel.textContent=mode?.enabled?(mode.remoteReady?'Profile bulk mode: rented GPU.':'Profile bulk mode: preparing queue (resumes at '+mode.threshold+').'):(mode?.available?'Profile analysis: local Quinn. Retained GPU starts only when '+mode.threshold+' are prepared'+rate+'.':mode?.reason||'');
  }
  async function chooseBulk(action){
    bulkLocal.disabled=bulkEnable.disabled=true;
    try{const data=await call(action);renderBulk(data.profileBurst);feedback.textContent=action==='burst-local'?'Profile analysis returned to local Quinn.':'Retained GPU burst selected; it starts when the prepared queue reaches '+data.profileBurst.threshold+'.'}
    catch(e){feedback.textContent=e.reported?e.message:'Could not confirm the change.'}
    finally{bulkLocal.disabled=bulkEnable.disabled=false}
  }
  bulkLocal.onclick=()=>chooseBulk('burst-local');bulkEnable.onclick=()=>chooseBulk('burst-enable');
  const chats=new Map(),threadPicker=$('#profiles-thread'),threadTitle=$('#profiles-thread-title');
  const newThread=$('#profiles-thread-new'),saveThread=$('#profiles-thread-save'),history=$('#profiles-history');
  let active=false,selected='',retained=0,revision=0,saving=false,refreshTimer,replyTimer;
  let selectedRequested=false,pickerEngaged=false,pendingAccounts=null,threadEngaged=false;
  function requestControls(){
    picker.disabled=saving||!Array.from(picker.options).some(o=>o.value);
    remove.disabled=saving||!selected||!selectedRequested;
  }

  async function call(action,fields={}){
    const data=await (await api('/api/memory',{method:'POST',cache:'no-store',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({operation:'tiktok-study',action,...fields})})).json();
    if(data.error)throw Object.assign(new Error(data.error),{reported:true});
    return data;
  }
  function accountChat(handle){
    if(!chats.has(handle))chats.set(handle,{selected:'',threads:[],drafts:new Map(),titleDrafts:new Map(),turns:new Map(),reads:new Map(),error:''});
    return chats.get(handle);
  }
  function canAsk(){
    const q=accountChat(selected);
    send.disabled=!selected||!retained||!question.value.trim()||q.submitting;
    newThread.disabled=!selected||!!q.creating;
    threadPicker.disabled=!selected;
    threadTitle.disabled=!selected||!q.selected;
    saveThread.disabled=!selected||!q.selected||!threadTitle.value.trim()||q.saving;
    requestControls();
  }
  function draftFor(q,id=q.selected){return q.drafts.get(id)||''}
  function renderSources(target,items){
    target.replaceChildren();
    for(const note of items||[]){
      const item=document.createElement('details'),summary=document.createElement('summary'),text=document.createElement('p');
      summary.textContent=(labels[note.section]||'Source')+' · Note '+note.id;
      text.textContent=note.text;item.append(summary,text);target.append(item);
    }
  }
  function renderReply(){
    const q=accountChat(selected),thread=q.turns.get(q.selected),turns=thread?.turns||[];
    const pending=turns.filter(t=>t.status==='pending').length;
    replyState.textContent=q.error||(pending?pending+' question'+(pending===1?'':'s')+' queued or generating…':'');
    const signature=JSON.stringify(turns);
    if(history.dataset.signature!==signature){
      history.replaceChildren();
      for(const t of turns){
        const article=document.createElement('article'),heading=document.createElement('h3'),text=document.createElement('p'),sources=document.createElement('div');
        heading.textContent=t.question;
        text.textContent=t.status==='pending'?'Waiting for Qwen…':t.error||t.answer||'';
        article.append(heading,text,sources);renderSources(sources,t.sources);history.append(article);
      }
      history.dataset.signature=signature;
    }
    // Keep the legacy answer element hidden: discussion history now contains
    // every turn rather than overwriting the preceding answer.
    $('#profiles-reply').hidden=true;
    canAsk();
  }
  async function loadThread(handle,id){
    const q=accountChat(handle);
    if(!active||selected!==handle||q.selected!==id||!id)return;
    clearTimeout(replyTimer);
    const read=(q.reads.get(id)||0)+1;q.reads.set(id,read);
    try{
      const data=await call('thread-detail',{handle,thread:id});
      if(data.handle!==handle||data.thread?.id!==id)throw Error('Mismatched discussion');
      if(q.reads.get(id)!==read)return;
      q.turns.set(id,data.thread);q.error='';
      if(active&&selected===handle&&q.selected===id){
        if(document.activeElement!==threadTitle)threadTitle.value=q.titleDrafts.get(id)??data.thread.title;
        renderReply();
        if(data.thread.turns.some(t=>t.status==='pending'))replyTimer=setTimeout(()=>loadThread(handle,id),1500);
      }
    }catch(e){
      q.error=e.reported?e.message:'Waiting to reconnect to this discussion…';
      if(active&&selected===handle&&q.selected===id){renderReply();replyTimer=setTimeout(()=>loadThread(handle,id),5000)}
    }
  }
  function renderThreadPicker(q){
    if(threadEngaged)return;
    const signature=JSON.stringify(q.threads.map(t=>[t.id,t.title,t.pending]));
    if(threadPicker.dataset.signature!==signature){
      threadPicker.replaceChildren(new Option('New discussion…',''),...q.threads.map(t=>new Option(t.title+(t.pending?' · pending':''),t.id)));
      threadPicker.dataset.signature=signature;
    }
    threadPicker.value=q.selected;
  }
  threadPicker.addEventListener('focus',()=>{threadEngaged=true});
  threadPicker.addEventListener('blur',()=>{
    threadEngaged=false;
    if(selected)renderThreadPicker(accountChat(selected));
  });
  async function loadThreads(handle){
    const q=accountChat(handle);
    try{
      const data=await call('thread-list',{handle});
      if(!active||selected!==handle)return;
      q.threads=data.threads||[];
      if(!q.selected&&q.threads.length&&!q.creating)q.selected=q.threads[0].id;
      renderThreadPicker(q);
      const item=q.threads.find(t=>t.id===q.selected);
      if(document.activeElement!==threadTitle)threadTitle.value=q.titleDrafts.get(q.selected)??item?.title??'';
      question.value=draftFor(q);
      renderReply();
      await loadThread(handle,q.selected);
    }catch(e){
      if(active&&selected===handle){q.error=e.reported?e.message:'Could not load discussions.';renderReply()}
    }
  }
  threadPicker.onchange=()=>{
    threadEngaged=false;
    const q=accountChat(selected);q.drafts.set(q.selected,question.value);
    q.selected=threadPicker.value;q.error='';renderThreadPicker(q);
    threadTitle.value=q.titleDrafts.get(q.selected)??q.threads.find(t=>t.id===q.selected)?.title??'';
    question.value=draftFor(q);renderReply();return loadThread(selected,q.selected);
  };
  async function createDiscussion(handle){
    const q=accountChat(handle);q.creating=true;canAsk();
    try{
      const data=await call('thread-new',{handle});
      if(data.handle!==handle||!data.thread?.id)throw Error('Invalid discussion');
      q.selected=data.thread.id;q.turns.set(q.selected,data.thread);
      return q.selected;
    }finally{q.creating=false}
  }
  newThread.onclick=async()=>{
    const handle=selected,q=accountChat(handle);
    if(!handle||q.creating)return;
    q.drafts.set(q.selected,question.value);
    try{await createDiscussion(handle);if(selected===handle)await loadThreads(handle)}
    catch(e){q.error=e.reported?e.message:'Could not create discussion.';if(selected===handle)renderReply()}
  };
  threadTitle.oninput=()=>{const q=accountChat(selected);if(q.selected)q.titleDrafts.set(q.selected,threadTitle.value);canAsk()};
  saveThread.onclick=async()=>{
    const handle=selected,q=accountChat(handle),id=q.selected,title=threadTitle.value;
    if(saveThread.disabled)return;
    q.saving=true;canAsk();
    try{const data=await call('thread-save',{handle,thread:id,title});q.turns.set(id,data.thread);q.titleDrafts.delete(id);if(selected===handle)await loadThreads(handle)}
    catch(e){q.error=e.reported?e.message:'Could not save discussion title.'}
    finally{q.saving=false;if(selected===handle)renderReply()}
  };
  question.oninput=()=>{if(selected)accountChat(selected).drafts.set(accountChat(selected).selected,question.value);canAsk()};
  $('#profiles-ask').onsubmit=async event=>{
    event.preventDefault();canAsk();if(send.disabled)return;
    const handle=selected,q=accountChat(handle),asked=question.value.trim(),initial=q.selected;
    q.submitting=true;q.error='';canAsk();
    try{
      const id=initial||await createDiscussion(handle);
      // Retry a lost receipt with the same identifier and payload.
      const key=id+'\n'+asked;
      if(!q.requests)q.requests=new Map();
      let ticket=q.requests.get(key);
      if(!ticket){ticket=Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');q.requests.set(key,ticket)}
      const response=await call('ask',{handle,thread:id,question:asked,ticket});
      if(response.handle!==handle||response.thread!==id||response.ticket!==ticket)throw Error('Invalid receipt');
      q.requests.delete(key);
      if(draftFor(q,initial).trim()===asked)q.drafts.set(initial,'');
      if(active&&selected===handle&&q.selected===id){await loadThreads(handle)}
    }catch(e){q.error=e.reported?e.message:'The request could not be confirmed. Your question is still here.'}
    finally{q.submitting=false;if(active&&selected===handle)renderReply()}
  };
  function renderDetail(account){
    const counts=$('#profiles-counts');
    // The profile has its own retained overview. Unchanged refreshes should
    // not replace the user's visible reading/focus anchor.
    const signature=JSON.stringify(Object.keys(labels).map(section=>[account.sections[section].count,account.sections[section].status]));
    if(counts.dataset.signature!==signature){
      counts.replaceChildren(...Object.entries(labels).map(([section,label])=>{
        const data=account.sections[section];
        const cell=document.createElement('div'),name=document.createElement('dt'),value=document.createElement('dd');
        name.textContent=label+' · '+data.count;
        value.textContent=data.status;
        cell.append(name,value);
        return cell;
      }));
      counts.dataset.signature=signature;
    }
    const summary=$('#profiles-summary');
    const overview=account.overview||'Qwen has not written an overview yet.';
    if(summary.textContent!==overview)summary.textContent=overview;
    $('#profiles-detail').hidden=false;
  }
  function select(account){
    const handle=account?.handle||'';
    if(selected!==handle){
      clearTimeout(replyTimer);
      selected=handle;
      selectedRequested=false;
      threadEngaged=false;
      $('#profiles-detail').hidden=true;
      $('#profiles-counts').replaceChildren();
      delete $('#profiles-counts').dataset.signature;
      $('#profiles-summary').textContent='';
      $('#profiles-overview').open=false;
      question.value=handle?draftFor(accountChat(handle)):'';
      threadPicker.replaceChildren(new Option('New discussion…',''));delete threadPicker.dataset.signature;threadTitle.value='';
      renderReply();
    }
    $('#profiles-list').hidden=!handle;
    if(!handle){selectedRequested=false;requestControls();return}
    if(!pickerEngaged)picker.value=handle;
    retained=account.retained;
    selectedRequested=!!account.requested;
    $('#profiles-retention').hidden=!selectedRequested;
    $('#profiles-progress').textContent=account.phase.replaceAll('_',' ').replace(/^./,c=>c.toUpperCase())+' · '+retained+' saved';
    $('#profiles-prompt').textContent='Ask about '+handle;
    $('#profiles-context').textContent=retained?'Qwen uses only this account’s saved observations.':
      'Questions unlock when Sophia saves the first observation.';
    canAsk();
  }
  function showList(accounts,preferred){
    const signature=JSON.stringify(accounts.map(a=>a.handle));
    if(picker.dataset.accounts!==signature){
      if(pickerEngaged){pendingAccounts=accounts;return}
      picker.replaceChildren(...(accounts.length?accounts.map(a=>new Option(a.handle,a.handle)):[new Option('No accounts','')]));
      picker.dataset.accounts=signature;
    }
    pendingAccounts=null;
    for(const handle of chats.keys())if(handle&&!accounts.some(a=>a.handle===handle))chats.delete(handle);
    const found=accounts.find(a=>a.handle===preferred);
    select(found||accounts[0]);
    status.textContent=accounts.length?'':'No accounts yet. Add a username above or wait for a mutual friend.';
  }
  // Keep drafts and selection intact across periodic status reads. A newer
  // selection or edit invalidates both stages of an outstanding refresh.
  async function load(action='list',handle=''){
    if(!active||saving)return;
    clearTimeout(refreshTimer);
    const version=++revision;
    const edit=action==='add'||action==='remove';
    let confirmed=false;
    if(edit){
      saving=username.disabled=$('#profiles-queue').disabled=true;requestControls();
      feedback.textContent=action==='add'?'Adding…':'Removing request…';
    }
    refresh.disabled=true;
    if(!selected)status.textContent='Loading accounts…';
    try{
      if(action!=='detail'){
        const data=await call(action,edit?{handle}:{});
        if(version!==revision)return;
        renderBulk(data.profileBurst);
        const added='@'+handle.replace(/^@/,'').toLowerCase();
        if(action==='add'){
          if(!data.accounts.some(a=>a.handle===added&&a.requested))throw Error('Unconfirmed');
          username.value='';
          feedback.textContent=added+' is on the nightly list.';
        }else if(action==='remove'){
          if(data.accounts.some(a=>a.handle===handle&&a.requested))throw Error('Unconfirmed');
          feedback.textContent='Removed the request for '+handle+'. Saved notes remain.';
        }
        confirmed=true;
        showList(data.accounts,action==='add'?added:selected);
      }
      if(!selected)return;
      const account=await call('detail',{handle:selected});
      if(version!==revision)return;
      if(account.handle!==selected)throw Error('Mismatched profile');
      select(account);
      renderDetail(account);
      await loadThreads(account.handle);
      status.textContent='';
    }catch(e){
      if(version!==revision)return;
      if(edit&&!confirmed){
        feedback.textContent=e.reported?e.message:'Could not confirm the change. Refresh before retrying.';
        status.textContent='';
      }else status.textContent=e.reported?e.message:'Could not refresh profiles. Check the connection and try again.';
    }finally{
      if(edit){saving=username.disabled=$('#profiles-queue').disabled=false;requestControls()}
      if(version===revision){
        refresh.disabled=false;
        if(active)refreshTimer=setTimeout(()=>load(),20000);
      }else if(edit){
        feedback.textContent='Check the refreshed list to confirm the change.';
        if(active)void load();
      }
    }
  }
  picker.addEventListener('focus',()=>{pickerEngaged=true});
  picker.addEventListener('blur',()=>{
    pickerEngaged=false;
    if(pendingAccounts){const accounts=pendingAccounts;showList(accounts,selected);if(active)void load('detail')}
  });
  picker.onchange=()=>{
    pickerEngaged=false;
    feedback.textContent='';
    const handle=picker.value;
    if(pendingAccounts){const accounts=pendingAccounts;showList(accounts,handle)}
    else select({handle,phase:'Loading',retained:0});
    return load('detail');
  };
  refresh.onclick=()=>load();
  $('#profiles-add').onsubmit=event=>{
    event.preventDefault();
    const name=username.value.trim();
    if(!name){feedback.textContent='Enter a TikTok username.';return}
    return load('add',name);
  };
  remove.onclick=()=>{
    const handle=selected;
    if(!handle||!selectedRequested||saving||remove.disabled)return;
    if(!window.confirm('Remove the indexing request for '+handle+'? Unfinished prepared work for this account will be discarded. Saved notes remain.'))return;
    if(selected===handle&&selectedRequested&&!saving)return load('remove',handle);
  };
  return {setActive(value){
    if(active===value)return;
    active=value;
    if(!active){
      revision++;
      clearTimeout(refreshTimer);clearTimeout(replyTimer);
      return;
    }
    if(selected){question.value=draftFor(accountChat(selected));renderReply()}
    return load();
  }};
}

function mountSleep(api){
  const panel=$('#sleep-panel'),input=$('#sleep-start'),save=$('#sleep-save'),feedback=$('#sleep-feedback');
  const onceForm=$('#sleep-once-form'),onceToggle=$('#sleep-once-enabled'),onceFields=$('#sleep-once-fields'),
    onceNight=$('#sleep-once-night'),onceStart=$('#sleep-once-start'),wakeToggle=$('#sleep-once-wake-enabled'),
    onceEnd=$('#sleep-once-end'),startFold=$('#sleep-once-start-fold'),endFold=$('#sleep-once-end-fold'),
    onceSave=$('#sleep-once-save'),onceCancel=$('#sleep-once-cancel'),onceFeedback=$('#sleep-once-feedback');
  let bedtime,editing=false,last,onceEditing=false,onceBusy=false,onceSignature='';
  function nextDate(day){
    const d=new Date(day+'T00:00:00Z');d.setUTCDate(d.getUTCDate()+1);return d.toISOString().slice(0,10);
  }
  function normalWake(day){
    return (last.end<=last.start?nextDate(day):day)+'T'+last.end;
  }
  function initialTimes(day){
    if(!day || !last)return;
    onceStart.value=day+'T'+last.start;
    onceEnd.value=normalWake(day);
    startFold.value=endFold.value='0';
  }
  function onceButtons(){
    onceFields.hidden=!onceToggle.checked;
    onceToggle.disabled=onceBusy;
    for(const field of [onceNight,onceStart,wakeToggle,startFold])field.disabled=onceBusy||!onceToggle.checked;
    onceEnd.disabled=endFold.disabled=onceBusy||!onceToggle.checked||!wakeToggle.checked;
    onceSave.textContent=onceToggle.checked?'Save one night':'Clear one-night override';
    onceSave.disabled=onceBusy||!onceEditing||(!onceToggle.checked && !last?.override)||
      (onceToggle.checked&&(!onceNight.value||!onceStart.value||(wakeToggle.checked&&!onceEnd.value)));
    onceCancel.disabled=onceBusy||!onceEditing;
  }
  function resetOnce(){
    if(!last?.effective)return;
    const committed=last.override;
    onceToggle.checked=!!committed;
    onceNight.value=committed?.night||last.effective.night;
    initialTimes(onceNight.value);
    if(committed){
      onceStart.value=committed.start;onceEnd.value=committed.end;
      startFold.value=String(committed.startFold||0);endFold.value=String(committed.endFold||0);
    }
    wakeToggle.checked=!!committed?.customWake;
    onceEditing=false;onceButtons();
  }
  function changedOnce(){
    onceEditing=true;onceFeedback.textContent='';onceButtons();
  }
  function render(sleep){
    panel.hidden=!sleep;
    if(!sleep)return;
    last=sleep;
    const at=new Date(sleep.nextTransition*1000).toLocaleString('en-US',{
      timeZone:sleep.timezone,month:'short',day:'numeric',hour:'numeric',minute:'2-digit'
    });
    $('#sleep-state').textContent=sleep.studyHold?'Asleep until the current profile study completes':(sleep.asleep?'Asleep until ':'Awake · sleeps at ')+at+' Boise time';
    $('#sleep-hours').textContent=sleep.start+'–'+sleep.end;
    const study=sleep.tiktokStudy;
    const info=[sleep.compute?.summary];
    if(study){
      info.push((sleep.asleep?'TikTok':'Last TikTok study')+' · '+study.phase);
      if(study.friends!=null)info.push(study.friends+' mutuals');
      if(study.section)info.push((study.requested?'requested account':'friend '+study.friend)+' · '+study.section);
      if(study.retained!=null)info.push(study.retained+' retained');
      info.push(study.added+' added this pass');
      if(study.private)info.push(study.private+' private');
      if(study.failures)info.push(study.failures+' pending retry');
      if(study.lastError)info.push(study.lastError);
    }
    $('#sleep-compute').textContent=info.filter(Boolean).join(' · ');
    $('#sleep-effective').textContent=sleep.effective?
      'Effective '+sleep.effective.startLocal.replace('T',' ')+' to '+(sleep.studyHold?'profile study completion':sleep.effective.endLocal.replace('T',' '))+
      ' Boise'+(sleep.effective.override?' (one-night override)':''):'';
    // Polling never replaces active edits or interrupts a native time picker.
    if(!editing && bedtime!==sleep.start)input.value=sleep.start;
    bedtime=sleep.start;
    save.disabled=input.disabled||!input.value||input.value===bedtime;
    onceForm.hidden=!sleep.effective;
    if(sleep.effective){
      const committed=sleep.override;
      $('#sleep-once-status').textContent=committed?
        'Scheduled one night: '+committed.start.replace('T',' ')+' to '+committed.end.replace('T',' ')+
        ' Boise'+(committed.customWake?' (custom wake)':' (usual wake)'):'No one-night override scheduled.';
      const signature=JSON.stringify([committed,sleep.effective.night,sleep.start,sleep.end]);
      if(!onceEditing && signature!==onceSignature){onceSignature=signature;resetOnce();}
      onceButtons();
    }
  }
  input.oninput=()=>{
    editing=input.value!==bedtime;
    save.disabled=!editing||!input.value;
    feedback.textContent='';
  };
  $('#sleep-form').onsubmit=async event=>{
    event.preventDefault();
    if(save.disabled)return;
    save.disabled=input.disabled=true;
    feedback.textContent='Saving…';
    try{
      const response=await api('/api/sleep',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({start:input.value})});
      const sleep=await response.json();
      editing=false;
      render(sleep);
      feedback.textContent='Daily sleep schedule saved.';
    }catch(error){
      feedback.textContent='Could not confirm the daily schedule. Check the time and any one-night interval.';
    }finally{
      input.disabled=false;
      save.disabled=!input.value||input.value===bedtime;
    }
  };
  onceToggle.oninput=changedOnce;
  onceNight.oninput=()=>{initialTimes(onceNight.value);changedOnce();};
  onceStart.oninput=changedOnce;
  wakeToggle.oninput=()=>{
    if(!wakeToggle.checked&&onceNight.value)onceEnd.value=normalWake(onceNight.value);
    changedOnce();
  };
  for(const field of [onceEnd,startFold,endFold])field.oninput=changedOnce;
  onceCancel.onclick=()=>{resetOnce();onceFeedback.textContent='';};
  onceForm.onsubmit=async event=>{
    event.preventDefault();
    if(onceSave.disabled)return;
    const override=onceToggle.checked?{night:onceNight.value,start:onceStart.value,startFold:Number(startFold.value),
      ...(wakeToggle.checked?{end:onceEnd.value,endFold:Number(endFold.value)}:{})}:null;
    onceBusy=true;onceButtons();onceFeedback.textContent='Saving…';
    try{
      const response=await api('/api/sleep',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({override})});
      const sleep=await response.json();
      onceEditing=false;onceSignature='';render(sleep);
      onceFeedback.textContent=override?'One-night schedule saved.':'One-night override cleared.';
    }catch(error){
      onceFeedback.textContent='Could not confirm the override. Check the Boise dates, wake time and neighboring nights.';
    }finally{onceBusy=false;onceButtons();}
  };
  return render;
}
function renderThoughtStreams(brain,paused){
  const root=$('#thought-streams');if(!root)return;
  const threads=Array.isArray(brain.threads)?brain.threads:[];
  root.hidden=!threads.length;root.replaceChildren();
  if(!threads.length)return;
  const heading=document.createElement('h3');heading.textContent='Concurrent thoughts';root.append(heading);
  for(const thread of threads){
    const card=document.createElement('article');card.className='thought-stream';
    const title=document.createElement('strong');title.textContent=(thread.laneId||'Thread '+thread.slot)+(thread.role?' · '+thread.role:'')+' · '+(thread.draining?'Draining':paused?'Paused':thread.status==='thinking'?'Thinking':thread.status==='idle'?'Idle':thread.status)+(thread.depth?' · '+({quick:'Quick',reflect:'Reflective',critical:'Critical',deep:'Deep'}[thread.depth]||thread.depth)+(thread.reasoning===false?' (reasoning off)':''):'');card.append(title);
    const detail=document.createElement('p');detail.textContent=thread.status==='thinking'?(thread.attention||'Considering the world'):(thread.last?.attention||'No thought yet');card.append(detail);
    const resourceKey=thread.resourceKey||thread.slot;const resource=brain.resourceBudget?.active?.[resourceKey]||brain.resourceBudget?.waiting?.[resourceKey];
    if(resource){const r=document.createElement('small');r.textContent=resource.state+(resource.reasoning!==undefined?' · '+resource.reasoning+' reasoning tokens reserved':'');card.append(r);}
    if(thread.status==='thinking'&&thread.started){const elapsed=document.createElement('small');elapsed.textContent=Math.max(0,Math.floor(Date.now()/1000-thread.started))+'s elapsed';card.append(elapsed);}
    if(thread.last){const prior=document.createElement('small');const t=thread.last;prior.textContent=[t.intent||t.attention,t.action,t.result||t.status,t.feedback].filter(Boolean).join(' · ');card.append(prior);}
    root.append(card);
  }
}
function info(){
  if(tab==='sensenova')senseNovaRoom?.renderInstruction(s);
  refreshPortraitPicker();
  $('#time').textContent=stamp(Date.now()/1000);
  renderOwnerControl();
  modelPriority?.render(s.brain?.modelWorkPriority);
  const physicalSelect=$('#physics-device-mode'),physicalStatus=$('#physics-device-status');
  if(physicalSelect&&!physicalSelect.disabled){
    physicalSelect.value=s.physicsDevice?.mode??'automatic';
    const latest=s.physicsDevice?.latest;
    physicalStatus.textContent=physicalSelect.value==='automatic'?'Existing automatic placement':!latest?'Qualified GPU selected; waiting for actual physical candidate':latest.mode==='device-accepted'?'Last qualified GPU candidate accepted':latest.mode==='cpu-fallback'?'Mac/host CPU fallback: '+(latest.reason??'not available'):latest.mode==='candidate-rejected'?'Candidate rejected by original physical checks; previous accepted state retained':'Native numerical candidate pending independent physical acceptance';
  }
  renderSleep(s.sleep);
  $('#action').textContent=s.paused?'Manual control':s.sleep?.asleep?'Asleep':s.action==='style_room'?'Adjusting the room':s.actionId?human(s.action)+(s.target?' · '+s.target:''):s.brain.status==='thinking'?'Thinking':human(s.posture);
  $('#detail').textContent=s.grip?(s.grip.contact?'Holding ':'Reaching for ')+(s.objectNames?.[s.grip.id]||s.grip.id):s.phoneHeld?'Phone in hand':s.ringLight?.mounted?'Phone on ring light':s.objects?.phone?'Phone set down':'Phone on vanity';
  $('#receipt').textContent=s.unread?'Room message · unread':!s.online?'Room chat available · Android offline':'Room chat available · Android connected';
  $('#receipt').classList.toggle('off',!s.online);
  $('#intent').textContent=s.intent;
  renderThoughtStreams(s.brain,s.paused);quinnConfigurationProgress(s.brain?.quinnConfiguration);
  const list=$('#room-info-summary');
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
  const summary={Mind:s.brain.model||(s.brain.status==='off'?'Offline':'Starting'),Inference:s.paused?'Paused · manual control':s.brain.status,Decisions:s.turns,Energy:Math.round(s.energy*100)+'%',Outfit:s.wardrobeItems?.label||s.outfit,Makeup:s.makeup,Posture:s.posture,Closet:s.closetOpen?'Open':'Closed',Rig:rig,Lens:s.rendering?'Live':'Unavailable'};
  for(const [k,v] of Object.entries(summary))row(k,v);
  if(s.portrait){
    row('Hair',s.hair==='HairLoose'?'Loose':'Braid');
    row('Wardrobe',s.wardrobeItems?.label??s.wardrobe?.[s.outfit]??s.outfit);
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
// Messaging, the Android display and notes must still work during a long
// private model download or when WebGL is unavailable on the owner's phone.
let updateTexture,refreshRig;
function sceneStatus(message){
  $('#world-status').hidden=!message;
  $('#world-status').textContent=message;
}
let observing=false;
// A binary record survives arbitrary HTTP chunk boundaries and maps 1:1 to WS.
function livePacket(data){
  const wire=new DataView(data),n=wire.getUint32(4);
  if(wire.getUint32(0)!==data.byteLength-4||n<2||n>4096||data.byteLength>1504104)throw Error('Live framing');
  const meta=JSON.parse(new TextDecoder().decode(new Uint8Array(data,8,n)));
  const bytes=new Uint8Array(data,8+n);
  if(meta.waiting?bytes.length!==0:(!meta.id||bytes[0]!==255||bytes[1]!==216))throw Error('Live payload');
  return {meta,bytes};
}
// The renderer can be loading the private model even when the connection is
// healthy. The small rig uses only live motion, never a private phone texture.
function makeMotionPreview(world,image){
  const canvas=document.createElement('canvas');
  canvas.id='motion-preview';canvas.dataset.lite='1';canvas.hidden=true;
  const renderer=new T.WebGLRenderer({canvas,antialias:false,alpha:false});
  const scene=new T.Scene();
  scene.background=new T.Color(0x35292a);
  const room=buildBedroom(scene,renderer),body=buildBody(scene,{preview:s.silk||!!s.portraitDigest});
  if(s.silk||s.portraitDigest)room.usePrivateWardrobe('Portrait');
  const cam=new T.PerspectiveCamera(43,1,.03,65);
  const eyes=new T.PerspectiveCamera(79,1,.045,40),phone=new T.PerspectiveCamera(83,9/16,.012,35);
  body.eyes.add(eyes);body.phone.add(phone);phone.position.set(-.023,.057,-.008);
  for(const name of ['pointerdown','pointerup','pointermove','pointercancel','lostpointercapture','wheel','contextmenu']){
    canvas['on'+name]=image['on'+name];
  }
  world.prepend(canvas);
  return {canvas,draw(motion,[yaw,pitch,zoom,aspect,panX=0,panY=0]){
    const state={...s,target:undefined,ringPhoneMix:undefined,grip:undefined,lens:undefined,...motion};
    body.update(state,state.clock);room.update(state,state.clock);
    const eye=lens==='eyes',selfie=lens==='phone',follow=lens==='follow';
    const camera=eye?eyes:selfie?phone:cam;
    if(selfie){setLens(phone,body,state);aspect=phone.aspect}
    if(eye)aspect=eyes.aspect;
    if(camera===cam){
      const at=new T.Vector3(0,1.08,-.25);
      if(follow){
        body.eyes.getWorldPosition(at);at.y-=.43;
        const bearing=state.z<-.95?.45:state.x>1.1?.35:state.yaw;
        cam.position.set(Math.sin(bearing),.13,Math.cos(bearing)).multiplyScalar(2.2).add(at);
      }else cam.position.set(-.67,2.88,Math.max(5.95,7.12/aspect));
      const p=new T.Spherical().setFromVector3(cam.position.sub(at));
      p.theta+=yaw;
      p.phi=T.MathUtils.clamp(p.phi-pitch,.012,Math.PI-.012);
      const max=follow?5:11;
      p.radius=T.MathUtils.clamp(Math.min(max,p.radius)/zoom,follow?.52:1.5,max);
      cam.position.setFromSpherical(p).add(at);cam.lookAt(at);
      cam.fov=follow?39:43;cam.aspect=aspect;cam.updateProjectionMatrix();
      observerPan(cam,at,panX,panY,aspect);
    }
    const w=Math.round(384*Math.min(aspect,1)),h=Math.round(384/Math.max(aspect,1));
    if(w!==canvas.width||h!==canvas.height)renderer.setSize(w,h,false);
    const paint=()=>renderer.render(scene,camera);
    if(camera===cam)observerCutaway(room.root,body,camera,paint);else paint();
  }};
}
async function observeRoom(){
  if(source||observing)return;
  observing=true;
  refreshRig=updateTexture=undefined;
  rig=s.silk?'Silk · Mac':'Mac · Live';
  const image=$('#observer'),world=$('#world');
  // Scheduling identity persists across a reload so acknowledged source
  // deliveries can be retired without losing unresolved shutters.
  let viewer;try{viewer=sessionStorage.getItem('room-observer-viewer')}catch{}
  if(!/^[a-f0-9]{32}$/.test(viewer??'')){
    viewer=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
    try{sessionStorage.setItem('room-observer-viewer',viewer)}catch{}
  }
  $('#view').hidden=true;
  const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
  const fingers=new Map();
  let yaw=0,pitch=0,zoom=1,panX=0,panY=0,frame,epoch=0;
  const displayAspect=()=>clamp(world.clientWidth/Math.max(1,world.clientHeight),.45,2.5);
  const requestedPose=()=>[yaw,pitch,zoom,displayAspect(),...(panX||panY?[panX,panY]:[])];
  let shownCaptureSource=null;
  $('#view-capture').onclick=()=>requestViewCapture(lens,{yaw,pitch,zoom,panX,panY,aspect:displayAspect()},shownCaptureSource);
  let generation,texture,revision,deadline,shownAt,after,staleTimer,retainedPose;
  function markRetained(receipt){
    retainedPose=receipt;
    fit.frameGap();
    const age=Math.max(0,Math.round(Date.now()/1000-receipt.poseAt));
    if(heldSleepingPresentation(s,receipt,shownCaptureSource,revision))sceneStatus('Sleeping · accepted pose held');
    else sceneStatus('Last accepted pose · '+age+'s old · '+(receipt.materialPending?'Material pending':'View only'));
  }
  let preview,previewRev,motionTimer,drawJob,motion,failed=false;
  function hideMotion(){
    if(drawJob)cancelAnimationFrame(drawJob);
    drawJob=motion=previewRev=undefined;
    clearTimeout(motionTimer);
    if(preview)preview.canvas.hidden=true;
  }
  const viewHidden=()=>document.hidden||world.hidden;
  function previewMotion(){
    // Motion previews do not carry accepted material provenance; the
    // owner view retains its last source-backed scene instead.
  }
  function clearFrame(invalidate=true){
    shownCaptureSource=null;
    if(invalidate)hideMotion();
    clearTimeout(deadline);
    clearTimeout(staleTimer);
    generation=texture=revision=after=retainedPose=undefined;
    fit.stream(null);
    if(invalidate)epoch++;
    image.hidden=true;
    image.removeAttribute('src');
    if(frame)URL.revokeObjectURL(frame);
    frame=undefined;
  }
  const pendingPhysics=()=>pendingPhysicalWork(s);
  function waiting(){
    if(frame&&shownCaptureSource&&!texture&&movable()&&safe()){
      hideMotion();fit.frameGap();clearTimeout(staleTimer);clearTimeout(deadline);
      markRetained({poseAt:shownCaptureSource.capturedAt,bodyClock:shownCaptureSource.clock,materialPending:pendingPhysics()});
      sceneStatus('Last accepted view · reconnecting to the Mac');
      deadline=setTimeout(expire,1000);return;
    }
    clearFrame();
    sceneStatus(pendingPhysics()?'Physics in progress · Waiting for the first accepted frame':'Connecting to the Mac’s live view…');
  }
  function expire(){
    // Keep only a safe, screen-free room shot. Stop picking immediately.
    // Recheck even when the renderer cannot deliver another JPEG.
    if(frame&&shownCaptureSource&&!texture&&movable()&&safe()){
      hideMotion();fit.frameGap();clearTimeout(staleTimer);
      if(retainedPose)markRetained(retainedPose);
      else sceneStatus(pendingPhysics()?'Last accepted frame · Physics in progress':'Last accepted frame · View only');
      deadline=setTimeout(expire,1000);
      return;
    }
    // The display deadline belongs to the old pixels. A replacement
    // already in flight still belongs to this camera and must be checked.
    clearFrame(false);
    sceneStatus('Waiting for a fresh frame…');
  }
  function safe(){
    return !viewHidden() && revision===s.roomRevision &&
      (!texture || (canShow() && s.handset?.view===texture));
  }
  // A slow JPEG is not a disconnect. Keep the current camera on screen
  // while suspending picking. Never hold it through a privacy change.
  refreshRig=()=>{if((frame&&!safe())||(previewRev&&previewRev!==s.roomRevision))waiting()};
  function gap(id,view,ack){
    if(!frame)return;
    if(!generation||id!==generation||view!==texture||!safe())return waiting();
    if(ack?.presentation)markRetained(ack.presentation);
    if(ack?.current&&after){after=undefined;return}
    fit.frameGap();
    const age=performance.now()-shownAt;
    if(!retainedPose&&age>4000)sceneStatus(ack?.stillFor?'Last frame · Waiting for Mac':'Updating…');
    // A current still lease extends display only. An old frame cannot be picked.
    if(ack&&!texture&&movable()&&Number.isFinite(ack.stillFor)){
      clearTimeout(deadline);
      const lease=Math.min(15000,ack.stillFor,90000-age);
      if(lease<=0)return expire();
      deadline=setTimeout(expire,lease);
    }else if(ack&&!texture&&movable()&&age<20000){
      clearTimeout(deadline);
      deadline=setTimeout(expire,Math.min(8000,20000-age));
    }
  }
  waiting();
  for(const b of document.querySelectorAll('[data-view]'))b.onclick=()=>{
    if(lens!==b.dataset.view)clearFrame();
    lens=b.dataset.view;
    yaw=pitch=panX=panY=0;zoom=1;fingers.clear();
    for(const t of document.querySelectorAll('[data-view]'))t.classList.toggle('selected',b===t);
    waiting();
  };
  const movable=()=>lens==='room'||lens==='follow';
  function distance(){
    const [a,b]=fingers.values();
    return Math.max(1,Math.hypot(a.x-b.x,a.y-b.y));
  }
  function midpoint(){
    const [a,b]=fingers.values();return {x:(a.x+b.x)/2,y:(a.y+b.y)/2};
  }
  // Image and motion canvases are routinely hidden/replaced by the live
  // transport. Keep pointer custody and all CSS-pixel math on the stable
  // viewport, never the transient image (whose dimensions can become zero).
  function size(){
    const {width,height}=world.getBoundingClientRect();
    return {width,height,valid:Number.isFinite(width)&&Number.isFinite(height)&&width>1&&height>1};
  }
  function pan(dx,dy,{width,height}){
    panX=clamp(panX-dx/width,-4,4);
    panY=clamp(panY+dy/height,-4,4);
  }
  image.onpointerdown=e=>{
    if(!movable()||fingers.size>=2)return;
    e.preventDefault?.();
    world.setPointerCapture(e.pointerId);
    fingers.set(e.pointerId,{x:e.clientX,y:e.clientY,pan:e.button===1||e.button===2||e.shiftKey});
  };
  image.oncontextmenu=e=>{if(movable())e.preventDefault()};
  world.addEventListener('pointermove',e=>{
    const last=fingers.get(e.pointerId);
    if(!last)return;
    const viewport=size();
    const before=fingers.size===2?distance():0,center=before?midpoint():null;
    fingers.set(e.pointerId,{...last,x:e.clientX,y:e.clientY});
    if(!viewport.valid)return;
    if(before){
      const after=midpoint();
      zoom=clamp(zoom*distance()/before,.4,3);
      pan(after.x-center.x,after.y-center.y,viewport);
    }else if(last.pan||e.shiftKey)pan(e.clientX-last.x,e.clientY-last.y,viewport);
    else ({yaw,pitch}=observerOrbitDrag(yaw,pitch,e.clientX-last.x,e.clientY-last.y,
      viewport.width,viewport.height,lens,clamp(viewport.width/viewport.height,.45,2.5)));
  });
  for(const event of ['pointerup','pointercancel','lostpointercapture'])
    world.addEventListener(event,e=>fingers.delete(e.pointerId));
  image.onwheel=e=>{
    if(!movable())return;
    e.preventDefault();
    zoom=clamp(zoom*Math.exp(-e.deltaY*.001),.4,3);
  };
  world.addEventListener('roomvisibility',()=>{
    fingers.clear();
    if(world.hidden)clearFrame();else waiting();
  });
  document.addEventListener('visibilitychange',()=>{
    fingers.clear();
    if(viewHidden())clearFrame();else waiting();
  });
  function present(next,decoded,id,view,requestedRevision,pose,cursor,accepted=undefined,captureSource=null){
    if(!captureSource){URL.revokeObjectURL(next);if(!shownCaptureSource)sceneStatus('Waiting for a capture-ready accepted scene…');return;}
    hideMotion();
    const old=frame;
    frame=next;
    generation=id;texture=view;revision=requestedRevision;shownAt=performance.now();
    // The same JPEG can gain a durable archive without changing its pixels.
    after=captureSource.archiving?undefined:cursor;
    clearTimeout(staleTimer);
    staleTimer=setTimeout(()=>{
      if(!safe())return waiting();
      if(retainedPose)markRetained(retainedPose);
      else{fit.frameGap();sceneStatus('Last frame · Waiting for Mac')}
    },4000);
    clearTimeout(deadline);
    deadline=setTimeout(expire,8000);
    image.src=frame;image.hidden=false;
    shownCaptureSource=captureSource;
    retainedPose=accepted===undefined?s.presentationViews?.[id]:accepted;
    if(captureSource.archiving){
      fit.frameGap();sceneStatus('Accepted pose · Saving capture source');
    }else if(retainedPose)markRetained(retainedPose);
    else{
      fit.stream(id,pose,decoded.naturalWidth/decoded.naturalHeight,requestedPose);
      sceneStatus('');
    }
    if(old)URL.revokeObjectURL(old);
  }
  const controls=()=>({viewer,lens,yaw,pitch,zoom,aspect:displayAspect(),...(panX||panY?{panX,panY}:{}),...(shownCaptureSource?{captureAck:shownCaptureSource.id,capturePending:[...new Set([...captureQueue.values()].map(v=>v.spec.sourceId).filter(Boolean))]}:{})});
  // The owner shutter is always available. Use the source-bearing
  // observer stream for this view; decoded AVC/WebRTC frames currently
  // do not identify their exact accepted scene and cannot safely replace it.
  // Resident eye/phone streams and native sensor timing remain independent.
  let cooldown=0,socketRetry=0;
  const signedRelay=key==='signed-in-site';
  async function connected(useWS){
    const abort=new AbortController();
    let ws,ended=false,ready=false,timer,last,changing=false,pending,decoding=false;
    let finish;
    const closed=new Promise(resolve=>{finish=resolve});
    function stop(){
      if(ended)return;
      ended=true;pending=null;clearTimeout(timer);
      abort.abort();if(ws)ws.close();finish();
    }
    function activity(ms){
      clearTimeout(timer);timer=setTimeout(stop,ms);
    }
    async function drain(){
      if(decoding)return;
      decoding=true;
      try{
        while(!ended&&pending){
          const {meta,bytes}=pending;pending=null;
          const ticket=epoch;
          let next;
          try{
            next=URL.createObjectURL(new Blob([bytes],{type:'image/jpeg'}));
            const decoded=new Image();decoded.src=next;
            await decoded.decode();
            if(ended||viewHidden()||epoch!==ticket||meta.lens!==lens||meta.revision!==s.roomRevision)continue;
            if(meta.view&&(!canShow()||meta.view!==s.handset?.view))continue;
            present(next,decoded,meta.id,meta.view,meta.revision,meta.pose,undefined,meta.presentation??null,meta.captureSource??null);
            next=undefined;
          }finally{if(next)URL.revokeObjectURL(next)}
        }
      }catch{stop()}
      finally{decoding=false}
    }
    function receive(data){
      if(ended)return;
      try{
        const packet=livePacket(data),m=packet.meta;
        ready=true;activity(6500);
        if(ws&&ws.readyState===1)ws.send(JSON.stringify({ack:m.seq}));
        if(viewHidden()||m.lens!==lens||m.revision!==s.roomRevision)return;
        if(m.waiting){
          if(!m.id){pending=null;if(frame)waiting()}
          else if(!m.current||m.presentation)gap(m.id,m.view,m);
          if(m.motion)previewMotion(m);
          return;
        }
        pending=packet;
        void drain();
      }catch{stop()}
    }
    function changed(){
      if(ended||changing||!ready)return;
      const c=controls(),encoded=JSON.stringify(c);
      if(last===encoded)return;
      last=encoded;
      if(ws){
        if(ws.readyState===1)ws.send(JSON.stringify({controls:c}));
      }else{
        changing=true;
        api('/api/observer',{method:'POST',signal:abort.signal,headers:{'Content-Type':'application/json'},
          body:JSON.stringify({...c,waitForFrame:true,control:true})}).then(r=>r.json())
          .catch(stop).finally(()=>{changing=false});
      }
    }
    // The relay coalesces WebSocket commands. HTTP has a single in-flight
    // control, so neither transport needs an extra 180 ms input delay.
    const interval=setInterval(changed,useWS?60:33);
    document.addEventListener('visibilitychange',stop);
    world.addEventListener('roomvisibility',stop);
    try{
      activity(signedRelay?2200:6500);
      if(useWS){
        ws=new WebSocket('wss://'+location.host+'/api/live');
        ws.binaryType='arraybuffer';
        ws.onopen=()=>{
          const c=controls();last=JSON.stringify(c);
          ws.send(JSON.stringify({auth:'Bearer '+key,controls:c}));
        };
        ws.onmessage=e=>receive(e.data);
        ws.onerror=ws.onclose=stop;
      }else{
        const c=controls();last=JSON.stringify(c);
        const r=await api('/api/observer',{method:'POST',signal:abort.signal,
          headers:{'Content-Type':'application/json'},body:JSON.stringify({...c,waitForFrame:true,stream:true,...(signedRelay?{window:13}:{})})});
        if(!r.headers.get('Content-Type')?.startsWith('application/x-room-stream')){
          await r.body?.cancel();return false;
        }
        readLive(r.body.getReader(),receive).then(stop,stop);
      }
      await closed;
      return ready;
    }catch(e){
      if(/^HTTP 40[13]$/.test(e.message))waiting();
      return false;
    }finally{
      world.removeEventListener('roomvisibility',stop);
      clearInterval(interval);document.removeEventListener('visibilitychange',stop);stop();
      if(texture||previewRev||drawJob)waiting();
      else if(frame)fit.frameGap();
    }
  }
  // While the pointer is moving, an upload for the previous angle can
  // arrive first. Keep its actual camera metadata and displayed shutter
  // source. As soon as controls settle, request the precise final angle.
  let previousCamera;
  // Keep one request in flight. Switching cameras discards late frames.
  while(true){
    if(viewHidden()){await wait(300);continue}
    // Signed HTTP carries current capture acknowledgements and pan controls.
    // Use a short stream only after showing a real first frame. A gateway
    // that buffers or rejects it returns to the single-envelope path.
    if(signedRelay&&frame&&shownCaptureSource&&performance.now()>=cooldown){
      if(await connected(false)){await wait(30);continue}
      cooldown=performance.now()+30000;
      if(viewHidden())continue;
    }
    if(!signedRelay&&typeof WebSocket!=='undefined'&&location.protocol==='https:'&&performance.now()>=cooldown){
      const useWS=performance.now()>=socketRetry;
      if(await connected(useWS)){await wait(120);continue}
      if(viewHidden())continue;
      if(useWS){socketRetry=performance.now()+30000;continue}
      cooldown=performance.now()+15000;
    }
    const ticket=epoch,start=performance.now(),requestedRevision=s.roomRevision;
    const aspect=displayAspect(),framed=key==='signed-in-site';
    const camera=JSON.stringify(requestedPose());
    const steering=movable()&&previousCamera!==undefined&&camera!==previousCamera;
    previousCamera=camera;
    let next;
    try{
      const r=await api('/api/observer',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({...controls(),after,aspect,waitForFrame:true,exactPose:!steering,...(framed?{frameEnvelope:true}:{})})});
      if(ticket!==epoch)continue;
      // Signed reverse HTTP proxies may omit custom response headers.
      // The binary record binds actual accepted metadata and pixels together.
      const wire=framed?livePacket(await r.arrayBuffer()):null;
      const meta=wire?.meta,id=wire?meta.id:r.headers.get('X-Observer'),view=wire?meta.view||'':r.headers.get('X-View')||'';
      if(wire&&(meta.lens!==lens||meta.revision!==requestedRevision))continue;
      if(wire?!meta.waiting:r.headers.get('Content-Type')?.startsWith('image/jpeg')){
        const blob=wire?new Blob([wire.bytes],{type:'image/jpeg'}):await r.blob();
        next=URL.createObjectURL(blob);
        const decoded=new Image();decoded.src=next;
        await decoded.decode();
        // A cursor is optional. A viewer without Web Crypto still works.
        let cursor;
        if(!view&&crypto.subtle&&blob.arrayBuffer){
          const digest=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer());
          cursor=id+'.'+Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('');
        }
        if(ticket!==epoch)continue;
        if(!id||requestedRevision!==s.roomRevision||viewHidden()){
          waiting();continue;
        }
        if(view&&(!canShow()||s.handset?.view!==view)){
          if(frame&&!texture)gap(id,'');
          else waiting();
          continue;
        }
        const header=wire?null:r.headers.get('X-Accepted-Presentation'),receipt=header?JSON.parse(header):null;
        present(next,decoded,id,view,requestedRevision,wire?meta.pose:r.headers.get('X-Observer-Pose'),cursor,
          wire?meta.presentation??null:receipt?.poseAt!=null?receipt:null,wire?meta.captureSource??null:receipt?.captureSource??null);
        next=undefined;
      }else{
        const ack=wire?meta:await r.json();
        if(ack.waiting&&ticket===epoch)gap(id,view,ack);
      }
    }catch(error){
      if(ticket===epoch){
        if(frame&&!texture&&!/^HTTP 40[13]$/.test(error.message))gap(generation,texture);
        else{clearFrame();sceneStatus('Reconnecting to the Mac’s live view…')}
      }
      await wait(650);
    }finally{if(next)URL.revokeObjectURL(next)}
    // waitForFrame already long-polls unchanged views. Count network and
    // JPEG decode time toward the camera interval.
    await wait(Math.max(0,1000/30-(performance.now()-start)));
  }
}
let screenDisplay,screenPackage,cancelOwnerContact,settleOwnerContact,screenTimer;
let pushedAt=0,lastCapture=0,screenDeadline=0,screenUnpaired=false,screenSource='',lastScreenPaint=-Infinity,phonePoll;
const canShow=()=>s.screen&&!s.handset?.sensitive;
const phoneVisible=()=>!source&&tab==='display'&&!document.hidden;
const protectedPhone=h=>h?.captureState==='locked'||(h?.sensitive&&h.blocked!=='unavailable');
function clearScreen(){
  clearTimeout(screenTimer);
  cancelOwnerContact?.();
  if(screenUrl)URL.revokeObjectURL(screenUrl);
  screenUrl=screenView=screenDisplay=screenPackage=undefined;
  screenUnpaired=false;screenSource='';lastCapture=0;screenDeadline=0;lastScreenPaint=-Infinity;
  if(!source){
    $('#screen').hidden=true;$('#screen').removeAttribute('src');$('#disconnected').hidden=false;
    $('#screen-stale').hidden=true;
  }
  updateTexture?.(null);
}
// Retain public pixels in the owner's panel only. Dropping the action identity
// keeps a stale image out of gesture admission, shortcuts and 3D observation.
function staleScreen(reason='Waiting for Android'){
  if(source)return clearScreen();
  if(!screenUrl)return;
  const wasLive=!!screenView||screenUnpaired;
  clearTimeout(screenTimer);
  screenPackage=screenView=undefined;screenUnpaired=false;
  updateTexture?.(null);
  const img=$('#screen'),label=$('#screen-stale');
  img.classList.add('stale');if(!ownerRawAvailable())img.classList.remove('interactive');
  img.alt='Last Android screen';
  label.textContent='Stale frame · '+reason;label.hidden=false;
  if(wasLive)refreshPhone();
}
function displaySize(meta){
  const {width,height,rotation}=meta;
  if(width>0&&height>0)return {width,height,...(Number.isInteger(rotation)?{rotation}:{})};
}
function changedDisplay(a,b){
  return a&&b&&(a.width!==b.width||a.height!==b.height||
    (a.rotation!=null&&b.rotation!=null&&a.rotation!==b.rotation));
}
function ownerPacket(data){
  const wire=new DataView(data),n=wire.getUint32(4);
  if(wire.getUint32(0)!==data.byteLength-4||n<2||n>4096||data.byteLength>4504104||8+n>data.byteLength)throw Error('Invalid Android display packet');
  const meta=JSON.parse(new TextDecoder().decode(new Uint8Array(data,8,n)));
  if(meta.android!==true||!Number.isFinite(meta.at))throw Error('Invalid Android display metadata');
  const bytes=new Uint8Array(data,8+n);
  if(bytes.length){
    if(!Number.isFinite(meta.capturedAt)||!Number.isFinite(meta.validFor)||
       (meta.unpaired!==true&&!/^[a-f0-9]{64}$/.test(meta.view||''))||
       !((bytes[0]===137&&bytes[1]===80)||(bytes[0]===255&&bytes[1]===216)))throw Error('Invalid current Android pixels');
    if(meta.unpaired===true&&(meta.view!=null||!['physical-scrcpy','physical-screencap'].includes(meta.source)))throw Error('Invalid independent Android display');
  }
  return {meta,bytes};
}
function protectedAfter(meta){
  const h=s?.handset;
  return protectedPhone(h)&&((h?.capturedAt||0)>=(meta.capturedAt||0)||((s.snapshotAt||0)>=meta.at&&!h?.capturedAt));
}
function showScreen(img,url,meta,arrival){
  let {view,at,capturedAt}=meta;
  if(!source){
    const independent=meta.unpaired===true,kind=independent?meta.source:'paired';
    // Never mistake a Room state poll for the capture clock. Reject only
    // demonstrably newer protection, old packet order, or old source pixels.
    if(at<pushedAt||protectedAfter(meta)||(kind===screenSource&&capturedAt<lastCapture))return;
    const size=displaySize(meta);
    if(size&&Math.abs(size.width*img.naturalHeight-size.height*img.naturalWidth)>Math.max(size.width,size.height))
      return staleScreen('Display resizing');
    const transit=meta.android?Math.max(0,(s.snapshotAt??at)-at):0;
    const deadline=arrival+1000*(meta.validFor-transit);
    if(kind===screenSource&&capturedAt===lastCapture)screenDeadline=Math.min(screenDeadline||deadline,deadline);
    else screenDeadline=deadline;
    if(performance.now()>=screenDeadline)return staleScreen();
    clearTimeout(screenTimer);
    screenTimer=setTimeout(()=>staleScreen(),screenDeadline-performance.now());
    if(changedDisplay(size,screenDisplay))cancelOwnerContact?.();
    screenDisplay=size;screenSource=kind;screenUnpaired=independent;
    screenPackage=independent?meta.foregroundHint:meta.package;
    lastCapture=capturedAt;pushedAt=at;lastScreenPaint=performance.now();
    const h=s.handset;
    // Independent display has no native target identity. A paired packet
    // can authorize controls only against the same/current measured view.
    if(independent)view=undefined;
    else if(h&&view&&((h.capturedAt||0)<=capturedAt||h.view===view)){
      Object.assign(h,{view,videoItem:meta.videoItem,busy:meta.busy,package:meta.package,
        capturedAt,screenAt:capturedAt,frameSequence:meta.frameSequence,sensitive:false,
        blocked:'',captureState:meta.captureState,width:meta.width,height:meta.height});
      s.screen=true;
    }else if(h&&h.view!==view)view=undefined;
    const panel=$('#screen'),label=$('#screen-stale');
    panel.src=url;panel.hidden=false;
    panel.alt=independent?'Live Android display; controls not paired':'Live Android screen';
    panel.classList.remove('stale');$('#disconnected').hidden=true;
    label.textContent=independent?'Live display · waiting for controls':'';
    label.hidden=!independent;
  }
  if(screenUrl)URL.revokeObjectURL(screenUrl);
  screenUrl=url;screenView=view;
  if(!source)refreshPhone();
  updateTexture?.(!screenUnpaired&&canShow()&&(!s.handset||s.handset.view===view)?img:null);
}
async function phoneStream(websocket){
  const abort=new AbortController();
  let socket,timer,finish,closed=false,received=false,decoding=false,queued,serial=0;
  let incomingDisplay=screenDisplay;
  const ended=new Promise(resolve=>{finish=resolve});
  function stop(){
    if(closed)return;
    closed=true;clearInterval(timer);abort.abort();socket?.close();finish();
    if(phoneVisible()&&received&&screenView)staleScreen('Reconnecting');
  }
  let expires=performance.now()+4000;
  timer=setInterval(()=>{if(!phoneVisible()||performance.now()>expires)stop();
    else if(performance.now()-lastScreenPaint>1000||performance.now()>=screenDeadline)pollPhoneScreen();},150);
  async function paint(){
    decoding=true;
    while(!closed&&queued){
      const {bytes,number,meta,arrival}=queued;queued=null;
      const u=URL.createObjectURL(new Blob([bytes],{type:bytes[0]===255?'image/jpeg':'image/png'}));
      try{
        const img=new Image();img.src=u;await img.decode();
        if(!closed&&number===serial&&phoneVisible())showScreen(img,u,meta,arrival);
      }catch{
        // One damaged image does not invalidate the transport or the next packet.
        if(!closed&&number===serial)staleScreen('Waiting for a readable frame');
      }
      finally{if(u!==screenUrl)URL.revokeObjectURL(u)}
    }
    decoding=false;
  }
  function receive(data){
    if(closed)return;
    try{
      const {meta,bytes}=ownerPacket(data);
      received=true;expires=performance.now()+4000;
      if(meta.at<pushedAt)return;
      if(meta.stale||meta.sensitive||(!meta.view&&meta.unpaired!==true)){
        serial++;queued=null;pushedAt=meta.at;
        if(protectedPhone(meta)||protectedAfter(meta))clearScreen();
        else if(meta.stale||performance.now()>=screenDeadline)staleScreen(meta.captureState==='transition'?'Switching windows':undefined);
        else if(screenView){screenView=undefined;updateTexture?.(null);refreshPhone();}
        return;
      }
      if(!bytes.length||meta.waiting)return; // Heartbeats never renew capture age.
      const size=displaySize(meta);
      if(changedDisplay(size,incomingDisplay)){
        serial++;cancelOwnerContact?.();staleScreen('Display resizing');
      }
      incomingDisplay=size;
      queued={bytes,number:serial,meta,arrival:performance.now()};
      if(!decoding)paint();
    }catch{stop()}
  }
  try{
    if(websocket){
      socket=new WebSocket('wss://'+location.host+'/api/live');
      socket.binaryType='arraybuffer';
      socket.onopen=()=>socket.send(JSON.stringify({auth:'Bearer '+key,controls:{android:true}}));
      socket.onmessage=e=>receive(e.data);
      socket.onerror=socket.onclose=stop;
    }else{
      const r=await api('/api/observer',{method:'POST',signal:abort.signal,
        headers:{'Content-Type':'application/json'},body:JSON.stringify({android:true,stream:true})});
      if(!r.headers.get('Content-Type')?.startsWith('application/x-room-stream'))throw Error();
      readLive(r.body.getReader(),receive,4504104).then(stop,stop);
    }
    await ended;
  }catch{}finally{stop()}
  return received;
}
async function pollPhoneScreen(){
  if(phonePoll)return phonePoll;
  phonePoll=(async()=>{
    let u;
    try{
      const arrival=performance.now();
      if(!source&&phoneVisible()){
        // Signed owner relays may strip all custom response headers and
        // prolonged streams can carry only heartbeats. One bounded body
        // identifies the actual pixels and native capture/target custody.
        if(!phoneVisible())return;
        const r=await api('/api/observer',{method:'POST',cache:'no-store',signal:AbortSignal.timeout?.(4000),
          headers:{'Content-Type':'application/json'},body:JSON.stringify({android:true,snapshot:true})});
        const {meta,bytes}=ownerPacket(await r.arrayBuffer()),received=performance.now();
        if(meta.at<pushedAt||!phoneVisible())return;
        if(protectedPhone(meta)||protectedAfter(meta)){pushedAt=meta.at;clearScreen();return;}
        if(!bytes.length||meta.stale||meta.waiting){
          if(meta.stale||performance.now()>=screenDeadline)staleScreen();
          else if(screenView&&!meta.view){screenView=undefined;updateTexture?.(null);refreshPhone();}
          return;
        }
        u=URL.createObjectURL(new Blob([bytes],{type:bytes[0]===255?'image/jpeg':'image/png'}));
        const img=new Image();img.src=u;await img.decode();if(phoneVisible())showScreen(img,u,meta,received);
        return;
      }
      // Renderer/model input retains original exact paired view check;
      // independent owner-only pixels never enter resident observations.
      const at=s.snapshotAt,view=s.handset?.view;
      const r=await api('/api/screen.png',{cache:'no-store',signal:AbortSignal.timeout?.(4000)}),id=r.headers.get('X-View')||view;
      const value=name=>r.headers.has(name)?Number(r.headers.get(name)):undefined;
      const meta={view:id,at,capturedAt:value('X-Captured-At'),validFor:value('X-Android-Valid-For'),
        width:value('X-Display-Width'),height:value('X-Display-Height'),rotation:value('X-Rotation')};
      u=URL.createObjectURL(await r.blob());
      const img=new Image();img.src=u;await img.decode();
      if(canShow()&&(!s.handset||id===s.handset.view))showScreen(img,u,{...meta,package:s.handset?.package},arrival);
    }catch(e){
      if(protectedPhone(s.handset)||(e.blocked&&e.blocked!=='unavailable')||/^HTTP 40[13]$/.test(e.message))clearScreen();
      else if(source||/^HTTP 404$/.test(e.message)||performance.now()>=screenDeadline)staleScreen('Reconnecting');
    }
    finally{if(u&&u!==screenUrl)URL.revokeObjectURL(u)}
  })();
  try{return await phonePoll}finally{phonePoll=null}
}
async function screen(){
  let retry=0,retryWS=0;
  while(true){
    // The signed relay's socket speaks camera controls, not Android.
    // Its short snapshot response carries both pixels and display metadata.
    if(phoneVisible()&&key==='signed-in-site'){
      const began=performance.now();
      await pollPhoneScreen();
      await wait(Math.max(10,125-(performance.now()-began)));
      continue;
    }
    if(phoneVisible()&&performance.now()>=retry){
      if(typeof WebSocket!=='undefined'&&location.protocol==='https:'&&performance.now()>=retryWS){
        if(await phoneStream(true))continue;
        retryWS=performance.now()+30000;
      }
      if(!phoneVisible())continue;
      if(await phoneStream(false))continue;
      retry=performance.now()+20000;
    }
    if(phoneVisible()||(canShow()&&(!observing||source)))await pollPhoneScreen();
    await wait(phoneVisible()?250:(!source&&observing?120:900));
  }
}
function refreshTextiles(force=false){
  const panel=$('#workshop');if(!panel?.open)return;
  const stock=s?.textiles,select=$('#tx-inspect');
  if(!stock){$('#tx-detail').textContent='No materials supplied yet.';return;}
  const entries=[...stock.pieces,...stock.tools,...stock.seams],ids=entries.map(m=>m.id+(m.article?'*':'')).join(',');
  if(select.dataset.ids!==ids){
    const old=select.value;
    select.replaceChildren(...entries.map(m=>new Option(m.id+(m.article?' · wardrobe':''),m.id)));
    if(entries.some(m=>m.id===old))select.value=old;select.dataset.ids=ids;
  }
  const m=entries.find(m=>m.id===select.value);if(!m)return;
  const fit=$('#tx-fit');fit.disabled=!m.material;
  $('#tx-change').disabled=!m.material;
  if(force||fit.dataset.piece!==m.id){
    $('#tx-replacement').value=m.material?.name||'';
    fit.dataset.piece=m.id;
    for(const key of ['width','length','depth'])$('#tx-fit-'+key).value=m.fit?.[key]??1;
    $('#tx-scale').value=m.fit?.scale??1;$('#tx-anchor').checked=m.fit?.anchoring!==false;
  }
  const xyz=p=>p?.map(x=>x.toFixed(3)).join(', ')||'awaiting measurement';
  const seams=stock.seams.filter(t=>[t.a.id,t.b.id].includes(m.id));
  const article=Object.values(s.constructedWardrobe||{}).find(a=>a.pieces.includes(m.id));
  $('#tx-detail').textContent=m.material?
    [m.material.name+' · '+m.material.color+' · '+m.material.pattern,
     m.p?m.faces.length+' triangles · '+(1000*m.mass).toFixed(2)+' g · '+seams.length+' joins':'Awaiting renderer',
     'Parent '+(m.parent||'original stock')+' · '+(m.anchor?.joint||'free'),
     'Peak stretch '+(100*(m.tension||0)).toFixed(1)+'% · contact '+(Object.keys(m.contacts||{}).join(', ')||'none'),
     ...(article?[(article.worn?'Wearing ':'Wardrobe ')+article.pieces.join(' + ')+' · '+(article.massKg*1000).toFixed(2)+' g']:[]),
     'First vertex (m) '+xyz(m.p?.[0])].join('\n'):
    m.a?[m.kind+' · '+m.a.id+' to '+m.b.id,'UV (m) '+xyz(m.a.uv)+' to '+xyz(m.b.uv),'Extension '+(1000*(m.strain||0)).toFixed(2)+' mm'].join('\n'):
    [m.kind+' · XYZ (m) '+xyz(m.p),'Thread '+m.thread.toFixed(3)+' m',m.reading==null?'':'Tape '+(m.reading*100).toFixed(1)+' cm'].join('\n');
  $('#tx-log').textContent=[stock.pieces.length+' pieces · '+stock.seams.length+' joins',
    ...Object.entries(stock.holds).map(([k,r])=>k+' holding '+r.id),
    ...stock.events.slice(-6).reverse().map(e=>e.kind+' '+(e.id||'')+' '+(e.pieces||[]).join(', '))].join('\n');
}
async function supplyTextiles(fitting){
  const button=$(fitting?'#tx-fit':'#tx-add'),status=$('#tx-status');
  const data=fitting?{kind:'fit',id:$('#tx-inspect').value,scale:+$('#tx-scale').value,
    width:+$('#tx-fit-width').value,length:+$('#tx-fit-length').value,depth:+$('#tx-fit-depth').value,anchoring:$('#tx-anchor').checked}:
    {kind:$('#tx-kind').value,quantity:+$('#tx-count').value,material:$('#tx-mat').value,
     pattern:$('#tx-pattern').value,color:$('#tx-color').value,threadColor:$('#tx-color').value,width:$('#tx-width').value/100,length:$('#tx-length').value/100};
  button.disabled=true;status.textContent='Saving…';
  try{
    await api('/api/textiles',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
    status.textContent=fitting?'Piece settings saved.':'Supplies added to the room.';
  }catch(error){status.textContent='Could not save. Check dimensions and any motion in progress. '+error.message;}
  finally{button.disabled=false;}
}
if(!source&&$('#workshop')){
  $('#tx-kind').onchange=()=>{
    const bedding=$('#tx-kind').value==='bedding';
    if(bedding||$('#tx-width').value==='150'&&$('#tx-length').value==='190'){
      $('#tx-width').value=bedding?150:42;$('#tx-length').value=bedding?190:32;
    }
  };
  $('#tx-replacement').replaceChildren(...Array.from($('#tx-mat').options,o=>o.cloneNode(true)));
  $('#tx-change').onclick=async()=>{
    const id=$('#tx-inspect').value,material=$('#tx-replacement').value;
    const status=$('#tx-status'),button=$('#tx-change');
    if(!id||!material){status.textContent='Select a fabric and a piece.';return;}
    button.disabled=true;status.textContent='Changing fabric…';
    try{
      await api('/api/textiles',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({kind:'material',id,material})});
      status.textContent='Changed '+id+' to '+material+'.';
    }catch(error){status.textContent='Could not change fabric. '+error.message;}
    finally{button.disabled=false;}
  };
  $('#tx-add').onclick=()=>supplyTextiles(false);$('#tx-fit').onclick=()=>supplyTextiles(true);
  $('#workshop').ontoggle=()=>refreshTextiles();$('#tx-inspect').onchange=()=>refreshTextiles(true);
}
async function nextState(){
  const previousHandset=s?.handset,stateRequestAt=performance.now();
  s=await (await api('/api/state')).json();
  if(!source){
    if(!controlChange?.requesting&&stateRequestAt>=ownerPauseAckAt){
      if(s.ownerControlReturning)controlChange={requesting:false,returning:true};
      else if(controlChange?.returning){controlChange=null;ownerPauseAck=null}
    }
    else if(ownerPauseAck!==null&&stateRequestAt>=ownerPauseAckAt&&!controlChange?.requesting)ownerPauseAck=null;
    renderOwnerControl();
  }
  if(source){
    if(!canShow()||(s.handset&&screenView!==s.handset.view))clearScreen();
  }else if(!(s.snapshotAt<pushedAt)){
    if(previousHandset?.rawTouch&&(!ownerPaused()||!s.handset?.rawTouch||protectedPhone(s.handset)||
       previousHandset.bridgeInstance!==s.handset.bridgeInstance||
       changedDisplay(displaySize(s.handset),screenDisplay)))cancelOwnerContact?.();
    if(protectedPhone(s.handset)&&((s.handset?.capturedAt||0)>=lastCapture||!s.handset?.capturedAt)){
      pushedAt=s.snapshotAt||pushedAt;clearScreen();
    }else if(performance.now()>=screenDeadline)staleScreen();
    else if(!canShow()||screenView!==s.handset?.view){
      // A state poll may withdraw input authority without invalidating real
      // current owner display pixels from the independent source.
      // A raw down owns its contact through the resulting UI transition.
      // Withdraw authority for a new press. Retain cancellation on lock,
      // control release, device change, resize and hidden displays.
      if(screenView){
        screenView=undefined;
        if(!ownerPaused()||!s.handset?.rawTouch||protectedPhone(s.handset)||
           changedDisplay(displaySize(s.handset),screenDisplay))cancelOwnerContact?.();
      }
      updateTexture?.(null);
    }
  }
}
async function watchOwner(){
  let lastUI=-1e4;
  while(true){
    const start=performance.now();
    try{
      await nextState();
      fit.refresh();refreshTextiles();
      refreshRig?.();
      refreshPhone();
      if(start-lastUI>(observing?1500:650)){
        info();lastUI=start;
      }
    }catch(e){
      fit.finish();
      if(e.message==='HTTP 401'){
        clearScreen();
        localStorage.removeItem('paired');sessionStorage.removeItem(role);location.reload();return;
      }
      $('#action').textContent='Reconnecting';$('#detail').textContent='Last known view';
      console.warn(e);await wait(1250);
    }
    const active=s.actionId&&!['sleep','wait'].includes(s.action);
    await wait(Math.max(5,(observing?(active?300:850):active?55:300)-(performance.now()-start)));
  }
}
// Only couple a camera frame to Android if the display is facing the
// camera and large enough to see. Otherwise actually render the dark glass
// before encoding, so a screen update cannot invalidate the entire room.
function observerDisplay(screen,glass,camera,w,h,view,paint){
  function readable(){
    if(!view||!screen.material.map)return false;
    for(let a=screen;a;a=a.parent)if(!a.visible)return false;
    camera.updateWorldMatrix(true,false);
    const {width,height}=screen.geometry.parameters;
    const project=(x,y)=>screen.localToWorld(new T.Vector3(x*width,y*height,0)).project(camera);
    const p=project(-.5,-.5),q=project(.5,-.5),r=project(-.5,.5),t=project(.5,.5);
    const pts=[p,q,r,t];
    if(pts.some(v=>!(v.z>=-1&&v.z<=1)))return false;
    for(const axis of ['x','y']){
      if(pts.every(v=>v[axis]<-1)||pts.every(v=>v[axis]>1))return false;
    }
    // Signed projected pixel area also excludes the back of the handset.
    return ((t.x-p.x)*(r.y-q.y)-(t.y-p.y)*(r.x-q.x))*w*h/8>=40*80;
  }
  const original=screen.material;
  const live=readable();
  try{
    if(!live)screen.material=glass;
    paint();
    return live?view:'';
  }finally{screen.material=original}
}
// Pan in the camera image plane. A viewport-height gesture moves one
// viewport height at the current distance/FOV, including after pinch zoom.
function observerPan(camera,target,panX=0,panY=0,aspect=camera.aspect){
  if(!panX&&!panY)return;
  camera.updateWorldMatrix(true,false);
  const height=2*camera.position.distanceTo(target)*Math.tan(T.MathUtils.degToRad(camera.fov/2));
  const right=new T.Vector3().setFromMatrixColumn(camera.matrixWorld,0);
  const up=new T.Vector3().setFromMatrixColumn(camera.matrixWorld,1);
  const offset=right.multiplyScalar(panX*height*aspect).addScaledVector(up,panY*height);
  camera.position.add(offset);target.add(offset);camera.lookAt(target);
  camera.updateWorldMatrix(true,false);
}
async function mount(){
  // The display owns its own portrait load. Start it before the authority
  // loads the model so first paint is not gated on two serial loads.
  const output=source&&!presentation?publisher({resident:!!localSession,localSession,report:presentationReport}):null;
  if(localSession)output?.start();
  const canvas=$('#view');
  if(source&&!presentation)canvas.dataset.lite='1';
  if(presentation){
    canvas.dataset.presentation='1';
    canvas.addEventListener('webglcontextlost',reloadScene,{once:true});
  }
  const renderer=new T.WebGLRenderer({canvas,antialias:!source||!!presentation,alpha:false,preserveDrawingBuffer:!!source&&!presentation});
  // Keep the renderer's preview in one colour buffer. Captures still use
  // the high quality pass. The media studio uses its own unmodified scene.
  const scene=new T.Scene();scene.background=new T.Color(0x35292a);
  const room=buildBedroom(scene,renderer,{observerShadows:true}),body=buildBody(scene,{nativeContact,capture:!!localDisplay});
  const cam=new T.PerspectiveCamera(43,1,.03,65),eye=new T.PerspectiveCamera(79,1,.045,40),phone=new T.PerspectiveCamera(83,9/16,.012,35);
  body.eyes.add(eye);
  body.phone.add(phone);phone.position.set(-.023,.057,-.008);
  // Align the field of view with the hardware lens, never the observer's orbit.
  const orbit=new OrbitControls(cam,canvas);
  orbit.target.set(0,1.08,-.25);orbit.minDistance=1.5;orbit.maxDistance=11;
  orbit.minPolarAngle=.012;orbit.maxPolarAngle=Math.PI-.012;orbit.enableDamping=true;
  orbit.enablePan=true;orbit.touches.TWO=T.TOUCH.DOLLY_PAN;
  // The close observer camera has independent framing. Neither zooming nor
  // following the animated head can change the resident's vision or lens.
  const close=new T.PerspectiveCamera(39,1,.025,40);
  const follow=new OrbitControls(close,canvas);
  follow.enabled=false;follow.enablePan=true;follow.touches.TWO=T.TOUCH.DOLLY_PAN;
  follow.minDistance=.52;follow.maxDistance=5;
  follow.maxPolarAngle=Math.PI-.012;follow.minPolarAngle=.012;
  let centerFollow=true,wasPerforming=false,followAnchor=null;
  function track(){
    const at=body.eyes.getWorldPosition(new T.Vector3());
    const performing=!!s.motionTrack||s.action==='dance'||s.action==='pose';
    if(performing!==wasPerforming)centerFollow=true;
    wasPerforming=performing;
    const distance=close.position.distanceTo(follow.target);
    at.y-=centerFollow?(performing ? .59 : .25):Math.min(.61,.2*distance);
    if(s.motionTrack)at.set(s.x,.89+(s.platform||0),s.z);
    if(centerFollow){
      // Stay inside the wall at the full-length mirror and avoid the
      // cabinet when looking toward the far wall.
      const bearing=s.z<-.95 ? .45 : s.x>1.1 ? .35 : s.yaw;
      const radius=performing ? 3.25 : 1.46;
      close.position.copy(at).addScaledVector(new T.Vector3(Math.sin(bearing),.13,Math.cos(bearing)),radius);
      followAnchor=at.clone();follow.target.copy(at);centerFollow=false;
    }else{
      const delta=at.clone().sub(followAnchor).multiplyScalar(.28);
      close.position.add(delta);follow.target.add(delta);followAnchor.add(delta);
    }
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
  const glass=new T.MeshBasicMaterial({color:0x101116,toneMapped:false});
  const tex=new T.Texture();tex.colorSpace=T.SRGBColorSpace;tex.minFilter=T.LinearFilter;
  updateTexture=img=>{
    const mat=body.screen.material;
    if(!img&&!mat.map)return;
    tex.image=img;
    if(img)tex.needsUpdate=true;
    mat.map=img?tex:null;
    mat.color.set(img?0xffffff:0x101116);
    mat.needsUpdate=true;
  };
  let portrait=null,paintPortrait;
  async function loadPortrait(){
    const fingerprint=s.portraitDigest;
    if(!fingerprint)return;
    if(!source)sceneStatus(s.silk?'Loading Silk…':'Loading Portrait…');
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
      // The strand atlas is an optional fine pass over the solved hair.
      // Keep the actual moving hair surface, skeleton, face and clothing.
      await body.loadPortrait(gltf,pack.slice(m,p),source&&!presentation?{...kit,surfaceFibres:null}:kit,{cooperative:!!source});
      paintPortrait=kit.portraitRenderer?.(renderer);
      room.usePrivateWardrobe('Portrait');
      if(source)prepareObserverMaterials(body.root,renderer,cam,scene);
      portrait=fingerprint;
    }finally{URL.revokeObjectURL(script)}
  }
  let outfit='',busy=false;
  async function dress(){
    const chosen=renderedOutfit(s);
    if(s.portraitDigest!==undefined&&s.portraitDigest!==portrait){
      reloadScene();return false;
    }
    if(portrait){
      rig=(s.silk?'Silk':'Portrait')+' · '+chosen;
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
  let drawn,clothUntil=0,acceptedPoseAt=0,acceptedPoseClock=0;
  let retainedBodyDependency=null;
  // Scope a rejected body's dependency key using exactly the admitted
  // body geometry and current local room-island checkpoints. These are
  // the same swept contact bounds used by the actual scene solver.
  function scopedIdleKey(state,refresh=false){
    const ordinary=retainedIdleMaterialKey(state);if(!ordinary)return null;
    const q=state._wardrobeCheckpoint,owner=JSON.stringify([state.roomRevision,state.physicalEpoch,q.sha256,q.frameClock]);
    if(refresh&&retainedBodyDependency?.owner!==owner&&drawn&&!body.writing&&
       acceptedPoseClock===q.frameClock&&drawn.clock===q.frameClock&&drawn.roomRevision===state.roomRevision&&drawn.physicalEpoch===state.physicalEpoch){
      try{
        const bounds=body.retainedContactBounds();
        if(bounds)retainedBodyDependency={owner,bounds};
      }catch{return ordinary;}
    }
    if(retainedBodyDependency?.owner!==owner||room.writing)return ordinary;
    const valid=b=>b&&!b.isEmpty()&&[...b.min.toArray(),...b.max.toArray()].every(Number.isFinite);
    const disjoint=boxes=>boxes.every(b=>valid(b)&&retainedBodyDependency.bounds.every(a=>!a.intersectsBox(b)));
    const meshBounds=m=>islandBounds([m]).union(sweptBounds(m,CATCH_UP));
    let quiltIndependent,workshopIndependent;
    try{
    const quilt=room.quiltPhysics.sheet?.mesh,shop=room.textiles.shop;
    if(!state.quiltSurface&&!quilt)quiltIndependent=true;
    else if(quilt&&state.quiltSurface?.seq===room.quiltPhysics.sequence)quiltIndependent=disjoint([meshBounds(quilt)]);
    if(!state.textiles&&!shop)workshopIndependent=true;
    else if(shop&&state.textiles?.epoch===shop.epoch&&state.textiles?.seq===shop.seq){
      const tools=shop.tools??[];
      if(tools.every(t=>t.p?.every(Number.isFinite)&&t.size?.every(Number.isFinite)))
        workshopIndependent=disjoint([...shop.meshes.map(meshBounds),...tools.map(t=>islandBounds([], [t], CATCH_UP))]);
    }
    return retainedIdleMaterialKey(state,{quiltIndependent,workshopIndependent});
    }catch{return ordinary;}
  }
  let retainedCapture=null;
  function acceptedCameraBases(state){
    scene.updateMatrixWorld(true);eye.updateWorldMatrix(true,false);phone.updateWorldMatrix(true,false);
    const at=body.eyes.getWorldPosition(new T.Vector3()),eyePosition=at.toArray();
    const performing=!!state.motionTrack||state.action==='dance'||state.action==='pose';
    at.y-=performing?.59:.25;
    if(state.motionTrack)at.set(state.x,.89+(state.platform||0),state.z);
    const bearing=state.z<-.95?.45:state.x>1.1?.35:state.yaw,radius=performing?3.25:1.46;
    const position=at.clone().addScaledVector(new T.Vector3(Math.sin(bearing),.13,Math.cos(bearing)),radius);
    const matrix=c=>({matrix:c.matrixWorld.toArray(),fov:c.fov,near:c.near,far:c.far});
    const orbitBase=(camera,control)=>({fov:camera.fov,near:camera.near,far:camera.far,minDistance:control.minDistance,
      maxDistance:control.maxDistance,minPolar:control.minPolarAngle,maxPolar:control.maxPolarAngle});
    return {eyePosition,eyes:matrix(eye),phone:matrix(phone),
      room:{...orbitBase(cam,orbit),target:[0,1.08,-.25]},
      follow:{...orbitBase(close,follow),target:at.toArray(),position:position.toArray()}};
  }
  let committedReplay=null;
  // A source-backed shutter may use an accepted wardrobe patch until its
  // archive upload has been durably acknowledged. Never imply that an
  // in-flight source is released by a newer physical checkpoint.
  const wardrobeArchivePins=new Map();
  let ordinaryArchiveTask=null,archiveSequence=0,retainedSourceOrder=0;
  async function uploadAcceptedSource(doc,localSession,timing={}){
    const started=performance.now();
    const stream=new Blob([JSON.stringify(doc)]).stream().pipeThrough(new CompressionStream('gzip'));
    const bodyBytes=await new Response(stream).blob();timing.encodeMs=performance.now()-started;
    const pins=[...(typeof output==='undefined'?[]:output.sourcePins()),typeof activeCameras==='undefined'?null:activeCameras.get('eyes')?.sourceId,
      ...wardrobeArchivePins.keys()].filter(Boolean);
    const ack=performance.now();
    const receipt=await api('/api/capture-source',{method:'PUT',headers:localSession?{'X-Presentation-Session':localSession,'X-Eye-Source-Pins':JSON.stringify([...new Set(pins)])}:{},body:bodyBytes,signal:AbortSignal.timeout(180000)}).then(r=>r.json());
    timing.ackMs=performance.now()-ack;
    if(receipt.id!==doc.requestId||receipt.clock!==doc.state.clock||receipt.roomRevision!==doc.state.roomRevision)throw Error('Accepted source receipt changed');
    return receipt;
  }
  // The producer may advance another ordinary accepted body while one
  // exact, undisplayed source archives. Explicit exposures never enter
  // this coalesced ordinary slot and retain their own immutable custody.
  async function retainAcceptedCapture(state,recovered=false,boundary=null,background=false){
    if(!source||presentation||!state.portraitDigest||drawn!==state||s!==state||
       acceptedPoseClock!==state.clock||!acceptedPoseAt)return null;
    const quiltSeq=state.silk?(recovered?(state.quiltSurface?.seq??null):room.quiltPhysics.sequence):null;
    const shopSeq=recovered?(state.textiles?.seq??null):(room.textiles.shop?.seq??null);
    if(boundary){
      if(room.acceptedCaptureBoundary!==boundary||!boundary.checkpoint)return null;
      const q=boundary.checkpoint.quilt,shop=boundary.checkpoint.workshop?.state;
      if(state.silk&&(q?.seq??state.quiltSurface?.seq)!==quiltSeq)return null;
      if((shop?.seq??state.textiles?.seq??null)!==shopSeq)return null;
    }
    const replayStep=!boundary&&!recovered&&committedReplay===state&&state.physicalRecoveryPending===true&&
      !state.physicalRecoveryReconstructed&&Number.isFinite(state.physicalRecoveryStep)&&state.physicalRecoveryStep>0&&
      wardrobeCache?.durable&&wardrobeCache.frameClock===state.clock&&wardrobeCache.revision===state.roomRevision;
    const key=JSON.stringify([state.roomRevision,state.physicalEpoch,state.clock,state.portraitDigest,state.outfit,
      state.wardrobeFitScales,quiltSeq,shopSeq,recovered,!!boundary,!!replayStep]);
    if(retainedCapture?.key===key)return retainedCapture.receipt;
    if(background&&ordinaryArchiveTask)return null;
    const archiveOrdinal=++archiveSequence;
    if(recovered){
      const proof=body.wardrobeRecovery();
      // A restored full durable checkpoint is an accepted past scene,
      // not the current unaccepted proposal. Require its exact readback.
      if(!state.physicalRecoveryRestored||!proof?.material?.checked||
         proof.checkpointDigest!==state.wardrobeCheckpointDigest||proof.frameClock!==state.clock)return null;
    }else if(!boundary&&!replayStep&&(state.physicalRecoveryPending||state.physicalRecoveryReconstructed))return null;
    const sourceStart=performance.now();let privateRoom,wardrobeArchivePin,reserveAttempt;
    try{
      const captureState={...state};
      if(recovered||boundary||replayStep){delete captureState.physicalRecoveryPending;delete captureState.physicalRecoveryReconstructed;delete captureState.physicalRecoveryRestored;}
      const id=crypto.randomUUID().replaceAll('-',''),cameraBases=acceptedCameraBases(captureState);
      const focus=Math.max(phone.near,phone.getWorldPosition(new T.Vector3()).distanceTo(new T.Vector3(...cameraBases.eyePosition)));
      if(recovered){
        // Cold presentation may have only the durable quilt raster. Build
        // a detached private room from exact persisted Float64 endpoints,
        // as the accepted-capture studio does. Never initialize the live
        // material solver merely to obtain a photograph.
        privateRoom=buildBedroom(new T.Scene(),{shadowMap:{},domElement:{dataset:{}}},{legacy:!state.objects,
          inventory:state.roomInventoryVersion==='college-v1'});
        privateRoom.usePrivateWardrobe('Portrait');privateRoom.prepareCapture(captureState);
        if(captureState.silk)privateRoom.quiltPhysics.initCapture(captureState);
        privateRoom.textiles.update(captureState,null,false,captureState.clock);
        if(captureState.silk&&privateRoom.quiltPhysics.sequence!==quiltSeq)throw Error('Durable quilt source identity changed');
        if(captureState.textiles&&privateRoom.textiles.shop?.seq!==shopSeq)throw Error('Durable workshop source identity changed');
      }else{
        if(captureState.silk)captureState.quiltSurface=boundary?(boundary.checkpoint.quilt??state.quiltSurface):room.quiltPhysics.presentation();
        if(captureState.textiles)captureState.textiles=boundary?(boundary.checkpoint.workshop?.state??state.textiles):room.textiles.presentAccepted();
      }
      const compact=wardrobeCache?.interactive;
      const ref=!recovered&&wardrobeCache?.durable&&compact&&wardrobeCache.frameClock===captureState.clock&&wardrobeCache.revision===captureState.roomRevision?
        {sha256:wardrobeCache.sha256,anchorDigest:compact.anchorDigest,patchDigest:compact.patchDigest,patternSignature:wardrobeCache.patternSignature}:null;
      if(!completedCaptureBoundary(privateRoom??room,body,boundary))return null;
      if(ref){wardrobeArchivePin=id;wardrobeArchivePins.set(id,{anchor:ref.anchorDigest,patch:ref.patchDigest});}
      const capturedAt=boundary?Date.now()/1000:acceptedPoseAt;
      const archive={id,clock:state.clock,capturedAt,archiving:true};
      const view={quiltSurface:captureState.quiltSurface,textiles:captureState.textiles,
        poseAt:acceptedPoseAt||capturedAt,poseClock:state.clock,pending:!!(recovered||boundary||replayStep),captureSource:archive};
      const publicationIdentity=JSON.stringify([state.roomRevision,state.portraitDigest,renderedOutfit(state),state.hair,state.observer?.id]);
      // A detached unpublished pose is an actual copy of this accepted
      // boundary, not a later renderer sample. It is submitted only after
      // the archival receipt exists. If no independent destination is
      // available, preserve the original synchronous publication path.
      const frozen=background&&localSession&&ref&&!recovered&&!boundary&&!replayStep?
        output.freezePose(body,state,publicationIdentity,true,room.textiles.shop,view):null;
      // Publish the already completed geometry before serializing the much
      // larger physical archive. The display process can follow a moving
      // camera even while the solver thread is encoding or waiting on disk.
      // The owner may connect during the first archive write. Give the
      // independent camera that first pose even without a viewer at sample time.
      if(!frozen&&localSession&&state.portraitDigest&&(state.observer||!retainedCapture)){
        try{
          output.publish(body,state,publicationIdentity,true,undefined,view);
        }catch(e){output.stop();console.warn(e)}
      }
      const snapshot=freezeScene({body,room:privateRoom??room,state:captureState,camera:phone,requestId:id,frame:0,wardrobeReference:ref,
        lens:'phone',focus,capturedAt,acceptedCaptureBoundary:boundary});
      const doc=await snapshot;doc.cameraBases=cameraBases;
      doc.eyeBoundary={poseAt:acceptedPoseAt||doc.capturedAt,recovered,materialPending:!!(recovered||boundary||replayStep)};
      privateRoom?.dispose();privateRoom=null;
      if(frozen){
        const proof={id,clock:captureState.clock,capturedAt:doc.capturedAt,portraitDigest:captureState.portraitDigest,
          roomRevision:captureState.roomRevision,physicalEpoch:captureState.physicalEpoch,quiltSeq,shopSeq,cameraBases,
          wardrobeReference:ref};
        const reserveStart=performance.now(),timing={sourceId:id,clock:proof.clock,freezeMs:reserveStart-sourceStart};
        // Bind this exact accepted marker and its immutable patch while it
        // is still current. No heavy archive or pose image is sent yet.
        reserveAttempt=id;
        const reservation=await api('/api/capture-source',{method:'PUT',headers:{'Content-Type':'application/json','X-Presentation-Session':localSession,'X-Capture-Stage':'reserve'},
          body:JSON.stringify(proof)}).then(r=>r.json());
        timing.reserveMs=performance.now()-reserveStart;
        if((reservation.status==='reserved'&&(reservation.id!==id||reservation.clock!==proof.clock))||
           (reservation.status==='ready'&&(reservation.source?.id!==id||reservation.source?.clock!==proof.clock))||
           !['reserved','ready'].includes(reservation.status))throw Error('Accepted source reservation changed');
        const jobPin=wardrobeArchivePin;wardrobeArchivePin=null;reserveAttempt=null;
        const task=Promise.resolve().then(async()=>{
          let receipt;
          try{
            receipt=reservation.status==='ready'?reservation.source:await uploadAcceptedSource(doc,localSession,timing);
          }catch(error){
            // A lost upload response is ambiguous. Cancel releases only an
            // undisplayed reservation; a ready exact source wins instead.
            try{
              const result=await api('/api/capture-source',{method:'PUT',headers:{'Content-Type':'application/json','X-Presentation-Session':localSession,'X-Capture-Stage':'cancel'},
                body:JSON.stringify({id})}).then(r=>r.json());
              if(result.status==='ready'&&result.source?.id===id&&result.source?.clock===proof.clock)receipt=result.source;
            }catch(e){console.warn('Accepted source reservation status unavailable',e.message);}
            if(!receipt)console.warn('Accepted ordinary source unavailable',error.message);
          }
          if(!receipt){metrics.sourceArchive={...timing,status:'unavailable',totalMs:performance.now()-sourceStart};return;}
          // A newer explicit source or physical epoch may have arrived
          // while this ordinary archive was uploading. Never substitute a
          // later body for this packet or overwrite a more recent display.
          if(s.roomRevision===receipt.roomRevision&&s.physicalEpoch===proof.physicalEpoch&&s.portraitDigest===receipt.portraitDigest){
            if(archiveOrdinal>=retainedSourceOrder){
              retainedCapture={key,receipt};retainedSourceOrder=archiveOrdinal;
              try{output.publishFrozen(frozen,receipt);}catch(error){console.warn('Accepted detached pose publication failed',error.message);}
            }
          }
          metrics.sourceArchive={...timing,status:'ready',totalMs:performance.now()-sourceStart};
        }).catch(e=>console.warn('Ordinary accepted source task failed',e.message)).finally(()=>{
          if(jobPin)wardrobeArchivePins.delete(jobPin);
          if(ordinaryArchiveTask===task)ordinaryArchiveTask=null;
        });
        ordinaryArchiveTask=task;
        return null;
      }
      const receipt=await uploadAcceptedSource(doc,localSession);
      retainedCapture={key,receipt};retainedSourceOrder=archiveOrdinal;return receipt;
    }catch(error){
      if(reserveAttempt&&localSession){
        // If reservation acknowledgement was lost, the source was never
        // published. Retire only its exact undisplayed reservation. Ready
        // source custody is never removed by this cancellation.
        try{await api('/api/capture-source',{method:'PUT',headers:{'Content-Type':'application/json','X-Presentation-Session':localSession,'X-Capture-Stage':'cancel'},body:JSON.stringify({id:reserveAttempt})});}
        catch(e){console.warn('Accepted source reservation status unavailable',e.message);}
      }
      console.warn('Accepted capture source unavailable',error.message);return null;
    }
    finally{if(wardrobeArchivePin)wardrobeArchivePins.delete(wardrobeArchivePin);privateRoom?.dispose();if(frameTiming){frameTiming.sourceMs=(frameTiming.sourceMs??0)+performance.now()-sourceStart;frameTiming.sources=(frameTiming.sources??0)+1;}}
  }
  function captureSourceFor(state,material=null){
    const r=retainedCapture?.receipt;
    const q=material?material.quiltSurface?.seq??null:(state.physicalRecoveryReconstructed?state.quiltSurface?.seq??null:state.silk?room.quiltPhysics.sequence:null);
    const t=material?material.textiles?.seq??null:(state.physicalRecoveryReconstructed?state.textiles?.seq??null:room.textiles.shop?.seq??null);
    return r&&r.clock===state.clock&&r.roomRevision===state.roomRevision&&r.portraitDigest===state.portraitDigest&&
      r.quiltSeq===q&&r.shopSeq===t?r:null;
  }

  const physicalRecovery=new PhysicalRecovery();
  const byteDigest=async bytes=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');
  const wardrobeDigest=blob=>byteDigest(new TextEncoder().encode(blob));
  let wardrobeCache=null,wardrobeLastAck=null,wardrobeRestoreTiming=null,wardrobeAnchor=null,wardrobeBase=null;
  async function packWardrobe(blob){
    const z=new Uint8Array(await new Response(new Blob([blob]).stream().pipeThrough(new CompressionStream('gzip'))).arrayBuffer());
    let packed='';for(let i=0;i<z.length;i+=8192)packed+=String.fromCharCode(...z.subarray(i,i+8192));
    return {packed:btoa(packed),size:z.length};
  }
  async function wardrobeState(state,quiltSeq,shopSeq){
    const frame=body.wardrobeCheckpointFrame(),revision=body.wardrobeCheckpointRevision();
    if(!frame||revision===undefined||!state.outfitPatternVersion)return null;
    const key=JSON.stringify([state.roomRevision,state.physicalEpoch,state.actionId,frame.clock,revision]);
    if(wardrobeCache?.key!==key){
      const started=performance.now(),material=body.interactiveWardrobeCheckpoint();if(!material)return null;
      const anchor=material.interactiveAnchor;delete material.interactiveAnchor;
      // Local CPU full binary currently wins measured total custody cost.
      // A host may explicitly choose tested delta transport when its
      // actual transfer/retention measurements justify compression.
      const useDelta=state.execution?.checkpointTransport==='delta/1';
      const previousBase=useDelta&&anchor&&wardrobeAnchor?.blob===anchor&&wardrobeBase?.anchorDigest===wardrobeAnchor.digest?wardrobeBase:null;
      const encoded=anchor?(useDelta?encodePhysicalDelta(material,previousBase):{blob:encodePhysicalBinary(material),delta:false}):null,binary=encoded?.blob??null;
      const blob=binary?null:JSON.stringify(encodePhysicalValue(material)),captureMs=performance.now()-started,packStart=performance.now();
      const part=binary?{size:binary.size}:await packWardrobe(blob);
      if(anchor&&wardrobeAnchor?.blob!==anchor){
        const fresh=await packWardrobe(anchor);wardrobeAnchor={blob:anchor,digest:await wardrobeDigest(anchor),...fresh,durable:false};wardrobeBase=null;
      }
      const packMs=performance.now()-packStart,digestStart=performance.now(),binaryBytes=binary&&useDelta&&!encoded.delta?await binary.arrayBuffer():null,assigned=!!binary&&!binaryBytes,pd=assigned?null:binary?await byteDigest(binaryBytes):await wardrobeDigest(blob);
      const sha256=assigned?null:anchor?await wardrobeDigest(wardrobeAnchor.digest+':'+pd):pd;
      const interactive=anchor?{anchorDigest:wardrobeAnchor.digest,patchDigest:pd,patchEncoding:assigned?'binary/2':'binary/1',...(encoded.delta?{baseDigest:encoded.baseDigest}:{}),...(!wardrobeAnchor.durable?{anchorPacked:wardrobeAnchor.packed}:{})}:null;
      if(frameTiming)frameTiming.wardrobeEncodeMs=(frameTiming.wardrobeEncodeMs??0)+performance.now()-started;
      wardrobeCache={key,sha256,packed:part.packed,binary,fullBytes:binaryBytes,interactive,frameClock:frame.clock,revision:state.roomRevision,patternSignature:material.pattern.signature,durable:false,timing:{captureMs,packMs,digestMs:performance.now()-digestStart,rawBytes:(binary?.size??blob.length)+(interactive?.anchorPacked?anchor.length:0),packedBytes:part.size+(interactive?.anchorPacked?wardrobeAnchor.size:0)}};
    }
    return {identity:{revision:state.roomRevision,actionId:state.actionId||'',portraitDigest:state.portraitDigest,
      outfit:state.outfit,patternVersion:state.outfitPatternVersion,fit:state.wardrobeFitScales??null,
      root:[state.x,state.z,state.yaw,state.posture],quiltSeq:quiltSeq??null,shopSeq:shopSeq??null},frame,
      blob:null,sha256:wardrobeCache.sha256,...(!wardrobeCache.durable?(wardrobeCache.interactive?{interactive:wardrobeCache.interactive}:{packed:wardrobeCache.packed}):{})};
  }
  async function saveWardrobe(packet){
    // Its exact checkpoint member is already compressed and will be
    // stored directly. Room-only metadata is small and never re-compressed.
    const start=performance.now(),clientTiming={...((packet.wardrobeState?.packed||packet.wardrobeState?.interactive)?wardrobeCache?.timing:{}),...(wardrobeRestoreTiming??{}),...(wardrobeLastAck?{previousAckMs:wardrobeLastAck.ms}:{})};
    const metadata=JSON.stringify({...packet,clientTiming});
    let payload=metadata,contentType='application/json';
    const assigned=packet.wardrobeState?.interactive?.patchEncoding==='binary/2';
    if(assigned||packet.wardrobeState?.interactive?.patchEncoding==='binary/1'){
      if(!wardrobeCache?.binary||wardrobeCache.sha256!==packet.wardrobeState.sha256||wardrobeCache.frameClock!==packet.wardrobeState.frame.clock||wardrobeCache.revision!==packet.wardrobeState.identity.revision)throw Error('Missing exact binary wardrobe owner');
      const meta=new TextEncoder().encode(metadata),header=new Uint8Array(4);new DataView(header.buffer).setUint32(0,meta.length,true);
      payload=new Blob([header,meta,wardrobeCache.binary]);contentType='application/vnd.biomerte.wardrobe-binary';
    }
    const handoff=source&&!presentation&&localSession?{'X-Presentation-Session':localSession,
      'X-Wardrobe-Source-Pins':JSON.stringify([...wardrobeArchivePins.values()])}:{};
    const receipt=await api('/api/wardrobe-checkpoint',{method:'PUT',headers:{'Content-Type':contentType,...handoff},body:payload}).then(r=>r.json());
    wardrobeLastAck={ms:performance.now()-start};if(frameTiming){frameTiming.wardrobeMs=(frameTiming.wardrobeMs??0)+wardrobeLastAck.ms;frameTiming.wardrobeCommits=(frameTiming.wardrobeCommits??0)+1;}wardrobeRestoreTiming=null;metrics.wardrobeCheckpointTiming={...clientTiming,ackMs:wardrobeLastAck.ms,server:receipt?.timing};
    let assignedMatch=false;
    if(assigned&&receipt?.accepted&&typeof receipt.patchDigest==='string'&&/^[0-9a-f]{64}$/.test(receipt.patchDigest)&&
       wardrobeCache?.sha256===null&&wardrobeCache.frameClock===packet.wardrobeState.frame.clock){
      assignedMatch=await wardrobeDigest(packet.wardrobeState.interactive.anchorDigest+':'+receipt.patchDigest)===receipt.sha256;
      if(assignedMatch){wardrobeCache.sha256=receipt.sha256;wardrobeCache.interactive={...wardrobeCache.interactive,patchDigest:receipt.patchDigest,patchEncoding:'binary/1'};}
    }
    const ok=receipt?.accepted&&(assigned?assignedMatch:(!packet.wardrobeState||receipt.sha256===packet.wardrobeState.sha256));
    if(ok&&packet.wardrobeState&&wardrobeCache?.sha256===receipt.sha256){
      wardrobeCache.durable=true;
      if(wardrobeCache.interactive&&wardrobeAnchor?.digest===wardrobeCache.interactive.anchorDigest){
        wardrobeAnchor.durable=true;
        // Only the actual accepted complete packet becomes a base. Every
        // subsequent delta is independent of other intermediate packets.
        if(wardrobeCache.fullBytes)wardrobeBase={...physicalDeltaBase(wardrobeCache.interactive.patchDigest,wardrobeCache.fullBytes),anchorDigest:wardrobeAnchor.digest};
      }
      if(wardrobeCache.frameClock===packet.wardrobeState.frame.clock&&wardrobeCache.revision===packet.wardrobeState.identity.revision){
        // Only after matching durable ownership: archive/shutter references
        // use these digests, not a second copy of the uploaded packet.
        wardrobeCache.binary=null;wardrobeCache.packed=null;wardrobeCache.fullBytes=null;
        if(wardrobeCache.interactive){
          delete wardrobeCache.interactive.anchorPacked;
          if(wardrobeAnchor?.digest===wardrobeCache.interactive.anchorDigest&&wardrobeAnchor.durable)wardrobeAnchor.packed=null;
        }
      }
    }
    return ok;
  }
  function checkpointBytes(text){
    if(typeof Uint8Array.fromBase64==='function')return Uint8Array.fromBase64(text);
    const raw=atob(text),bytes=new Uint8Array(raw.length);
    for(let i=0;i<raw.length;i++)bytes[i]=raw.charCodeAt(i);
    return bytes;
  }
  async function restoreWardrobe(state){
    if(!canRestoreWardrobe(state,drawn))return state;
    const readStart=performance.now(),reply=await api('/api/wardrobe-checkpoint').then(r=>r.json()),restoreReadMs=performance.now()-readStart;
    if(!reply.available){
      if((rejectedIdle&&scopedIdleKey(state)===rejectedIdle.key)||(dormantRequest&&dormantBodyKey(state)===dormantRequest.key))throw new DOMException('Accepted wardrobe source unavailable; retain custody','AbortError');
      return state;
    }
    const row=reply.checkpoint,decodeStart=performance.now();
    if(rejectedIdle&&scopedIdleKey(state)===rejectedIdle.key&&
       (row.sha256!==rejectedIdle.digest||row.frameClock!==rejectedIdle.clock))throw new DOMException("Retained failed proposal parent changed","AbortError");
    if(row.interactive){
      const {anchorBlob,patchBlob,anchorDigest,patchDigest,patchEncoding,patchBinary,baseDigest,baseBinary}=row.interactive;
      if(patchEncoding==='binary/1')row.binaryBytes=checkpointBytes(patchBinary);
      if(baseDigest){
        const baseBytes=checkpointBytes(baseBinary);
        if(await byteDigest(baseBytes)!==baseDigest)throw Error('Durable wardrobe base bytes changed');
        row.binaryBase=physicalDeltaBase(baseDigest,baseBytes);
      }
      if(await wardrobeDigest(anchorBlob)!==anchorDigest||(row.binaryBytes?await byteDigest(row.binaryBytes):await wardrobeDigest(patchBlob))!==patchDigest||await wardrobeDigest(anchorDigest+':'+patchDigest)!==row.sha256)throw Error('Durable interactive wardrobe bytes changed');
    }else if(await wardrobeDigest(row.blob)!==row.sha256)throw Error('Durable wardrobe bytes changed');
    if(state.actionId&&Number.isFinite(state.physicalElapsed)&&(row.frameElapsed!==state.physicalElapsed||row.frameClock!==state.clock))
      throw new DOMException('Durable wardrobe boundary changed','AbortError');
    const decoded=row.binaryBytes?decodePhysicalBinary(row.binaryBytes,row.binaryBase):decodePhysicalValue(JSON.parse(row.interactive?.patchBlob??row.blob));
    if(row.interactive){
      const anchor=decodePhysicalValue(JSON.parse(row.interactive.anchorBlob)),patch=decoded.pattern;
      decoded.pattern=mergeInteractivePattern(anchor,patch,decoded.native);
    }
    wardrobeRestoreTiming={restoreReadMs,restoreDecodeMs:performance.now()-decodeStart};
    // The decoded body is the exact admitted, digest-checked source.
    // A retained body may be presented while independent room material
    // changes; this must not create a new wardrobe parent from local wall
    // timers or a same-frame derived world sweep baseline.
    const restoredCache={sha256:row.sha256,durable:true,frameClock:row.frameClock,revision:state.roomRevision,
      patternSignature:decoded.pattern.signature,...(row.interactive?{interactive:{anchorDigest:row.interactive.anchorDigest,patchDigest:row.interactive.patchDigest}}:{})};
    if(dormantRequest&&row.sha256===dormantRequest.digest&&row.interactive)dormantRequest.cache=restoredCache;
    // Reference-only wardrobe commits require the currently admitted
    // physical epoch. A cold recovered prior epoch can propose its next
    // real interval, but cannot pretend its old marker was re-bound.
    if(rejectedIdle&&row.sha256===rejectedIdle.digest&&row.frameClock===rejectedIdle.clock&&
       state._wardrobeCheckpoint?.physicalEpoch===state.physicalEpoch)
      rejectedIdle.cache=restoredCache;

    return {...state,clock:row.frameClock,physicalRecoveryPose:row.pose,physicalRecoveryReconstructed:true,physicalRecoveryRestored:true,
      physicalRecoveryPending:true,wardrobeCheckpointDigest:row.sha256,wardrobeCheckpoint:decoded,shutter:null,viewCapture:null};
  }
  function fabric(command){
    const which=source?command.lens:lens;
    const camera=which==='follow'?close:cam;
    // Use the current pose and actual viewport, including camera parents.
    camera.updateWorldMatrix(true,false);
    scene.updateMatrixWorld();
    const [width,height]=source&&s.observer?observerDimensions(s.observer.aspect):[canvas.width,canvas.height];
    const hit=observerCutaway(room.root,body,camera,()=>command.tool==='dermis'?body.dermis({...command,width,height},camera,scene):
      room.textiles.input(command,camera,scene)||ownerFabricInput(body,room.quiltPhysics,
      {...command,width,height},camera,scene));
    if(hit||command.phase==='end')clothUntil=performance.now()+2200;
    return hit;
  }
  const replay=fabricReplay(command=>fabric({...command,lens:s.observer?.lens}),message=>{
    void api('/api/fabric',{method:'PUT',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(message)}).catch(()=>{});
  });
  function advance(){
    if(!body.fabricHeld){
      for(const step of pinchSteps(drawn,s))body.update(step,step.clock);
    }
    body.update(s.action==='video'?{...s,action:'photo'}:s,s.clock);
    room.update(s,s.clock,body.fabricBody,source&&s.silk);setLens(phone,body,s);drawn=s;
  }
  async function solve(){
    const begin=performance.now(),coldRoom=!drawn;
    await renderWork('physical','Solving body and garment contact',workPhase!=='physical'&&!drawn);
    const macNativeCPU=s.physicsDevice?.mode==='automatic'&&s.physicsDevice?.portableConfigured===true;
    const physicalDriver=localPhysical&&(macNativeCPU||hash.get('physics')==='qualified'||s.physicsDevice?.mode==='qualified')?localPhysical:null;
    // Independent exact local contact sets; coherent remote batches remain available.
    const roomPhysicalDriver=physicalDriver?localRoomPhysical:null,crossPhysicalDriver=physicalDriver?localCrossPhysical:null;
    body.setLocalPhysicalDriver(physicalDriver);if(!physicalDriver)invalidateLocalPhysical();
    const retainedRecoveryBody=s.physicalRecoveryPending&&drawn?.actionId===s.actionId&&
      drawn.physicalEpoch===s.physicalEpoch&&drawn.physicalElapsed===s.physicalElapsed&&acceptedPoseClock===s.clock;
    const retainedDormantBody=!!dormantAccepted&&acceptedPoseClock===s.clock&&
      dormantAccepted.digest===s._wardrobeCheckpoint?.sha256&&dormantAccepted.key===dormantBodyKey(s);
    const retainedRejectedBody=!!rejectedIdle?.restored&&acceptedPoseClock===s.clock&&
      rejectedIdle.digest===s._wardrobeCheckpoint?.sha256&&rejectedIdle.key===scopedIdleKey(s);
    if(!retainedRecoveryBody&&!retainedDormantBody&&!retainedRejectedBody){
      const bodyStart=performance.now();
      if(!body.fabricHeld){
        for(const step of pinchSteps(drawn,s))await body.updateAsync(step,step.clock);
      }
      await body.updateAsync(s.action==='video'?{...s,action:'photo'}:s,s.clock);
      if(frameTiming)Object.assign(frameTiming,{bodyMs:performance.now()-bodyStart,...body.physicalTiming()});
    }
    void renderWork('physical',retainedRejectedBody?'Retained accepted body; independent room material work':'Body and garment contact accepted');
    // Only this loop owns the journals. During a sweep the render buffers
    // still contain the last completed geometry. Never inspect the in-flight
    // Workshop, publish a touch, or re-enter advance() from draw().
    setLens(phone,body,s);drawn=s;
    if(!retainedRecoveryBody&&!retainedDormantBody&&!retainedRejectedBody){acceptedPoseAt=Date.now()/1000;acceptedPoseClock=s.clock;if(!s.physicalRecoveryReconstructed)void sensePassiveBody(s);}
    if(s.physicalRecoveryReconstructed){
      const wardrobeRecovery=body.wardrobeRecovery();
      if(!wardrobeRecovery){drawn=null;throw Error('Reconstructed garment has no checked material receipt');}
      const packet={revision:s.roomRevision,physicalEpoch:s.physicalEpoch,actionId:s.actionId||'',wardrobeRecovery};
      if(!s.physicalRecoveryRestored){
        packet.wardrobeState=await wardrobeState(s,s.quiltSurface?.seq,s.textiles?.seq);
        if(!packet.wardrobeState)throw Error('Checked wardrobe reconstruction missing durable state');
      }
      let ok;try{ok=await saveWardrobe(packet);}catch{ok=await saveWardrobe(packet);}
      if(!ok){drawn=null;throw new DOMException('Wardrobe recovery custody not accepted','AbortError');}
    }
    const owner=s;let valid=sceneVersion(s,room.quiltPhysics.sequence,room.textiles.shop?.seq),durableShopSeq=s.textiles?.seq??-1;
    let view=s.observer,lastView=-Infinity,lastCheck=performance.now(),checking,changed=false;
    let materialView=null,materialSource=null,publishedMaterial;
    const check=()=>{
      if(checking)return;
      lastCheck=performance.now();
      checking=api('/api/physical-progress',{signal:AbortSignal.timeout?.(1500)}).then(r=>r.json()).then(fresh=>{
        if(!valid(fresh)){changed=true;return;}
        view=fresh.observer;
        if(fresh.handset?.sensitive||fresh.handset?.view!==s.handset?.view)clearScreen();
      }).catch(()=>{}).finally(()=>{checking=null;});
    };
    // Passive numerical intervals are one coherent room transaction.
    // Active manipulation/shutter boundaries retain immediate receipts.
    const batchPassive=source&&owner.outfitPatternVersion&&!owner.actionId&&!owner.fabric&&!owner.fabricHold&&!owner.fabricOperation&&
      !owner.textileOperation&&!owner.fitMotion&&!owner.directArticulation&&!owner.directExpression&&!owner.toolContact&&
      !owner.shutter&&!owner.recording&&owner.videoFrame==null&&!body.fabricHeld&&!room.quiltPhysics.viewerActive()&&
      !Object.values(owner.textiles?.holds??{}).some(Boolean);
    let deferredCheckpoint=null,deferredRevision=null;
    async function commitInterval(checkpoint,acceptedCaptureBoundary=null){
      const workshop=checkpoint.workshop?.state?.seq>durableShopSeq?checkpoint.workshop:null;
      const packet={revision:owner.roomRevision,physicalEpoch:owner.physicalEpoch,actionId:owner.actionId||'',...(checkpoint.quilt?{quilt:checkpoint.quilt}:{}),...(workshop?{workshop}:{})};
      if(packet.quilt||packet.workshop){
        // A newer checkpoint by this very renderer is not a
        // superseding room owner. External revisions still fail.
        valid=sceneVersion(owner,room.quiltPhysics.sequence,room.textiles.shop?.seq);
        if(source&&owner.outfitPatternVersion){
          packet.wardrobeState=await wardrobeState(owner,checkpoint.quilt?.seq??room.quiltPhysics.sequence,workshop?.state?.seq??room.textiles.shop?.seq);
        }
        if(packet.wardrobeState){
          let ok;try{ok=await saveWardrobe(packet);}catch{ok=await saveWardrobe(packet);}
          if(!ok)throw new DOMException('Joint accepted material checkpoint superseded','AbortError');
        }else{
          const body=JSON.stringify(packet),send=()=>api('/api/room-material-checkpoint',{method:'PUT',headers:{'Content-Type':'application/json'},body}).then(r=>r.json());
          let receipt;try{receipt=await send();}catch{receipt=await send();}
          if(!receipt?.accepted)throw new DOMException('Accepted material checkpoint superseded','AbortError');
        }
        if(workshop)durableShopSeq=workshop.state.seq;
        if(acceptedCaptureBoundary)await retainAcceptedCapture(owner,false,acceptedCaptureBoundary);
      }
    }
    async function present({remotePending=false,acceptedBoundary=false,quilt,checkpoint,durableSnapshot=false,acceptedCaptureBoundary=null}={}){
      if(s!==owner||changed)throw new DOMException('Superseded world','AbortError');
      const now=performance.now();
      metrics.physicsYields=(metrics.physicsYields||0)+1;
      if(acceptedBoundary){
        if(frameTiming)frameTiming.materialIntervals=(frameTiming.materialIntervals??0)+1;
        materialView={quiltSurface:quilt??room.quiltPhysics.presentation(),textiles:room.textiles.presentAccepted(),pending:true};
        materialSource='accepted-material-interval';
        metrics.acceptedMaterialViews=(metrics.acceptedMaterialViews||0)+1;
        if(checkpoint){
          if(batchPassive){
            // The final complete Float64 packet contains all actual
            // attempted/accepted clock steps and exact current history.
            // No intermediate pixels or tactile result is called durable.
            deferredCheckpoint=checkpoint;deferredRevision=body.wardrobeCheckpointRevision();
            valid=sceneVersion(owner,room.quiltPhysics.sequence,room.textiles.shop?.seq);
            if(frameTiming)frameTiming.batchedIntervals=(frameTiming.batchedIntervals??0)+1;
            if(now-lastCheck>=350)check();
            return;
          }
          await commitInterval(checkpoint,acceptedCaptureBoundary);
        }
      }
      if(batchPassive&&!durableSnapshot)return;
      if(now-lastCheck>=350)check();
      if(now-lastView<1000/30)return;
      lastView=now;
      const uploads=[];
      if(view||localSession){
        const receipt={pending:true,poseAt:acceptedPoseAt,poseClock:acceptedPoseClock,captureSource:captureSourceFor(s,materialView)};
        let independent=output.paintedFor(view);
        // This child reads new camera controls itself. Publish a detached
        // copy at the first yield and each accepted boundary, never a full
        // model clone for each pending retry of the same geometry.
        if(receipt.captureSource&&s.portraitDigest&&(!localSession||publishedMaterial!==materialView))try{
          independent=output.publish(body,{...s,observer:view},JSON.stringify([s.roomRevision,s.portraitDigest,renderedOutfit(s),s.hair,view?.id]),true,undefined,{...materialView,...receipt});
          publishedMaterial=materialView;
        }catch(e){output.stop();console.warn(e)}
        if(receipt.captureSource&&view&&(!independent||durableSnapshot))uploads.push(observe(view,localSession?
          {poseAt:acceptedPoseAt,bodyClock:acceptedPoseClock,materialPending:true,captureSource:captureSourceFor(s,materialView)}:null));
      }
      if(!s.shutter&&!s.viewCapture){
        if(now-lastPhone>=850)uploads.push(camera('phone',now,true,materialSource==='durable-room-checkpoint'?materialView:null));
        if(now-lastEye>=1800&&(!localSession||!s.portraitDigest))uploads.push(camera('eyes',now,true,materialSource==='durable-room-checkpoint'?materialView:null));
      }
      // Normal physics yields don't wait for slow image encoding. The cold
      // publication caller alone waits for its first actual uploads.
      if(durableSnapshot){
        await Promise.allSettled(uploads.filter(Boolean));
        // publish already cloned the pose or posted it to the child.
        // Let the channel drain without making a cold display's ACK a
        // prerequisite for advancing the physical loop.
        if(localSession&&captureSourceFor(s,materialView))await wait(0);
      }
    }
    try{
      if(coldRoom){
        // No accepted local Room journal exists yet. Install the saved
        // material checkpoint for presentation only, without advancing
        // gravity, touching a grip, or claiming a new material interval.
        room.update(s,s.clock,null,false);
        materialView={quiltSurface:s.quiltSurface??null,textiles:s.textiles??null,pending:true};
        materialSource='durable-room-checkpoint';
        check();if(checking)await checking;
        if(changed||s!==owner){
          room.quiltPhysics.invalidate();room.textiles.invalidate();remoteTextiles?.invalidate();invalidateLocalPhysical();return false;
        }
        await renderWork('physical','Accepted body; durable room checkpoint; material pending',true);
        if(s.physicalRecoveryReconstructed&&s.physicalRecoveryRestored)await retainAcceptedCapture(s,true);
        // Snapshot and transmit before any synchronous first Room solve.
        // Explicit pending material cannot confirm a shutter or tactile result.
        await present({remotePending:true,durableSnapshot:true});
      }
      if(s.physicalRecoveryReconstructed){
        // Re-dressing a retained body is not a new room or tactile action.
        // The durable quilt/workshop above is presentation-only; the next
        // real sampled trajectory interval advances all domains together.
        void renderWork('publishing','Reconstructed wardrobe at accepted body; room material retained');
        // This actual restore transaction has installed the rig, confirmed
        // durable custody and finished presentation. Keep the accepted
        // live rig, not an additional decoded checkpoint on drawn/lastState.
        delete s.wardrobeCheckpoint;
        return true;
      }
      const roomStart=performance.now();await room.updateAsync(s,s.clock,body.fabricBody,!!s.silk,present,(roomPhysicalDriver||remoteTextiles)&&s.silk?{driver:!macNativeCPU&&roomPhysicalDriver?null:remoteTextiles,localDriver:roomPhysicalDriver,crossDriver:crossPhysicalDriver,owner:{roomRevision:s.roomRevision,physicalEpoch:s.physicalEpoch,actionId:s.actionId,physicalElapsed:s.physicalElapsed,interactive:!!(s.observerVideo||s.actionId)}}:null,async()=>{
        if(!batchPassive||!deferredCheckpoint||changed||s!==owner||body.wardrobeCheckpointRevision()!==deferredRevision)return;
        await commitInterval(deferredCheckpoint);
      });
      if(frameTiming)frameTiming.roomMs=performance.now()-roomStart;
      if(checking)await checking;
      if(changed||s!==owner){
        room.quiltPhysics.invalidate();room.textiles.invalidate();remoteTextiles?.invalidate();invalidateLocalPhysical();
        return false;
      }
    }catch(e){
      remoteTextiles?.invalidate();invalidateLocalPhysical();if(changed||s!==owner)return false;
      throw e;
    }
    // Commit the accepted complete scene and ordinary semantic receipts in
    // one transaction. A failed commit leaves the preceding complete
    // boundary durable; don't publish an action success independently.
    if(source&&s.outfitPatternVersion){
      const q=room.quiltPhysics.pending(),shop=room.textiles.pending(s);
      const state=await wardrobeState(s,q?.seq??room.quiltPhysics.sequence,shop?.state?.seq??room.textiles.shop?.seq);
      if(state){
        const packet={revision:s.roomRevision,physicalEpoch:s.physicalEpoch,actionId:s.actionId||'',wardrobeState:state,
          ...(q?{quilt:q}:{}),...(shop?{workshop:shop}:{}),...(q||shop?{semanticBoundary:true}:{})};
        let ok;try{ok=await saveWardrobe(packet);}catch{ok=await saveWardrobe(packet);}
        if(!ok){metrics.wardrobeCheckpoint='previous-boundary-retained';throw new DOMException('Joint scene checkpoint not accepted','AbortError');}
        if(q)room.quiltPhysics.acknowledge(q.seq);
        if(shop)room.textiles.ack(shop.state.epoch,shop.state.seq);
        metrics.wardrobeCheckpoint='durable';
        committedReplay=s.physicalRecoveryPending?s:null;
      }
    }
    metrics.materialClock=room.quiltPhysics.materialClock;
    metrics.quiltReportSeq=room.quiltPhysics.sequence;
    metrics.updates++;metrics.updateMs=performance.now()-begin;
    return true;
  }
  // Send body-relative measurements straight from the last solver step.
  // There is only one authoritative rig and no queue of stale readings.
  const vision=eyeFeedback();
  let sendingTextiles=false;
  async function senseTextiles(){
    if(!source||sendingTextiles)return;
    const packet=room.textiles.pending(s);if(!packet)return;
    sendingTextiles=true;
    try{
      const response=await api('/api/textiles',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(packet)});
      if((await response.json()).accepted)room.textiles.ack(packet.state.epoch,packet.state.seq);
    }catch(e){console.warn(e);}finally{sendingTextiles=false;}
  }
  let sendingQuilt=false;
  async function senseQuilt(){
    if(!source||sendingQuilt)return;
    const data=room.quiltPhysics.pending();if(!data)return;
    sendingQuilt=true;
    try{
      const response=await api('/api/room-fabric',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
      if((await response.json()).accepted)room.quiltPhysics.acknowledge(data.seq);
    }
    catch(e){console.warn(e);}finally{sendingQuilt=false;}
  }
  let sensing=false,passiveSensing=false,lastSense=-Infinity,lastDermisReport=-Infinity;
  async function sensePassiveBody(state){
    if(!source||!state.silk||passiveSensing||drawn!==state)return;
    // Actual body clock, before the room-material transaction begins.
    // Never substitute current wall time for a delayed physical measurement.
    const fit=state.paused||state.fitMotion?null:body.clothingFit?.(),hair=body.hairFit?.();
    const reading=fit?.offsets&&!fit.motorReport?{offsets:fit.offsets,held:fit.held}:{};
    if(!reading.offsets&&!hair)return;
    const payload=JSON.stringify({...reading,hair,clock:state.clock,revision:state.roomRevision,
      outfit:state.outfit,actionId:state.actionId,fitMotionId:state.fitMotion?.id||'',sampleScope:'body-before-room'});
    passiveSensing=true;
    try{
      const receipt=await (await api('/api/appearance',{method:'PUT',signal:AbortSignal.timeout?.(1400),
        headers:{'Content-Type':'application/json'},body:payload})).json();
      if(receipt.accepted)metrics.passiveBodySamples=(metrics.passiveBodySamples||0)+1;
    }catch(e){if(e.name!=='TimeoutError')console.warn(e);}
    finally{passiveSensing=false}
  }
  function reportDermis(now){
    const evidence=body.dermisEvidence();if(!evidence)return;
    if(!source){fit.localDermis(evidence);return;}
    if(!Number.isSafeInteger(evidence.seq)||now-lastDermisReport<250)return;
    lastDermisReport=now;
    void api('/api/fabric',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(evidence)}).catch(()=>{});
  }
  async function sense(start){
    if(!source||!s.silk||sensing||drawn!==s)return;
    if(!s.fitMotion&&start-lastSense<180)return;
    sensing=true;
    try{
      const before=performance.now();
      const reading=s.paused?null:body.clothingFit?.(),hair=body.hairFit?.(),tool=body.toolSense?.(s),articulation=body.articulationSense?.(s,room.contactShapes?.(s),room.textileSensors);
      if(articulation)articulation.capturedAt=Date.now()/1000;
      metrics.senseMs=performance.now()-before;metrics.senses++;
      if(!reading&&!hair&&!tool&&!articulation)return;
      if(reading?.motorReport){
        const visual=vision.take(s);
        if(visual)reading.motorReport.visual=visual;
      }
      lastSense=start;
      const headers={'Content-Type':'application/json'};
      let payload=JSON.stringify({...reading,hair,tool,articulation,clock:s.clock,revision:s.roomRevision,
          outfit:s.outfit,actionId:s.actionId,fitMotionId:s.fitMotion?.id||''});
      if(globalThis.CompressionStream){
        // Standard HTTP content coding, retaining every measured sensor row.
        // Older renderer builds may still submit the same uncompressed JSON.
        const stream=new Blob([payload]).stream().pipeThrough(new CompressionStream('gzip'));
        payload=await new Response(stream).blob();headers['Content-Encoding']='gzip';
      }
      await api('/api/appearance',{method:'PUT',signal:AbortSignal.timeout?.(1400),headers,body:payload});
    }catch(e){
      // A new sample supersedes this one. Never retry a previous pose.
      if(e.name!=='TimeoutError')console.warn(e);
    }finally{sensing=false}
  }
  function draw(which,demand,acceptedEye=null){
    const c=acceptedEye??(which==='room'?cam:which==='follow'?close:which==='eyes'?eye:phone);
    const aspect=canvas.width/canvas.height;
    const w=which==='phone'?Math.min(canvas.width,canvas.height*9/16):canvas.width;
    const h=which==='phone'?Math.min(canvas.height,canvas.width*16/9):canvas.height;
    if(c===eye){c.aspect=aspect;c.updateProjectionMatrix()}
    orbit.update();
    if(drawn!==s||(!source&&(body.fabricHeld||body.dermisAwake||room.quiltPhysics.viewerActive()||performance.now()<clothUntil))){
      advance();
    }
    if(demand)observerPose(demand,aspect);else if(c===close)track();
    if(!source&&demand&&['room','follow'].includes(which)){
      replay.read(s.fabric,demand.id,performance.now());
    }
    const d=renderer.getPixelRatio();
    renderer.setViewport(0,0,canvas.width/d,canvas.height/d);
    renderer.setScissorTest(false);renderer.clear();
    renderer.setViewport((canvas.width-w)/2/d,(canvas.height-h)/2/d,w/d,h/d);
    // Use the private kit's fine strand and skin pass on close-ups.
    // Keep the direct path for wide views and letterboxed phone frames.
    // Under pressure, avoid allocating another multisample target for
    // each background preview. Preserve the full pass at the shutter.
    // Keep both one-bounce mirrors active for every camera, even at the
    // smallest stream size. Only the extra portrait pass is optional.
    // Presentation already uses native MSAA. Do not stack a second
    // multisampled render target and a full-screen scatter pass in motion.
    const fine=!source||!!s.shutter;
    const paint=()=>fine && paintPortrait && (c===close || (c===phone&&w===canvas.width&&h===canvas.height))
      ? paintPortrait(scene,c,true) : renderer.render(scene,c);
    if(demand){
      const shot=()=>observerDisplay(body.screen,glass,c,w,h,screenView,()=>{
        if(presentation)room.reflectionContext(JSON.stringify([demand.id,demand.lens,s.roomRevision,renderedOutfit(s),
          body.screen.material===glass?'':screenView]),metrics.draws);
        return paint();
      });
      return ['room','follow'].includes(which)?room.withObserverShadows(()=>body.inspectDermis(!!demand.dermisContrast,()=>observerCutaway(room.root,body,c,shot))):shot();
    }
    if(!source&&['room','follow'].includes(which))room.withObserverShadows(()=>body.inspectDermis(fit.contrast(),()=>observerCutaway(room.root,body,c,paint)));else paint();
    if(!source)reportDermis(performance.now());
  }
  async function captureOwnerView(request){
    const {id,lens:which,width,height,view}=request;
    try{
      if(drawn!==s)throw Error('No completed scene for the shutter');
      scene.updateMatrixWorld(true);
      let c=which==='room'?cam:which==='follow'?close:which==='eyes'?eye:phone;
      if(view.matrix){
        c=new T.PerspectiveCamera(view.fov,width/height,view.near,view.far);
        const matrix=new T.Matrix4().fromArray(view.matrix);matrix.decompose(c.position,c.quaternion,c.scale);
      }else{
        observerPose({...view,lens:which},width/height);
        c.updateWorldMatrix(true,false);
        const clone=new T.PerspectiveCamera(c.fov,width/height,c.near,c.far);
        c.matrixWorld.decompose(clone.position,clone.quaternion,clone.scale);c=clone;
      }
      c.updateProjectionMatrix();c.updateMatrixWorld(true);
      const points=body.posePoints(),pose=projectPose(points,c,width,height),mirrors=[];
      scene.traverse(o=>{if(o.isReflector)mirrors.push(o)});
      const reflectedPoses=projectReflections(points,c,mirrors,width,height);
      const draw=paint=>{const safe=()=>observerDisplay(body.screen,glass,c,width,height,screenView,paint);
        return ['room','follow'].includes(which)?observerCutaway(room.root,body,c,safe):safe()};
      const exposure=s;
      const focus=Math.max(c.near,c.position.distanceTo(body.eyes.getWorldPosition(new T.Vector3())));
      const geometry={pose,reflectedPoses,camera:{matrix:c.matrixWorld.toArray(),fov:c.fov,near:c.near,far:c.far,lens:which,focus},clock:s.clock};
      const {makeup,makeupLayers,roomInventoryVersion,portrait,objects,outfit}=exposure;
      const state=structuredClone({makeup,makeupLayers,roomInventoryVersion,portrait,objects,outfit});
      // Both readbacks and the physical copy happen before yielding the live scene.
      const [pixels,receipt]=await Promise.allSettled([
        captureViewBuffers(renderer,scene,c,width,height,draw),
        storeScene(api,freezeScene({body,room,state:exposure,camera:c,focus,requestId:id,lens:which}))
      ]);
      if(pixels.status==='rejected')throw pixels.reason;
      const packet=pixels.value;
      const renderError=receipt.status==='rejected'?'Unresolved physical exposure: '+receipt.reason:'';
      await api('/api/view-capture',{method:'PUT',body:JSON.stringify({id,...packet,geometry,renderError,state,
        physical:!renderError,portraitDigest:exposure.portraitDigest}),headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout?.(60000)});
    }catch(e){await api('/api/view-capture',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,error:String(e.message||e)})}).catch(()=>{})}
  }
  const opticalCamera=new T.PerspectiveCamera();
  async function exposeEyes(marker,feedback=false){
    const state=s;
    if(drawn!==state)return false;
    if(body.screen.material.map&&(!screenView||!canShow()||state.handset?.view!==screenView))clearScreen();
    const display=body.screen.material.map?screenView:'';
    const camera=installEyeBasis(opticalCamera,marker.camera);
    if(canvas.width!==360||canvas.height!==640)renderer.setSize(360,640,false);
    // Never reuse an owner's shadow or cutaway mirror pass. This call has
    // no observer demand and cannot invoke observerCutaway or submit a hit.
    if(localDisplay)room.reflectionContext(JSON.stringify(['resident-eyes',marker.id,display]),metrics.draws);
    renderer.shadowMap.needsUpdate=true;
    draw('eyes',undefined,camera);
    const exposure={...marker,renderedAt:Date.now()/1000,screenView:display};
    if(feedback)vision.observe(canvas,state);
    const frame=await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',.84));
    // Actual pixel/camera/source data was frozen before the async encode.
    // A new accepted body sample does not invalidate it; the server verifies
    // immutable source identity, monotonic material and current screen policy.
    if(!frame||display&&(screenView!==display||!canShow()))return false;
    const response=await api('/api/eye',{method:'PUT',body:frame,signal:AbortSignal.timeout?.(3000),
      headers:{'X-Presentation-Session':localSession,'X-Eye-Source':JSON.stringify(exposure)}});
    const receipt=await response.json();
    if(receipt.sourceId!==marker.id)return false;
    if(receipt.accepted)metrics.eyes++;
    return true;
  }
  async function capture(which,materialPending=false,materialSnapshot=null){
    if(which==='eyes'&&localSession&&s.portraitDigest){
      const rec=captureSourceFor(s,materialSnapshot);
      if(!rec)return;
      const ok=await exposeEyes({id:rec.id,clock:rec.clock,camera:rec.cameraBases.eyes,
        pending:materialPending,revision:s.roomRevision,outfit:renderedOutfit(s)},!materialPending);
      if(!ok)throw Error('Superseded eye exposure');
      return;
    }
    // Each toBlob snapshots at invocation, before the next camera paints.
    if(canvas.width!==360||canvas.height!==640)renderer.setSize(360,640,false);
    draw(which);
    if(which==='eyes'&&!materialPending)vision.observe(canvas,s);
    const revision=s.roomRevision;
    const action=s.shutter&&!materialPending?s.actionId:'';
    const clock=s.clock;
    const materialFreshness={pending:!!materialPending,
      source:materialSnapshot?'durable-room-checkpoint':materialPending?'accepted-material-interval':'accepted-room-frame',
      quiltSequence:materialSnapshot?materialSnapshot.quiltSurface?.seq??null:room.quiltPhysics.sequence,
      shopSequence:materialSnapshot?materialSnapshot.textiles?.seq??null:room.textiles.shop?.seq??null,
      acceptedAt:materialSnapshot?materialSnapshot.quiltSurface?.materialClock?.acceptedAt??null:room.quiltPhysics.materialClock?.acceptedAt??null,
      bodyClock:clock};
    const headers={'X-Room-Revision':revision,'X-Action':action,'X-Recording':s.recording?.id||'','X-Shutter-Clock':clock,'X-Rig':rig.replace('·','-'),'X-Material-Freshness':JSON.stringify(materialFreshness)};
    const receipt=action&&which==='phone'?exposures.get(action)?.receipt:null;
    if(action&&which==='phone')headers['X-Physical-Capture']='1';
    const frame=await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',.84));
    if(!frame)throw Error('Camera readback failed');
    if(receipt)await receipt;
    metrics[which]++;
    await api(which==='phone'?'/api/lens':'/api/eye',{method:'PUT',body:frame,headers});
  }
  function observerPose(demand,aspect){
    if(demand.lens!=='room'&&demand.lens!=='follow')return;
    const face=demand.lens==='follow',c=face?close:cam,control=face?follow:orbit;
    // Offsets are absolute relative to the current, animated subject.
    // Rebuild the starting orbit so holding a drag does not accumulate spin.
    if(face){centerFollow=true;track()}
    else{control.target.set(0,1.08,-.25);c.position.set(-.67,2.88,Math.max(5.95,7.12/aspect))}
    const delta=c.position.clone().sub(control.target);
    const polar=new T.Spherical().setFromVector3(delta);
    const clamp=T.MathUtils.clamp;
    polar.theta+=demand.yaw||0;
    polar.phi=clamp(polar.phi-(demand.pitch||0),control.minPolarAngle,control.maxPolarAngle);
    polar.makeSafe();
    polar.radius=clamp(Math.min(control.maxDistance,polar.radius)/(demand.zoom||1),
      control.minDistance,control.maxDistance);
    c.position.copy(control.target).add(delta.setFromSpherical(polar));
    c.lookAt(control.target);c.aspect=aspect;c.updateProjectionMatrix();
    observerPan(c,control.target,demand.panX||0,demand.panY||0,aspect);
  }
  const rtc=source?observerSender(api):null;
  const snapshots=new Map();
  if(rtc){
    metrics.video=rtc.stats;
    window.addEventListener('pagehide',()=>rtc.close(),{once:true});
  }
  function observe(demand,retained=null,diagnosticPose=null){
    if(!demand?.id||!['room','follow','eyes','phone'].includes(demand.lens))return;
    if(localSession&&snapshots.get(demand.id)?.busy)return snapshots.get(demand.id).promise;
    if(body.screen.material.map&&(!screenView||!canShow()||(s.handset&&screenView!==s.handset.view)))clearScreen();
    const renderedState=s,revision=s.roomRevision,garment=renderedOutfit(s);
    const [w,h]=observerDimensions(demand.aspect);
    if(canvas.width!==w||canvas.height!==h)renderer.setSize(w,h,false);
    const trace={generation:demand.id,...(diagnosticPose||{})};
    if(localDisplay)presentationReport('draw-start',trace);
    let view;try{view=draw(demand.lens,demand)}catch(e){if(localDisplay)presentationReport('draw-error',{...trace,error:presentationError(e)});throw e}
    if(localDisplay)presentationReport('draw-complete',trace);
    // Freeze before toBlob yields. A later scene, lens, or orbit cannot
    // supply a replacement matrix or source ID for this draw.
    const accepted=diagnosticPose?.captureSource??retained?.captureSource??captureSourceFor(renderedState);
    let marker;
    if(accepted){
      const lens=demand.lens,c=lens==='room'?cam:lens==='follow'?close:lens==='eyes'?eye:phone;
      const width=lens==='phone'?720:w,height=lens==='phone'?1280:h;
      const focus=c===phone?c.focus:Math.max(c.near,c.getWorldPosition(new T.Vector3()).distanceTo(body.eyes.getWorldPosition(new T.Vector3())));
      marker=JSON.stringify({id:accepted.id,clock:accepted.clock,
        ...(accepted.archiving?{archiving:true,capturedAt:accepted.capturedAt}:{}),display:{lens,width,height,
        view:{matrix:c.matrixWorld.toArray(),near:c.near,far:c.far,fov:c.fov,focus,aspect:c.aspect}}});
    }
    metrics.draws++;metrics.width=w;metrics.height=h;
    const streaming=presentation&&!retained&&rtc.push(canvas,demand,{revision,view,outfit:garment});
    const now=performance.now();
    for(const [id,v] of snapshots)if(now-v.at>10000)snapshots.delete(id);
    const prior=snapshots.get(demand.id);
    if(prior?.busy)return prior.promise;
    if(streaming&&prior&&now-prior.at<800&&!s.fabric)return;
    const pending={at:now,busy:true};snapshots.set(demand.id,pending);
    if(localDisplay)presentationReport('encode-start',trace);
    pending.promise=new Promise(resolve=>canvas.toBlob(async frame=>{
      try{
        // toBlob took a snapshot at draw time. If another accepted pose
        // arrived while encoding, publish those exact pixels for viewing
        // only, with the original receipt. Never rebind them to the new pose.
        const advanced=localDisplay&&renderedState!==s;
        if(!frame||s.roomRevision!==revision||renderedOutfit(s)!==garment||
            advanced&&(!marker||accepted.clock!==renderedState.clock||diagnosticPose?.bodyClock!==accepted.clock||
              renderedState.portraitDigest!==s.portraitDigest||renderedState.physicalEpoch!==s.physicalEpoch)||
            view&&(screenView!==view||!canShow()||advanced&&s.handset?.view!==view)){if(localDisplay)presentationReport('encode-discarded',{...trace,reason:!frame?'no-jpeg':'identity-changed'});return}
        const shown=retained??(advanced?diagnosticPose:null);
        if(localDisplay)presentationReport('encode-complete',{...trace,frameBytes:frame.size});
        const receipt=await api('/api/observer',{method:'PUT',body:frame,signal:AbortSignal.timeout?.(4000),
          headers:{'X-Observer':demand.id,'X-Room-Revision':revision,'X-View':view,
            'X-Observer-Outfit':garment,
            ...(localSession?{'X-Presentation-Session':localSession}:{}),
            ...(shown?{'X-Accepted-Presentation':JSON.stringify({poseAt:shown.poseAt,bodyClock:shown.bodyClock,materialPending:shown.materialPending,session:localSession})}:{}),
            ...(marker?{'X-Capture-Source':marker}:{}),
            'X-Observer-Pose':JSON.stringify([demand.yaw,demand.pitch,demand.zoom,demand.aspect,...(demand.panX||demand.panY?[demand.panX||0,demand.panY||0]:[])])}});
        metrics.jpegs++;pending.accepted=true;
        if(localDisplay)presentationReport('upload-accepted',{...trace,frameBytes:frame.size,httpStatus:receipt.status});
      }catch(e){if(localDisplay)presentationReport('upload-error',{...trace,error:presentationError(e)});if(!/^HTTP 40[49]/.test(e.message))console.warn(e)}
      finally{pending.busy=false;resolve(!!pending.accepted)}
    },'image/jpeg',localDisplay ? .82 : .90));
    return pending.promise;
  }
  function displaySolved(){
    metrics.ready=true;
    const player=posePlayer(body.root,()=>body.refreshPresentation());
    let lastPose=0,next=0,finished=false,acceptedPose=null,lastPublication,coldReady=false,coldRestore,coldRestoring=false,coldRetryAt=0;
    let coldRead;
    async function restoreColdSource(){
      if(!localDisplay||coldRestoring||lastPose)return;
      coldRestoring=true;
      const read=coldRead=new AbortController(),signal=read.signal;
      const deadline=setTimeout(()=>read.abort(),180000);
      try{
        const headers={'X-Presentation-Session':localSession};
        const rec=await (await api('/api/presentation-source',{headers,signal})).json();
        if(signal.aborted)return;
        if(rec.portraitDigest!==portrait||rec.roomRevision!==s.roomRevision)throw Error('Retained source authority changed');
        const packed=await api('/api/presentation-source/'+rec.id,{headers,signal});
        const bytes=await new Response(packed.body.pipeThrough(new DecompressionStream('gzip'),{signal})).arrayBuffer();
        if(signal.aborted)return;
        if(bytes.byteLength!==(rec.materializedBytes??rec.bytes))throw Error('Retained presentation size changed');
        const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');
        if(signal.aborted||finished)return;
        if(digest!==(rec.materializedDigest??rec.digest))throw Error('Retained presentation digest changed');
        const doc=JSON.parse(new TextDecoder().decode(bytes)),state=doc.state;
        if(doc.requestId!==rec.id||state.clock!==rec.clock||state.roomRevision!==rec.roomRevision||state.portraitDigest!==portrait||doc.capturedAt!==rec.capturedAt)
          throw Error('Retained presentation identity changed');
        const cutoff=cutOrigin(doc.physical,state);
        const setup={...state,physicalLOD:{mode:'full',skinLOD:false},execution:{...state.execution,cutOrigin:cutoff}};
        // From here through restorePhysical the display rig is being
        // mutated. Packets must now serialize with the restore.
        coldRead=null;clearTimeout(deadline);
        if(body.captureSimulation?.()?.sim)await bindCaptureRig(body,setup);else await body.updateAsync(setup,state.clock);
        room.prepareCapture(state);
        await restorePhysical({body,room,state,captureOnly:true,wall:doc.physical.payload.wall},doc.physical);
        if(finished)return;
        s={...state,observer:null,handset:null};drawn=s;clearScreen();setLens(phone,body,s);
        lastPose=performance.now();lastPublication=0;coldReady=true;
        acceptedPose={poseAt:rec.capturedAt,bodyClock:rec.clock,materialPending:true,captureSource:{id:rec.id,clock:rec.clock,capturedAt:rec.capturedAt,cameraBases:rec.cameraBases}};
        presentationReport('pose-applied',{publication:lastPublication,...acceptedPose});
      }catch(e){if(!signal.aborted&&!/^HTTP 404$/.test(e.message))presentationReport('cold-source-unavailable',{error:presentationError(e)});}
      finally{clearTimeout(deadline);coldRead=null;coldRestoring=false;coldRetryAt=performance.now()+1000;}
    }
    const finish=presentationChannel(presentation,async packet=>{
      if(coldRead)coldRead.abort();
      else if(coldRestoring)await coldRestore;
      coldReady=false;
      lastPublication=packet.publication;presentationReport('pose-received',{publication:lastPublication,...packet.acceptedPose});
      if(packet.state.portraitDigest!==portrait)throw Error('Portrait changed');
      lastPose=performance.now();acceptedPose=packet.acceptedPose??null;
      player.accept(packet,lastPose);
      metrics.dynamicKB=Math.round(packet.shapes.reduce((n,shape)=>n+Object.values(shape.attrs).reduce((s,a)=>s+a.byteLength,0),0)/1024);
      s=packet.state;drawn=s;metrics.poses++;
      if(!canShow()||s.handset?.view!==screenView)clearScreen();
      room.update(s,s.clock,null,false);setLens(phone,body,s);
      presentationReport("pose-applied",{publication:lastPublication,...acceptedPose});
    },error=>{presentationReport(error?"channel-error":"channel-stop",error?{error:presentationError(error)}:{});finished=true;coldRead?.abort();rtc.close()},localDisplay);
    if(localDisplay){
      coldRestore=restoreColdSource();
      // Only an immutable accepted pose can supply a first-person exposure.
      // The display never advances physical state or submits a sensor action.
      let eyeBusy=false,eyeRetryAt=0,shadowPose=null;
      presentationReport("channel-ready");
      const plan=presentationSchedule();
      async function followAccepted(){
        if(finished)return;
        const started=performance.now();
        let delay=100;
        try{
          const response=await api('/api/presentation-demand',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({session:localSession,generation:s?.observer?.id??null}),signal:AbortSignal.timeout?.(3000)});
          const current=await response.json();
          // A source can be superseded while a new accepted archive is committed.
          // Retry on genuine demand rather than wait for the physical solver.
          if(current.demand&&!lastPose&&!coldRestoring&&performance.now()>=coldRetryAt)
            coldRestore=restoreColdSource();
          const demand=retainedPresentationDemand(current,s?{...s,presentationOutfit:renderedOutfit(s)}:null,portrait);
          const reason=!current.demand?'no-owner-demand':!lastPose?'no-accepted-pose':!acceptedPose?'no-pose-receipt':!s?'no-state':current.revision!==s.roomRevision?'revision-mismatch':current.portraitDigest!==portrait?'portrait-mismatch':current.outfit!==renderedOutfit(s)?'outfit-mismatch':demand?'eligible':'demand-rejected';
          presentationReport('demand',{generation:current.demand?.id,publication:lastPublication,...acceptedPose,eligible:!!(lastPose&&acceptedPose&&demand),reason});
          if(current.screenView!==screenView)clearScreen();
          if(lastPose&&acceptedPose&&!eyeBusy&&performance.now()>=eyeRetryAt){
            const marker=residentEyeExposure(acceptedPose,s,current,portrait,renderedOutfit(s));
            if(marker){
              if(!coldReady)player.present(performance.now());
              eyeBusy=true;shadowPose=null;
              // Snapshot toBlob before any owner paint. Upload concurrently.
              void exposeEyes(marker).then(ok=>{
                if(ok)presentationReport('eye-accepted',{bodyClock:marker.clock,materialPending:marker.pending});
              }).catch(error=>{
                eyeRetryAt=performance.now()+500;
                presentationReport('eye-error',{error:presentationError(error)});
              }).finally(()=>{eyeBusy=false});
            }
          }
          if(lastPose&&acceptedPose&&demand){
            delay=33;
            const now=performance.now(),drawPlan=plan(demand,s.observer,acceptedPose,lastPublication,now,Date.now()/1000);
            if(drawPlan&&!snapshots.get(demand.id)?.busy){
              // A new orbit alone leaves the world-space light maps intact.
              // New body geometry, interpolation and the eye pass invalidate them.
              const changed=!coldReady&&player.present(now);
              renderer.shadowMap.needsUpdate=!!changed||shadowPose!==acceptedPose;
              const lightPose=acceptedPose;
              if(await observe(demand,drawPlan.receipt,{publication:lastPublication,...acceptedPose})){
                if(acceptedPose===lightPose&&!eyeBusy)shadowPose=lightPose;
                finish.painted(demand.id);drawPlan.delivered();
              }
            }
          }
        }catch(e){presentationReport('demand-error',{error:presentationError(e)});if(/^HTTP 40[39]/.test(e.message)){finish(e);return}}
        setTimeout(followAccepted,Math.max(0,delay-(performance.now()-started)));
      }
      renderer.shadowMap.autoUpdate=false;followAccepted();return;
    }
    const interval=1000/30;
    function tick(){
      if(finished)return;
      const now=performance.now();
      if(now+.75>=next){
        next=Math.max(now,next+interval);
        if(lastPose&&now-lastPose<2500){
          try{
            if(player.present(now)){
              renderer.shadowMap.needsUpdate=metrics.draws%6===0;
              metrics.blendMs=performance.now()-now;
              observe(s.observer);
              if(metrics.draws===1)finish.painted();
              metrics.presentationMs=performance.now()-now;
            }
          }catch(e){console.warn(e);finish(e);return}
        }
      }
      setTimeout(tick,Math.max(1,next-performance.now()));
    }
    renderer.shadowMap.autoUpdate=false;
    tick();
  }
  let lastRevision,lastEye=-1e4,lastFrame=0,lastPhone=-1e4,lastShutter,failedFitKey;
  function display(t){
    if(observing)return;
    requestAnimationFrame(display);
    if(!canvas.clientHeight)return;
    if(t-lastFrame<1000/30-1)return;
    lastFrame=t;
    if(failedFitKey&&failedFitKey===JSON.stringify([s.outfit,s.wardrobeFitScales]))return;
    try{draw(lens);failedFitKey=undefined;const notice=document.getElementById('fit-native-error');if(notice){notice.hidden=true;notice.textContent=''}}
    catch(e){
      if(e?.name==='FitGeometryError'){
        failedFitKey=JSON.stringify([s.outfit,s.wardrobeFitScales]);
        const notice=document.getElementById('fit-native-error');
        if(notice){notice.hidden=false;notice.textContent='Requested fit could not be rendered: '+e.message+'. Your number is saved; last valid view remains. Change the value to retry.'}
        return;
      }
      console.error(e);observeRoom();
    }
  }
  let workSerial=Math.floor(performance.timeOrigin*1000);
  while(s.portraitDigest&&!portrait){
    try{await renderWork('loading','Loading the enrolled rig',true);presentationReport('portrait-loading');await measuredWork('wardrobe',loadPortrait);presentationReport('portrait-ready')}
    catch(e){presentationReport("portrait-error",{error:presentationError(e)});
      console.error(e);
      if(source){setTimeout(reloadScene,12000);return}
      return observeRoom();
    }
  }
  if(!source){
    if(observing)return;
    sceneStatus('');
    $('#view-capture').onclick=()=>{
      const c=lens==='room'?cam:lens==='follow'?close:lens==='eyes'?eye:phone;
      c.updateWorldMatrix(true,false);
      return requestViewCapture(lens,{matrix:c.matrixWorld.toArray(),fov:c.fov,near:c.near,far:c.far,aspect:c.aspect});
    };
    fit.local(fabric);
    // A desktop preview has its own cloth. For hands-on fitting use the
    // resident's solver so she can feel a drag after the tab closes.
    for(const id of ['#fabric-toggle','#dermis-toggle','#fit-now']){
      $(id).addEventListener('click',()=>{
        if(s.silk&&s.rendering&&!observing)void observeRoom();
      },{capture:true});
    }
    refreshRig=dress;
    dress();
    requestAnimationFrame(display);
    return;
  }
  if(presentation){displaySolved();return}
  const activeCameras=new Map();
  function camera(name,now,materialPending=false,materialSnapshot=null){
    const requested=s,action=(s.shutter||s.videoFrame!=null)?s.actionId:null,revision=s.roomRevision;
    const shutterKey=action?JSON.stringify([action,s.videoFrame??null]):null,prior=activeCameras.get(name);
    if(prior)return !materialPending&&(prior.materialPending||prior.revision!==revision||(shutterKey&&prior.shutterKey!==shutterKey))
      ?prior.promise.then(()=>s===requested&&drawn===requested?camera(name,now,materialPending,materialSnapshot):undefined):prior.promise;
    const pending={materialPending,revision,shutterKey,sourceId:name==='eyes'?captureSourceFor(s,materialSnapshot)?.id:null,promise:null};
    activeCameras.set(name,pending);
    pending.promise=capture(name,materialPending,materialSnapshot).then(()=>{
      if(name==='phone'){
        lastPhone=now;
        if(action)lastShutter=action;
      }else {lastEye=now;if(!materialPending)lastRevision=revision}
    }).catch(console.warn).finally(()=>activeCameras.delete(name));
    return pending.promise;
  }
  // Only the simulation parent may report progress. The display's
  // independent repaint loop cannot keep a failed physics process alive.
  async function measuredWork(phase,run){
    if(!localSession||presentation)return run();
    let outstanding=false,reported=false;
    const report=value=>api('/api/physical-progress',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({session:localSession,serial:++workSerial,phase:value}),signal:AbortSignal.timeout?.(1800)}).catch(()=>{});
    const pulse=()=>{
      if(outstanding)return;
      reported=outstanding=true;
      void report(phase).finally(()=>{outstanding=false});
    };
    const first=setTimeout(pulse,250),timer=setInterval(pulse,2000);
    try{return await run()}
    finally{
      clearTimeout(first);clearInterval(timer);
      if(reported)void report(null);
    }
  }
  let saving=null;
  const exposures=new Map();
  function preserveExposure(requestId,frame,lens){
    const last=exposures.get(requestId);
    if(last?.frame===frame)return last.receipt;
    const t=performance.now();
    // Copy synchronously while the accepted owner is stable. Allow the
    // camera, sensors and next recording interval to run during upload.
    const receipt=(async()=>{
      try{
        const boundary=freezeScene({body,room,state:s,camera:phone,requestId,frame,lens,
          recordingApi:requestId===s.recording?.id||s.videoFrame!=null?api:null});
        metrics.captureCopyMs=performance.now()-t;
        await storeScene(api,boundary);
        metrics.captureSnapshotMs=performance.now()-t;
      }catch(e){
        console.warn('Unresolved accepted exposure',e.message);
      }
    })();
    exposures.set(requestId,{frame,receipt});
    return receipt;
  }
  let rejectedIdle=null,dormantRequest=null,dormantAccepted=null;
  while(true){
    const start=performance.now();frameTiming={};
    try{
      await nextState();frameTiming.stateMs=performance.now()-start;
      if(source&&!presentation){
        const dormant=body.fabricHeld||body.dermisAwake?null:dormantBodyKey(s);
        if(dormantAccepted?.key!==dormant)dormantAccepted=null;
        if(dormantRequest?.key!==dormant)dormantRequest=null;
        if(dormantAccepted&&dormantAcceptedKey(s)){
          // Exact accepted body/wardrobe and settled room materials are
          // retained; the independent camera/eye child remains available.
          // No clock, material interval, new contact or action is asserted.
          // Check the independent display even while physics is asleep.
          // Re-publish only on a new display, with the original custody
          // record, timestamp and clock. No new physical sample is taken.
          if(localSession&&output.needsPose()){
            const captureSource=captureSourceFor(s);
            if(captureSource&&acceptedPoseClock===s.clock){
              output.publish(body,s,JSON.stringify([s.roomRevision,s.portraitDigest,
                renderedOutfit(s),s.hair,s.observer?.id]),true,room.textiles.shop,{
                quiltSurface:room.quiltPhysics.presentation(),poseAt:acceptedPoseAt,
                poseClock:acceptedPoseClock,pending:false,captureSource});
            }
          }
          await renderWork('publishing','Accepted sleeping scene retained; no active physical input');
          await wait(180);continue;
        }
        if(dormantAccepted){
          // Body is the exact retained boundary; independent room islands
          // may continue integrating with that unchanged contact geometry.
          s={...s,clock:dormantAccepted.clock};
        }else if(dormant&&!dormantRequest){
          dormantRequest={key:dormant,digest:s._wardrobeCheckpoint.sha256,clock:s._wardrobeCheckpoint.frameClock};
          // Rebind the admitted material and pose, never accept a possibly
          // partial prior trial or re-propose procedural idle sway.
          drawn=null;invalidateLocalPhysical();
        }
        const current=body.fabricHeld||body.dermisAwake||room.quiltPhysics.viewerActive()?null:scopedIdleKey(s,true);
        if(rejectedIdle&&current!==rejectedIdle.key)rejectedIdle=null;
        if(rejectedIdle?.restored){
          // Retain the exact admitted clock and geometry, never publish the
          // rejected proposal. Independent material islands remain free to
          // advance when they have actual physical work.
          s={...s,clock:rejectedIdle.clock};
          if(!room.quiltPhysics.awake()&&!room.textiles.awake()){
            if(localSession&&output.needsPose()){
              const captureSource=captureSourceFor(s);
              if(captureSource&&acceptedPoseClock===s.clock)output.publish(body,s,JSON.stringify([s.roomRevision,s.portraitDigest,
                renderedOutfit(s),s.hair,s.observer?.id]),true,room.textiles.shop,{
                quiltSurface:room.quiltPhysics.presentation(),poseAt:captureSource.capturedAt??acceptedPoseAt,
                poseClock:acceptedPoseClock,pending:true,captureSource});
            }
            await renderWork('publishing','Accepted material retained after numerical rejection; awaiting changed physical input');
            await wait(180);continue;
          }
        }

        s=await physicalRecovery.sample(s,!drawn,owner=>api('/api/physical-recovery-sample',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(owner)}).then(r=>r.json()));
        s=await restoreWardrobe(s);
        if(!s.physicalRecoveryReconstructed&&!dormantAccepted&&!dormantRequest&&!rejectedIdle?.restored)s=passiveBodyProposal(s);
      }
      await renderWork('preparing',s.physicalRecoveryPending?'Recovering accepted action trajectory':'Preparing current body and garment',!drawn&&workPhase!=='preparing');
      const dressStart=performance.now();if(await measuredWork("wardrobe",dress)===false)return;frameTiming.dressMs=performance.now()-dressStart;
      const d=s.observer;
      replay.expire(d?.id,performance.now());
      if(!s.paused||d||s.shutter||s.viewCapture||s.directArticulation||s.directExpression||
         s.toolContact||s.fabricOperation||body.dermisAwake||room.quiltPhysics.awake()||room.textiles.awake()||s.textileOperation||!drawn||
         s.roomRevision!==lastRevision||start-lastEye>1800||start-lastPhone>850){if(!await measuredWork("simulation",solve)){drawn=null;continue;}}
      else drawn=s;
      if(source&&!presentation)physicalRecovery.accepted(s);
      if(s.physicalRecoveryReconstructed){
        if(dormantRequest&&s.physicalRecoveryRestored&&s.wardrobeCheckpointDigest===dormantRequest.digest){
          dormantAccepted=dormantRequest;dormantRequest=null;
          if(dormantAccepted.cache)wardrobeCache={...dormantAccepted.cache,
            key:JSON.stringify([s.roomRevision,s.physicalEpoch,s.actionId,s.clock,body.wardrobeCheckpointRevision()])};
        }
        if(rejectedIdle&&s.physicalRecoveryRestored&&s.wardrobeCheckpointDigest===rejectedIdle.digest){
          rejectedIdle.restored=true;
          // A cold restore can establish the missing geometry proof, but
          // only while the original full dependency identity still agrees.
          if(rejectedIdle.fullKey===retainedIdleMaterialKey(s))rejectedIdle.key=scopedIdleKey(s,true)??rejectedIdle.key;
          if(rejectedIdle.cache)wardrobeCache={...rejectedIdle.cache,
            key:JSON.stringify([s.roomRevision,s.physicalEpoch,s.actionId,s.clock,body.wardrobeCheckpointRevision()])};
        }
        await wait(1);continue;
      }
      // A historical interval can be shown once all three domains have
      // committed it. It must never consume the current shutter or video.
      if(s.physicalRecoveryPending){
        if(d&&committedReplay===s){
          const receipt=await retainAcceptedCapture(s);
          if(receipt){
            const view={quiltSurface:room.quiltPhysics.presentation(),poseAt:acceptedPoseAt,
              poseClock:acceptedPoseClock,pending:true,captureSource:receipt};
            const published=output.publish(body,s,JSON.stringify([s.roomRevision,s.portraitDigest,
              renderedOutfit(s),s.hair,d.id]),true,room.textiles.shop,view);
            if(!published)await observe(d,{poseAt:acceptedPoseAt,bodyClock:acceptedPoseClock,
              materialPending:true,captureSource:receipt});
          }
        }
        committedReplay=null;
        await wait(0);continue;
      }
      // Sample actual touch once on the authoritative completed geometry.
      // Large archive compression, owner demand and camera ACKs cannot
      // make an otherwise timely measurement miss its admission window.
      if(source&&!presentation){const senseStart=performance.now();void sense(start);frameTiming.tactileMs=performance.now()-senseStart;}
      if(source&&!presentation)await retainAcceptedCapture(s,false,null,!!(s.passiveBodyInterval&&!s.paused&&!s.shutter&&!s.recording&&s.videoFrame==null));
      const active=s.actionId&&!['sleep','wait'].includes(s.action);
      const changed=lastRevision!==s.roomRevision;
      const shutter=s.shutter&&s.actionId!==lastShutter;
      if(d&&['room','follow'].includes(d.lens)&&s.fabric){
        observerPose(d,d.aspect);
        replay.read(s.fabric,d.id,performance.now());
      }
      reportDermis(start);
      let independent=false;const publishStart=performance.now();
      if(captureSourceFor(s)&&s.portraitDigest)try{
        independent=output.publish(body,s,JSON.stringify([s.roomRevision,s.portraitDigest,renderedOutfit(s),s.hair,d?.id]),!!(s.fabric||s.fitMotion||s.action==='adjust'),room.textiles.shop,{quiltSurface:room.quiltPhysics.presentation(),poseAt:acceptedPoseAt,poseClock:acceptedPoseClock,pending:false,captureSource:captureSourceFor(s)});
      }catch(e){output.stop();console.warn(e)}
      frameTiming.publishMs=performance.now()-publishStart;metrics.independent=independent;
      for(const key of exposures.keys())
        if(key!==s.actionId&&key!==s.recording?.id)exposures.delete(key);
      if(s.recording)preserveExposure(s.recording.id,Math.max(0,s.recording.framesRecorded-1),s.recording.lens);
      if(shutter||s.videoFrame!=null)preserveExposure(s.actionId,s.videoFrame??0,s.lens);
      void renderWork('publishing','Accepted scene ready');
      const cameraStart=performance.now();await publishAcceptedFrames({independent:true,shutter:!!(shutter||s.videoFrame!=null),
        observer:!independent&&d&&captureSourceFor(s)?()=>observe(d):null,
        phone:shutter||s.videoFrame!=null||changed||start-lastPhone>=(active?240:850)?()=>camera('phone',start):null,
        eyes:changed||start-lastEye>1800?()=>camera('eyes',start):null,
      });
      frameTiming.cameraMs=performance.now()-cameraStart;const poseStart=performance.now();
      if(localSession&&captureSourceFor(s))await wait(0);
      frameTiming.poseWaitMs=performance.now()-poseStart;
      void senseQuilt();void senseTextiles();
      lastFrameTiming={...frameTiming,totalMs:performance.now()-start,bodyClock:s.clock};
      // Owner stills are prepared independently from their immutable
      // retained accepted sources, never from a later simulation frame.
    }catch(e){
      replay.release();clearScreen();
      const failureKey=source&&!presentation&&terminalPhysicalRejection(e)&&!s.physicalRecoveryReconstructed&&
        !body.fabricHeld&&!body.dermisAwake&&!room.quiltPhysics.viewerActive()?scopedIdleKey(s):null;
      if(failureKey){
        rejectedIdle={key:failureKey,fullKey:retainedIdleMaterialKey(s),digest:s._wardrobeCheckpoint.sha256,clock:s._wardrobeCheckpoint.frameClock,restored:false};
        drawn=null;invalidateLocalPhysical();
        void renderWork('preparing','Numerical proposal rejected; restoring accepted idle source',true);
      }else if(e.name==='AbortError')void renderWork('preparing','Physical owner changed; refreshing current state');
      else void renderWork('error','Renderer operation failed: '+String(e.name||'Error')+': '+String(e.message||'').slice(0,180),true);
      console.warn(e);await wait(500);
    }
    const active=s.actionId&&!['sleep','wait'].includes(s.action);
    const contact=s.fitMotion||s.fitDelta||s.action==='adjust'||s.fabric||s.fabricOperation||
      s.toolContact||s.directArticulation||s.directExpression||body.dermisAwake||room.quiltPhysics.awake()||room.textiles.awake();
    const cadence=contact?50:(active||s.observer)?85:180;
    await wait(Math.max(1,start+cadence-performance.now()));
  }

}
start();

function resetControls(){
  const button=$('#reset-resident'), status=$('#reset-progress');
  const call=async payload=>(await api('/api/memory',{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)
  })).json();
  const check=()=>call({operation:'reset-status'});
  const marker='room-reset-ticket';
  async function watch(ticket){
    button.disabled=true;
    status.textContent='Resetting the selected categories…';
    for(let n=0;sessionStorage.getItem(marker)===ticket;n++){
      await wait(1500);
      let job;
      try{job=await check()}catch{
        if(n>8)status.textContent='Reconnecting to The Room…';
        continue;
      }
      if(job.ticket===ticket&&job.status==='model'){
        status.textContent='History cleared. The Room is online. Waiting for the model to restart…';
        continue;
      }
      if(job.ticket!==ticket&&n>10){
        sessionStorage.removeItem(marker);
        status.textContent='Reset request could not be verified.';
        button.disabled=false;
        return;
      }
      if(job.ticket!==ticket || job.status==='pending')continue;
      sessionStorage.removeItem(marker);
      if(job.status==='complete'){
        sessionStorage.setItem('room-reset-done','1');
        location.reload();
        return;
      }
      status.textContent='Reset failed. Some data may remain. Check the Mac and retry.';
      button.disabled=false;
      return;
    }

  }
  const dialog=$('#reset-dialog'),form=$('#reset-form'),submit=$('#reset-confirm');
  const choices=()=>Array.from(form.querySelectorAll('input[name="reset-category"]:checked'),e=>e.value);
  button.onclick=()=>{form.reset();submit.disabled=true;dialog.showModal();sizeEditor();};
  form.onchange=()=>{submit.disabled=!choices().length;};
  $('#reset-cancel').onclick=()=>dialog.close();
  form.onsubmit=async e=>{
    e.preventDefault();
    const selected=choices();
    if(!selected.length)return;
    if(!confirm('Permanently reset the checked categories? This cannot be undone.'))return;
    dialog.close();
    button.disabled=true;
    let ticket;
    try{
      const job=await check();
      ticket=['pending','model'].includes(job.status)?job.ticket:job.challenge;
      if(!ticket)throw Error();
      sessionStorage.setItem(marker,ticket);
      if(!['pending','model'].includes(job.status)){
        const result=await call({operation:'reset-resident',confirm:ticket,selected});
        if(result.status!=='pending'){
          sessionStorage.removeItem(marker);
          ticket=null;
          throw Error();
        }
      }
    }catch{
      if(!ticket){
        status.textContent='Reset could not start. Refresh and try again.';
        button.disabled=false;
        return;
      }
    }
    await watch(ticket);
  };
  const pending=sessionStorage.getItem(marker);
  if(pending)void watch(pending);
  if(sessionStorage.getItem('room-reset-done')){
    sessionStorage.removeItem('room-reset-done');
    status.textContent='Reset complete. Selected categories cleared.';
    setTimeout(()=>$('[data-tab="memory"]').click(),0);
  }
}

function layoutControls(){
  const workspace=$('#workspace'),world=$('#world'),tools=$('#workspace > aside');
  const buttons=[...document.querySelectorAll('#room-layout button')];
  const pref='room.workspace.layout';
  function select(mode){
    if(!buttons.some(b=>b.dataset.layout===mode))mode='split';
    const wasHidden=world.hidden;
    if(mode==='tools'&&!$('#fabric-plane').hidden)$('#fabric-done').click();
    if(mode==='scene'&&!$('#style-panel').hidden)$('#style-close').click();
    workspace.dataset.layout=mode;
    world.hidden=mode==='tools';
    tools.hidden=mode==='scene';
    buttons.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.layout===mode)));
    gallery.setActive(!tools.hidden&&tab==='roll');
    training.setActive(!tools.hidden&&tab==='training');
    if(wasHidden!==world.hidden)world.dispatchEvent(new Event('roomvisibility'));
    try{localStorage.setItem(pref,mode)}catch{}
  }
  for(const b of buttons)b.onclick=()=>select(b.dataset.layout);
  // Reveal any pane needed by a tool launched from the persistent header.
  $('#style-toggle').addEventListener('click',()=>{if(tools.hidden)select('split')},true);
  for(const id of ['#fabric-toggle','#dermis-toggle','#dermis-contrast','#fit-now']){
    $(id).addEventListener('click',()=>{if(world.hidden)select('split')},true);
  }
  let saved;
  try{saved=localStorage.getItem(pref)}catch{}
  select(saved);
}

function modelLogControls(){
  const modal=$('#llm-log'),picker=$('#log-picker'),out=$('#log-content'),status=$('#log-state');
  const save=$('#log-save'),raw=$('#log-raw'),refresh=$('#log-refresh');
  let calls=[],field='request',exact=false,revision=0,session=0;
  const call=async(args={})=>(await api('/api/memory',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({operation:'model-log',...args})})).json();
  const label=c=>[new Date(c.started*1000).toLocaleString(),c.kind,
    c.error|| (c.elapsed==null?'Running':c.status+' · '+c.elapsed+' ms')].join(' · ');
  async function read(c,field,valid){
    const length=field==='request'?c.inputBytes:c.outputBytes;
    if(length==null)return null;
    const data=new Uint8Array(length);
    for(let offset=0;offset<length;){
      if(!valid())throw Error('Cancelled');
      const r=await call({id:c.id,field,offset});
      if(!r.bytes)throw Error('Expired');
      const bytes=atob(r.bytes);
      for(let i=0;i<bytes.length;i++)data[offset++]=bytes.charCodeAt(i);
    }
    return new TextDecoder().decode(data);
  }
  function readable(text){
    try{
      return JSON.stringify(JSON.parse(text),(k,v)=>{
        if(typeof v!=='string')return v;
        if(v.startsWith('data:image/'))return '[Image embedded · switch to Raw for full data]';
        if(k==='content'||k==='text'){
          try{return JSON.parse(v)}catch{}
        }
        return v;
      },2);
    }catch{return text}
  }
  async function show(){
    const ticket=++revision,valid=()=>ticket===revision&&modal.open;
    const c=calls.find(c=>String(c.id)===picker.value);
    out.textContent='';
    if(!c){status.textContent='No calls recorded yet. Refresh after the next model request.';return}
    status.textContent='Loading…';
    try{
      const text=await read(c,field,valid);
      if(!valid())return;
      status.textContent=c.model+' · '+(c.inputBytes||0)+' bytes in · '+(c.outputBytes||0)+' bytes out'+
        (c.error?' · '+c.error:'')+(c.status?' · HTTP '+c.status:'');
      out.textContent=text==null?(c.error?'No response body received.':'Waiting for response. Refresh to check.'):
        exact?text:readable(text);
      out.scrollTop=0;
    }catch{if(valid())status.textContent='Could not load this entry. Refresh the list.'}
  }
  async function load(){
    const current=++session;
    ++revision;
    refresh.disabled=true;
    save.disabled=true;
    status.textContent='Loading calls…';
    try{
      const previous=picker.value, result=await call();
      if(current!==session)return;
      calls=result.calls;
      picker.replaceChildren(...calls.map(c=>new Option(label(c),String(c.id))));
      if(calls.some(c=>String(c.id)===previous))picker.value=previous;
      save.disabled=!calls.length;
      void show();
    }catch{if(current===session)status.textContent='Unable to load the LLM log.'}
    finally{if(current===session)refresh.disabled=false}
  }

  function choose(next){
    field=next;
    $('#log-in').setAttribute('aria-pressed',String(next==='request'));
    $('#log-out').setAttribute('aria-pressed',String(next==='response'));
    void show();
  }
  $('#open-log').onclick=()=>{modal.showModal();void load()};
  $('#log-close').onclick=()=>modal.close();
  modal.onclose=()=>{
    ++session;++revision;calls=[];picker.replaceChildren();out.textContent=status.textContent='';
    save.textContent='Save JSONL';
  };
  refresh.onclick=load;
  picker.onchange=show;
  $('#log-in').onclick=()=>choose('request');
  $('#log-out').onclick=()=>choose('response');
  raw.onclick=()=>{
    exact=!exact;
    raw.setAttribute('aria-pressed',String(exact));
    void show();
  };
  save.onclick=async()=>{
    const current=session,valid=()=>modal.open&&session===current;
    refresh.disabled=save.disabled=true;
    try{
      const lines=[];
      for(const c of [...calls].reverse()){
        save.textContent=(lines.length+1)+' / '+calls.length;
        const request=await read(c,'request',valid),response=await read(c,'response',valid);
        if(!valid())return;
        lines.push(new Blob([JSON.stringify({...c,request,response})+'\n']));
      }
      const a=document.createElement('a');
      a.download='Room-LLM-'+Date.now()+'.jsonl';
      const href=URL.createObjectURL(new Blob(lines,{type:'application/x-ndjson'}));
      a.href=href;document.body.append(a);a.click();a.remove();
      setTimeout(()=>URL.revokeObjectURL(href),60000);
    }catch{if(valid())status.textContent='Export incomplete. Refresh and try again.'}
    finally{
      if(valid()){
        save.textContent='Save JSONL';
        refresh.disabled=save.disabled=false;
      }
    }
  };
}
