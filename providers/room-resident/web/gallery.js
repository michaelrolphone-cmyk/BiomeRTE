import {drawAdapterRows} from './training.js';
// Media stays in authenticated requests. Neither access keys nor private URLs
// appear in the DOM, and leaving a view releases its images and video.
const $=id=>document.getElementById(id);
const valid=id=>typeof id==='string' && /^[a-f0-9]{32}$/.test(id);
// getRandomValues also works on Android's non-secure LAN contexts; randomUUID is secure-context-only.
export const mediaRequestId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
const day=new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',year:'numeric'});
const clock=new Intl.DateTimeFormat(undefined,{hour:'numeric',minute:'2-digit'});
const title=item=>item.variant==='view-capture'?'3D view capture':item.variant==='photorealistic'?(item.pipelineFinal?'Photorealistic '+item.kind:item.actualVideoBackend==='rented-wan'?(item.anchorInferenceVerified?'Wan VACE '+item.referenceMotion+'-anchored video':item.referenceReceipt?'Wan VACE reference-guided video':'Wan video-to-video test'):item.checkpointSteps?'MFLUX checkpoint '+item.checkpointSteps+' test':'MFLUX photorealistic copy'):item.kind==='video'?'Video':item.lens==='front'?'Selfie':'Photo';
const lens=item=>item.lens==='front'?'Front':'Rear';
export function promptOverride(baseline,text,includeTrigger){
  return baseline&&text===baseline.text&&includeTrigger===baseline.includeTrigger?{}:{promptText:text,includeTrigger};
}
const pending=item=>item.status==='queued'||item.status==='rendering';
export const mediaVariants=item=>item.variants||{raw:!!(item.preRender||item.rawOnly),rendered:!item.rawOnly&&item.variant!=='photorealistic',result:item.variant==='photorealistic'};
export const mainVariant=item=>{const v=mediaVariants(item);return v.result?'result':v.rendered?'rendered':'raw'};
export const variantLabel=(item,variant)=>variant==='result'?'inference result':variant==='raw'?(item.kind==='video'?'unrendered recording':'raw photo'):(item.kind==='video'?(item.rayKeyframes?'video preview with ray-traced keyframes':'ray-traced video'):'lighting-pass photo');
const paired=item=>mediaVariants(item).raw&&mediaVariants(item).rendered;

const transforming=job=>['queued','waiting','running'].includes(job.status);
const sampleLabel=item=>item.renderSamples?' · '+item.renderSamples+' ray samples':'';
const videoBackendLabel=value=>({'local':'Mac Z-Image','rented-cuda':'Rented CUDA Z-Image','rented-wan':'Rented native Wan'}[value]||'');
const renderLabel=item=>item.rayKeyframes?'Video preview · '+item.rayKeyframes.length+' ray-traced keyframes':item.autoPipelineJob?'Lighting pass':'Ray-traced';
function appearanceLabel(item){
  const receipt=item.keyframeReceipt;
  if(!Number.isInteger(receipt?.identityIndex))return item.referenceReceipt?' · appearance reference'+(item.referenceReceipt.checkpointSteps?' checkpoint '+item.referenceReceipt.checkpointSteps:''):'';
  const rows=receipt.keyframes||[], retried=rows.filter(r=>r.retried).length, warnings=rows.filter(r=>r.appearanceWarning).length;
  const reference=receipt.configuration?.identityFaceVisible?'reference frame '+(receipt.identityIndex+1):'first-frame reference (no clear face)';
  return ' · '+reference+(retried?' · keyframes retried '+retried:'')+(warnings?' · appearance warnings '+warnings:'');
}
const transformLabel=item=>(item.sourceVariant==='raw'?'From raw shutter preview':item.rayKeyframes?'From '+item.rayKeyframes.length+' ray-traced keyframes':'From ray-traced image'+sampleLabel(item))+(item.checkpointSteps?' · checkpoint '+item.checkpointSteps:'')+(item.actualVideoBackend?' · '+videoBackendLabel(item.actualVideoBackend):'')+appearanceLabel(item);
const mediaPath=id=>'/api/roll/'+id;
function duration(item){
  const seconds=Math.round(item.frames/item.fps);
  return Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');
}
// Keep preview, physical verification and model time separate. An empty
// legacy receipt supplies no basis for a physical quality claim.
export function exposureDetail(item,variant){
  if(item.physicalStatus==='unresolved')return 'Physical refinement unresolved';
  if(variant==='raw')return item.physicalStatus?'Original shutter · unrefined':'';
  const parts=[];
  const receipt=item.physicalReceipt;
  if(item.sourcePhysicalStatus==='incomplete')parts.push('Source ray used exact shutter geometry · refinement incomplete');
  if(receipt?.status==='incomplete'){
    parts.push(receipt.reason==='deadline'?'Physical refinement timed out · exact shutter geometry':receipt.reason==='ray-reserve'?'Physical refinement bounded for ray pass · exact shutter geometry':'Physical refinement incomplete · exact shutter geometry');
    if(Number.isFinite(receipt.refinementBudgetMs))parts.push('Physics budget '+(receipt.refinementBudgetMs/1000).toFixed(0)+' s');
    if(Number.isFinite(receipt.renderMs))parts.push('Rays '+(receipt.renderMs/1000).toFixed(2)+' s');
  }
  if(receipt?.status==='resolved'&&receipt.frames?.length){
    parts.push(item.kind==='video'?receipt.frames.length+' refined keyframes':'Physically refined');
    const held=receipt.frames.filter(row=>row.reused).length;
    if(held)parts.push(held+' held');
    if(Number.isFinite(receipt.refinementMs))parts.push('Physics '+(receipt.refinementMs/1000).toFixed(2)+' s');
    if(Number.isFinite(receipt.renderMs))parts.push('Rays '+(receipt.renderMs/1000).toFixed(2)+' s');
  }else if(item.physicalStatus&&pending(item))parts.push('Awaiting physical verification');
  if(Number.isFinite(item.inferenceMs))parts.push('Inference '+(item.inferenceMs/1000).toFixed(2)+' s');
  else if(item.keyframeReceipt?.keyframes?.length&&item.keyframeReceipt.keyframes.every(r=>Number.isFinite(r.inferenceMs))){
    const ms=item.keyframeReceipt.keyframes.reduce((total,row)=>total+row.inferenceMs,0);
    parts.push('Keyframe inference '+(ms/1000).toFixed(2)+' s');
  }
  return parts.join(' · ');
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
  if(!video&&job.photoBackend){parts.push(job.executionBackend==='rented'?'Rented CUDA Z-Image':'Mac Z-Image');if(job.remoteFailure&&job.actualPhotoBackend==='local')parts.push('Mac fallback');if(job.remoteGPU&&job.executionBackend==='rented')parts.push(job.remoteGPU)}
  if(video&&job.videoBackend){parts.push(videoBackendLabel(job.actualVideoBackend||job.videoBackend));if(job.remoteFailure&&job.actualVideoBackend==='local')parts.push('Mac fallback');}
  if((job.actualVideoBackend||job.videoBackend)==='rented-wan'){
    parts.push(job.appearanceKeyframes?'Depth + Z-Image keyframes'+appearanceLabel(job):job.productionVideo?'Depth + Z-Image reference':'Native RGB video (no Z-Image adapter)');
  }else parts.push(job.useControls?'Depth + pose':'RGB-only');
  if(video)parts.push((p.framesCompleted??job.stepsCompleted??0)+'/'+(p.framesTotal??job.totalSteps??0)+' frames');
  if(Number.isFinite(p.denoiseTotal))parts.push((video?'Current frame: ':'')+'step '+p.denoiseCompleted+'/'+p.denoiseTotal);
  else if(!video&&job.status==='running'&&Number.isFinite(job.totalSteps))parts.push((job.stepsCompleted||0)+'/'+job.totalSteps+' steps');
  if(Number.isFinite(p.lastLogAt)){const age=Math.max(0,Math.round(now-p.lastLogAt));parts.push('Last output '+(age<60?age+'s':Math.floor(age/60)+'m')+' ago')}
  if(Number.isFinite(p.etaSeconds)&&job.status==='running')parts.push('~'+Math.ceil(p.etaSeconds/60)+' min remaining');
  if(Number.isFinite(p.nativeDenoiseStep))parts.push('Native window '+(p.nativeWindowStart+1)+'–'+p.nativeWindowEnd+' · step '+p.nativeDenoiseStep);
  if(Number.isFinite(job.remoteComputeCostEstimate))parts.push('Estimated rental compute $'+job.remoteComputeCostEstimate.toFixed(3));
  if(job.remoteFailure&&!(job.stage||'').includes(job.remoteFailure))parts.push('Rental failure: '+job.remoteFailure);
  if(job.error)parts.push(job.error);
  return parts.join(' · ');
}

function transformTitle(job){
  const media=job.transformKind==='video'?(job.sampleOneSecond?'Video sample':'Video'):'Photo';
  return media+(job.autoPipeline?' final inference · ':' inference · ')+(job.sourceVariant==='raw'?'Unrendered':job.sourceVariant==='result'?'Photorealistic input':job.rayKeyframes?'Ray-traced keyframes':'Ray-traced');
}

// "Created with" refers only to the selected saved result. Never use
// current Training controls or the next transform's draft here.
const unknown='Unknown (not recorded)';
const shown=v=>v===null||v===undefined?unknown:v===''?'None':typeof v==='boolean'?(v?'Yes':'No'):String(v);
const pair=(parent,label,value)=>{
  const dt=document.createElement('dt'),dd=document.createElement('dd');
  dt.textContent=label;dd.textContent=shown(value);parent.append(dt,dd);
};
const heading=(parent,tag,text)=>{
  const e=document.createElement(tag);e.textContent=text;parent.append(e);return e;
};
function provenanceAdapters(parent,layers,evidence){
  heading(parent,'h4','LoRAs used');
  heading(parent,'p',evidence||'Adapter order not recorded');
  if(!Array.isArray(layers)){heading(parent,'p',unknown);return}
  if(!layers.length){heading(parent,'p','None');return}
  const list=document.createElement(layers.every(v=>Number.isInteger(v.order))?'ol':'ul');list.className='provenance-layers';
  for(const layer of layers){
    const li=document.createElement('li');
    heading(li,'h5',layer.name||layer.appliedFilename||layer.role||'Unidentified adapter');
    const dl=document.createElement('dl');
    if(layer.kind==='trained'){
      pair(dl,'Training run ID',layer.runId);pair(dl,'Model family ID',layer.trainingModelId);
      pair(dl,'Trained version',layer.trainingModelVersion);
      pair(dl,'Checkpoint',layer.checkpointStep??(layer.versionKind==='final'?'Final exported adapter':null));
      if(layer.modelId)pair(dl,'Saved model selection',layer.modelId);
    }else if(layer.kind==='imported'){
      pair(dl,'Imported adapter ID',layer.adapterId);pair(dl,'Repository',layer.repository);pair(dl,'Revision',layer.revision);
    }else if(layer.appliedFilename)pair(dl,'Applied file',layer.appliedFilename);
    pair(dl,'Weight',layer.weight);pair(dl,'Trigger',layer.trigger);
    pair(dl,'SHA-256',layer.sha256);
    if(layer.hashEvidence)pair(dl,'Hash evidence',layer.hashEvidence);
    if(layer.appliedFilename&&layer.kind!=='unknown')pair(dl,'Applied file',layer.appliedFilename);
    li.append(dl);list.append(li);
  }
  parent.append(list);
}
function provenanceText(parent,label,value){
  heading(parent,'h4',label);
  const p=document.createElement('pre');p.textContent=shown(value);parent.append(p);
}
export function renderInferenceProvenance(panel,result){
  if(!panel)return;
  panel.replaceChildren();panel.hidden=!result||result.schema!==1;
  if(panel.hidden)return;
  const details=document.createElement('details');details.open=true;
  heading(details,'summary','Inference settings used to create this result');
  heading(details,'p',result.status==='frozen'?'Frozen with the saved result.':result.status==='recovered'?'Recovered from its saved original job, result and worker receipts. Unrecorded values are unknown.':'Only the surviving result receipt is available. Unrecorded values are unknown.');
  const origin=document.createElement('dl');
  pair(origin,'Result ID',result.resultId);pair(origin,'Source capture ID',result.sourceCaptureId);
  pair(origin,'Source variant',result.sourceVariant);
  if(result.remoteGPU)pair(origin,'Rented GPU',result.remoteGPU);
  if(result.remoteFramesCompleted!=null)pair(origin,'Rented frames recorded',result.remoteFramesCompleted);
  if(result.remoteFallback)pair(origin,'Rental fallback receipt',result.remoteFallback);
  details.append(origin);
  for(const stage of result.stages||[]){
    const section=document.createElement('section');section.className='provenance-stage';
    heading(section,'h3',stage.label||'Inference stage');
    const dl=document.createElement('dl');
    pair(dl,'Model',stage.model);pair(dl,'Base repository',stage.baseRepository);pair(dl,'Base revision',stage.baseRevision);
    pair(dl,'Runtime version',stage.runtimeVersion);pair(dl,'Quantization',stage.quantization==null?null:stage.quantization+'-bit');
    if(stage.precision!=null)pair(dl,'Precision',stage.precision);
    pair(dl,'Actual backend',stage.backend);if(stage.backendEvidence)pair(dl,'Backend evidence',stage.backendEvidence);
    if(stage.requestedBackend!=null)pair(dl,'Requested backend',stage.requestedBackend);
    pair(dl,'Output resolution',stage.width!=null&&stage.height!=null?stage.width+' × '+stage.height:null);
    if(stage.sourceWidth!=null&&stage.sourceHeight!=null)pair(dl,'Source resolution',stage.sourceWidth+' × '+stage.sourceHeight);
    if(stage.frames!=null)pair(dl,'Frames',stage.frames);if(stage.fps!=null)pair(dl,'Frame rate',stage.fps+' fps');
    if(stage.sourceFrameStart!=null)pair(dl,'Source start frame',stage.sourceFrameStart);
    pair(dl,'Seed',stage.seed);if(stage.savedJobSeed!=null&&stage.seed==null)pair(dl,'Saved job seed (stage seed unverified)',stage.savedJobSeed);
    if(stage.seedPolicy)pair(dl,'Seed policy',stage.seedPolicy);
    pair(dl,'Configured denoise steps',stage.configuredSteps);
    pair(dl,'Actual completed denoise steps',stage.actualSteps!=null?stage.actualSteps+(stage.stepScope?' '+stage.stepScope:''):null);
    if(stage.actualSteps==null&&stage.observedCompletedDenoiseCounts?.length)pair(dl,'Completed counts observed in log',stage.observedCompletedDenoiseCounts.join(', '));
    pair(dl,'Image strength',stage.strength);pair(dl,'Guidance scale',stage.guidance);
    if(stage.conditioningScale!=null)pair(dl,'Conditioning scale',stage.conditioningScale);
    if(stage.scheduler!=null)pair(dl,'Scheduler',stage.scheduler);
    pair(dl,'Controls used',Array.isArray(stage.controls)?(stage.controls.length?stage.controls.join(', '):'None'):null);
    if(stage.controls?.includes('depth'))pair(dl,'Depth strength',stage.depthStrength);
    if(stage.controls?.includes('pose'))pair(dl,'Pose strength',stage.poseStrength);
    if(stage.controlRevision)pair(dl,'Control model revision',stage.controlRevision);
    if(stage.temporalStrength!=null)pair(dl,'Temporal strength',stage.temporalStrength);
    if(stage.motionMode)pair(dl,'Motion conditioning',stage.motionMode);
    if(stage.inferenceSeconds!=null)pair(dl,'Recorded inference seconds',stage.inferenceSeconds);
    if(stage.generationTimeSeconds!=null)pair(dl,'Recorded generation seconds',stage.generationTimeSeconds);
    if(stage.lorasBaked!=null)pair(dl,'LoRA baking recorded',stage.lorasBaked);
    if(stage.bakedUpdatePercent!=null)pair(dl,'Recorded baked LoRA update',stage.bakedUpdatePercent+'%');
    pair(dl,'Effective trigger prefix',stage.triggerPrefix);
    if(stage.referenceJobId)pair(dl,'Reference job ID',stage.referenceJobId);
    if(stage.referenceImageSha256)pair(dl,'Reference image SHA-256',stage.referenceImageSha256);
    if(stage.referenceInferenceVerified!=null)pair(dl,'Reference inference verified',stage.referenceInferenceVerified);
    if(stage.keyframeReceiptDigest)pair(dl,'Keyframe receipt digest',stage.keyframeReceiptDigest);
    if(stage.keyframes?.length)pair(dl,'Appearance keyframes recorded',stage.keyframes.length);
    if(stage.keyframeInferenceVerified!=null)pair(dl,'Keyframe inference verified',stage.keyframeInferenceVerified);
    section.append(dl);
    provenanceAdapters(section,stage.adapters,stage.adapterOrderEvidence);
    if(stage.savedSelectedAdapters?.length){
      heading(section,'h4','Saved selections — actual identity mapping incomplete');
      const ul=document.createElement('ul');
      for(const row of stage.savedSelectedAdapters)heading(ul,'li',[row.name||row.modelId||row.runId||row.adapterId||'Unidentified selection','weight '+shown(row.weight),row.checkpointStep!=null?'checkpoint '+row.checkpointStep:''].filter(Boolean).join(' · '));
      section.append(ul);
    }
    if(stage.executionVersions?.length){
      heading(section,'p',stage.executionNote);
      for(const [i,version] of stage.executionVersions.entries()){
        heading(section,'h4','Recorded execution '+(i+1));
        const vd=document.createElement('dl');
        pair(vd,'Base revision',version.baseRevision);pair(vd,'Configured steps',version.configuredSteps);pair(vd,'Seed',version.seed);pair(vd,'Strength',version.strength);
        section.append(vd);provenanceAdapters(section,(version.adapterLayers||[]).map((r,n)=>({...r,kind:'unknown',name:r.file,weight:r.scale,order:n+1})),'Actual recorded layer files');
      }
    }
    provenanceText(section,'Effective generation prompt',stage.prompt);
    if(stage.promptText!=null&&stage.promptText!==stage.prompt)provenanceText(section,'Configured prompt text',stage.promptText);
    if(stage.sceneDescription!=null)provenanceText(section,'Scene description',stage.sceneDescription);
    if(stage.negativePrompt!=null)provenanceText(section,'Negative prompt',stage.negativePrompt);
    details.append(section);
  }
  if(result.rayReceipt){
    const ray=document.createElement('section');ray.className='provenance-stage';heading(ray,'h3','Recorded ray-tracing configuration');
    const dl=document.createElement('dl'),r=result.rayReceipt;
    pair(dl,'Backend',result.rayBackend);pair(dl,'Device',r.device);pair(dl,'Resolution',Array.isArray(r.resolution)?r.resolution.join(' × '):null);
    pair(dl,'Samples',r.samples);pair(dl,'Quality',r.quality);pair(dl,'Max bounces',r.maxBounces);
    for(const [label,key] of [['Diffuse bounces','diffuseBounces'],['Glossy bounces','glossyBounces'],['Transmission bounces','transmissionBounces'],['Adaptive threshold','adaptiveThreshold'],['Denoise','denoise'],['Denoise prefilter','denoisePrefilter']])if(r[key]!=null)pair(dl,label,r[key]);
    ray.append(dl);details.append(ray);
  }
  panel.append(details);
}

export function mountGallery(api){
  const roll=$('roll'), grid=$('roll-grid'), status=$('roll-status'), empty=$('roll-empty');
  const workPanel=$('roll-work'),workSummary=$('roll-work-summary'),workList=$('roll-work-list'),mediaWork=$('media-work');
  const dialog=$('media-dialog'), photo=$('media-photo'), video=$('media-video'), stage=$('media-stage');
  let provenancePanel=$('media-inference-provenance');
  if(!provenancePanel){provenancePanel=document.createElement('section');provenancePanel.id='media-inference-provenance';provenancePanel.className='inference-provenance';provenancePanel.hidden=true;
    $('media-meta').after(provenancePanel)}
  const zoom=$('media-zoom'), save=$('media-save'), controls=$('media-controls'), retry=$('media-retry'), progress=$('media-progress');
  const quality=$('media-quality'), notice=$('media-status'), placeholder=$('media-placeholder'), reload=$('media-refresh');
  const checkpointNow=$('media-checkpoint-now'),checkpointTest=$('media-checkpoint-test'),transform=$('media-transform'),transformResult=$('media-transform-result'),transformLocal=$('media-transform-local'),transformRent=$('media-transform-rent'),transformResume=$('media-transform-resume'),transformStatus=$('media-transform-status'),loraLabel=$('media-lora-label'),lora=$('media-lora');
  const promptPanel=$('media-prompt-panel'),promptText=$('media-prompt-text'),promptTrigger=$('media-prompt-trigger'),promptPreview=$('media-prompt-preview'),promptSave=$('media-prompt-save'),promptStatus=$('media-prompt-status'),usedPrompt=$('media-used-prompt'),deleteButton=$('media-delete');
  const inferenceControls=$('media-inference-controls'),useControls=$('media-use-controls'),controlStatus=$('media-control-status'),depthStrength=$('media-depth-strength'),poseStrength=$('media-pose-strength');
  const prioritizeButton=$('media-prioritize');
  const videoTest=$('media-video-test'),videoSource=$('media-video-source'),videoTemporal=$('media-video-temporal'),videoSummary=$('media-video-summary'),videoSample=$('media-video-sample'),videoFull=$('media-video-full'),videoBackend=$('media-video-backend'),rayTest=$('media-ray-test'),rayFirst=$('media-video-ray-first'),rayQuality=$('media-video-ray-quality'),raySamples=$('media-video-ray-samples'),rayScale=$('media-video-ray-scale');
  const tiles=new Map();
  let active=false, listTimer, listTicket=0, session;


  const sharedLoras=$('media-shared-loras');
  const photoInference=$('media-photo-inference'),photoSource=$('media-photo-source'),photoBackend=$('media-photo-backend'),photoBackendNote=$('media-photo-backend-note');
  function photoChoices(item,original=null){
    const out=[];
    function add(src,prefix=''){
      if(!src||src.kind!=='photo'||src.status==='cancelled')return;
      const variants=mediaVariants(src);
      if(variants.raw)out.push({id:src.id,variant:'raw',item:src,label:prefix+'Raw shutter preview'});
      if(src.status==='ready'&&variants.rendered)out.push({id:src.id,variant:'rendered',item:src,label:prefix+'Ray-traced photo'});
      if(src.status==='ready'&&variants.result)out.push({id:src.id,variant:'result',item:src,label:prefix+'Photorealistic result'});
    }
    add(item);if(original&&original.id!==item.id)add(original,'Original — ');
    return out;
  }
  const choiceKey=o=>o.id+':'+o.variant;
  function currentPhotoChoice(view,item){
    const options=photoChoices(item,view.originalItem);
    if(!options.length)return null;
    const selected=options.find(o=>choiceKey(o)===view.photoChoiceKey)||
      options.find(o=>o.id===item.id&&o.variant===view.variant)||
      options.find(o=>o.id===item.id&&o.variant===mainVariant(item))||options[0];
    view.photoChoiceKey=choiceKey(selected);
    if(photoSource){
      const sig=JSON.stringify(options.map(o=>[choiceKey(o),o.label]));
      if(view.photoChoiceSignature!==sig){view.photoChoiceSignature=sig;photoSource.replaceChildren(...options.map(o=>{const el=document.createElement('option');el.value=choiceKey(o);el.textContent=o.label;return el}))}
      photoSource.value=view.photoChoiceKey;
    }
    return selected;
  }
  async function getOriginalPhoto(view,item){
    if(!photoSource||!valid(item.sourceCaptureId)||item.sourceCaptureId===item.id||view.originalRequested)return;
    view.originalRequested=true;
    try{const original=await (await api(mediaPath(item.sourceCaptureId))).json();if(session===view&&original?.id===item.sourceCaptureId){view.originalItem=original;showTransform(view,item)}}
    catch{} // The current result remains a valid explicit source if its original was deleted.
  }
  if(photoSource)photoSource.onchange=()=>{if(session?.item){session.photoChoiceKey=photoSource.value;showTransform(session,session.item)}};
  if(photoBackend)photoBackend.onchange=()=>{if(session?.item){session.photoBackend=photoBackend.value;showTransform(session,session.item)}};

  const adapterPanel=$('media-adapter-panel'),adapterOverride=$('media-adapter-override'),adapterEditor=$('media-adapter-editor'),adapterRows=$('media-adapter-rows'),adapterModel=$('media-adapter-model'),adapterAdd=$('media-adapter-add'),adapterStatus=$('media-adapter-status');
  function drawManualStack(view){
    if(!adapterPanel||session!==view||!view.manualStack)return;
    const {settings,catalog,rows}=view.manualStack,modelOptions=settings.defaultModelOptions||[];
    adapterOverride.checked=!!view.overrideStack;adapterEditor.hidden=!view.overrideStack;
    adapterStatus.textContent=view.overrideStack?'This job only — edits are frozen when queued.':'Uses current saved Training LoRA stack.';
    drawAdapterRows(adapterRows,rows,{catalog,modelOptions,model:settings.defaultModel||'auto',change:updatePromptPreview,redraw:()=>drawManualStack(view)});
    const options=[...modelOptions.filter(x=>!['auto','base'].includes(x.value)),...catalog.filter(x=>x.status==='ready').map(x=>({value:'imported:'+x.id,label:'Imported — '+x.filename}))];
    const old=adapterModel.value;adapterModel.replaceChildren(...options.map(x=>{const o=document.createElement('option');o.value=x.value;o.textContent=x.label;return o}));if(options.some(x=>x.value===old))adapterModel.value=old;adapterAdd.disabled=!options.length;
    updatePromptPreview();
  }
  async function loadManualStack(view){
    if(view.manualStack||view.stackLoading)return;
    view.stackLoading=true;adapterOverride.checked=false;adapterEditor.hidden=true;adapterOverride.disabled=true;adapterStatus.textContent='Loading saved Training stack…';
    try{const [settings,catalog]=await Promise.all(['/api/lora/settings','/api/lora'].map(async p=>(await api(p)).json()));if(session!==view)return;
      const rows=settings.adapterStack||[{kind:'primary',scale:settings.trainedAdapterWeight??1,enabled:true},...(settings.importedLoras||[]).map(v=>({kind:'imported',id:v.id,scale:v.scale,enabled:true}))];
      view.manualStack={settings,catalog,rows:structuredClone(rows)};adapterOverride.disabled=false;drawManualStack(view);
    }catch(e){if(session===view)adapterStatus.textContent='Could not load stack; uses saved Training settings. '+e.message}
    finally{view.stackLoading=false}
  }
  if(adapterOverride){adapterOverride.onchange=()=>{if(session?.manualStack){session.overrideStack=adapterOverride.checked;drawManualStack(session)}};adapterAdd.onclick=()=>{if(!session?.manualStack||!adapterModel.value)return;const value=adapterModel.value;session.manualStack.rows.push(value.startsWith('imported:')?{kind:'imported',id:value.slice(9),enabled:true,scale:1}:{kind:'trained',model:value,enabled:true,scale:1});drawManualStack(session)};}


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
    if(!tile.visible||!paired(tile.item)||tile.item.kind==='video'||tile.rawRequest)return;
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
    if(tile.request||tile.item.preRender&&tile.item.status!=='ready'||tile.item.kind==='video'&&mainVariant(tile.item)==='raw')return;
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
    const pair=document.createElement('div'),rawWrap=document.createElement('div'),mainWrap=document.createElement('div'),rawButton=document.createElement('button'),rawImage=document.createElement('img'),rawFrame=document.createElement('span'),rawCaption=document.createElement('span'),transformBadge=document.createElement('span');
    entry.className='roll-entry';pair.className='roll-source-pair';rawButton.type='button';rawButton.className='roll-raw-tile';rawButton.setAttribute('aria-label','Open raw shutter preview');rawButton.setAttribute('aria-haspopup','dialog');rawButton.onclick=()=>open(item.id,'raw');rawImage.hidden=true;rawImage.alt='';rawImage.decoding='async';rawFrame.className='roll-frame';rawFrame.append(rawImage);rawCaption.className='roll-caption';rawCaption.textContent=(item.kind==='video'?'Unrendered recording':'Raw')+' · '+clock.format(item.created*1000);rawButton.append(rawFrame,rawCaption);transformBadge.className='roll-transform-state';
    const cancel=document.createElement('button');
    cancel.className='roll-cancel';cancel.type='button';cancel.textContent='×';
    cancel.setAttribute('aria-label','Cancel queued '+title(item).toLowerCase());
    cancel.title='Cancel queued render';cancel.hidden=item.status!=='queued';
    button.className='roll-tile';
    button.dataset.id=item.id;
    button.setAttribute('aria-haspopup','dialog');
    button.onclick=()=>open(item.id,mainVariant(tiles.get(item.id).item)==='raw'?'raw':'rendered');
    image.hidden=true;image.alt='';image.decoding='async';
    const frame=document.createElement('span'),badge=document.createElement('span');
    const state=document.createElement('span'),caption=document.createElement('span');
    frame.className='roll-frame';badge.className='roll-video';
    state.className='roll-state';caption.className='roll-caption';
    if(item.kind==='video')badge.textContent='▶ '+duration(item);
    frame.append(image,badge,state);
    caption.textContent=item.variant==='photorealistic'?transformLabel(item):item.preRender?renderLabel(item)+sampleLabel(item)+' · '+clock.format(item.created*1000):lens(item)+' · '+clock.format(item.created*1000);
    button.append(frame,caption);
    const rawDelete=document.createElement('button');
    rawDelete.className='roll-cancel';rawDelete.type='button';rawDelete.textContent='×';
    rawDelete.title='Delete '+variantLabel(item,'raw');rawDelete.setAttribute('aria-label',rawDelete.title);
    rawWrap.className=mainWrap.className='roll-variant';
    rawWrap.append(rawButton,rawDelete);mainWrap.append(button,cancel);pair.append(rawWrap,mainWrap);
    entry.append(pair,transformBadge);rawWrap.hidden=!paired(item);entry.classList.toggle('roll-paired',paired(item));
    const tile={entry,button,image,state,item,cancel,rawButton,rawImage,rawWrap,rawDelete,transformBadge};
    rawDelete.onclick=()=>deletePhoto(tile.item,'raw');
    cancel.onclick=()=>deletePhoto(tile.item,mainVariant(tile.item));
    tiles.set(item.id,tile);
    observer.observe(button);
    return tile;
  }

  async function deletePhoto(item,variant=mainVariant(item||{})){
    if(!item||!['photo','video'].includes(item.kind)||item.status==='cancelled')return;
    const kind=item.kind==='video'?'video':'photo';
    const wording='Delete this '+variantLabel(item,variant)+'? Other capture variants and independent inference results are kept.'+(variant==='rendered'&&pending(item)?' Its unfinished lighting pass will be cancelled.':'');
    if(!window.confirm(wording))return;
    const current=session;
    if(deleteButton)deleteButton.disabled=true;
    try{
      const result=await (await api(mediaPath(item.id)+'/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({variant})})).json();
      if(result.id!==item.id||result.status!=='deleted'||result.variant!==variant)throw Error('Deletion not confirmed');
      if(session?.id===item.id){dialog.close();release()}
      if(result.captureRemoved)draw(Array.from(grid.querySelectorAll('.roll-tile')).filter(b=>b.dataset.id!==item.id).map(b=>tiles.get(b.dataset.id).item));await refresh();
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
      if(tile.item.status!==item.status||JSON.stringify(mediaVariants(tile.item))!==JSON.stringify(mediaVariants(item))){clearTile(tile)}
      tile.item=item;
      tile.button.dataset.status=item.status;
      tile.state.textContent=item.kind==='video'&&mainVariant(item)==='raw'?'Recorded scene':phase(item);tile.rawWrap.hidden=!paired(item);tile.entry.classList.toggle('roll-paired',paired(item));
      tile.button.lastChild.textContent=mainVariant(item)==='raw'?(item.kind==='video'?'Unrendered recording':'Raw photo')+' · '+clock.format(item.created*1000):item.variant==='photorealistic'?transformLabel(item):renderLabel(item)+sampleLabel(item)+' · '+clock.format(item.created*1000);
      const current=(item.transformJobs||[]).find(transforming);tile.transformBadge.textContent=current?transformDetail(current):'';
      const deletable=['photo','video'].includes(item.kind)&&item.status!=='cancelled';tile.cancel.hidden=!deletable;tile.cancel.title='Delete '+variantLabel(item,mainVariant(item));tile.cancel.setAttribute('aria-label',tile.cancel.title);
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
    const raw=view.variant==='raw',master=item.status==='ready'&&!raw&&!item.renderedDeleted,movie=master&&item.kind==='video';
    clearViewer();
    if(raw&&item.kind==='video'){placeholder.textContent='Unrendered recording retained. Use Transform unrendered video to process the recording.';quality.textContent='Original recorded scene';return}
    const request=view.download=new AbortController();
    placeholder.textContent=master?'Loading full resolution…':raw?'Loading raw shutter preview…':'Waiting for ray-traced output';
    quality.textContent=raw?'Raw shutter preview — before ray tracing':item.variant==='photorealistic'?'MFLUX copy · '+transformLabel(item):master?(item.rayKeyframes?renderLabel(item):'Ray-traced original')+sampleLabel(item):'Camera preview';
    try{
      if(!raw&&item.preRender&&!master){placeholder.textContent=item.kind==='video'?'Video preview not ready':'Ray-traced photo not ready';return}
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
        if((item.lora||item.checkpointTrain)&&item.trainedAdapterWeight!=null)meta.push('Trained LoRA × '+item.trainedAdapterWeight);
        if(item.importedLoras?.length)meta.push(item.importedLoras.map(x=>x.filename+' × '+x.scale).join(', '));
      }
      const exposure=exposureDetail(item,view.variant);
      if(exposure)meta.push(exposure);
      $('media-meta').textContent=meta.join(' · ');
      renderInferenceProvenance(provenancePanel,view.variant!=='raw'?item.inferenceProvenance:null);
      retry.hidden=item.status!=='failed'&&item.pipelineStage!=='failed'&&item.pipelineStage!=='stopped';
      retry.disabled=false;retry.textContent=['failed','stopped'].includes(item.pipelineStage)?'Retry final inference with current settings':'Retry render';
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
      view.item=item;if(prioritizeButton){prioritizeButton.hidden=item.status!=='queued';prioritizeButton.disabled=item.queuePosition===1;prioritizeButton.textContent=item.queuePosition===1?'At front of render queue':'Move render to front'}if(deleteButton){deleteButton.hidden=!['photo','video'].includes(item.kind)||item.status==='cancelled';deleteButton.textContent='Delete '+variantLabel(item,view.variant==='raw'?'raw':mainVariant(item));deleteButton.disabled=false}
      showTransform(view,item);
      if(view.status!==item.status||!view.download){
        view.status=item.status;
        showAsset(view,item);
      }
      if(pending(item)||['queued','waiting','running'].includes(item.pipelineStage)||(item.transformJobs||[]).some(transforming)||(item.checkpointOptions||[]).some(x=>x.active))delay=2500;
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
        videoSource.options[1].textContent=item.rayKeyframes?'Raster video preview':'Ray-traced video';
        videoSource.options[0].disabled=!vopt.raw;videoSource.options[1].disabled=!vopt.rendered;
        if(!view.videoInitialized){view.videoInitialized=true;if(videoBackend)videoBackend.value='rented-cuda';videoSource.value=view.variant==='raw'&&vopt.raw?'raw':vopt.rendered?'rendered':'raw';}
        if(!vopt[videoSource.value])videoSource.value=vopt.raw?'raw':'rendered';
        if(rayTest){rayTest.hidden=videoSource.value!=='raw';if(!view.rayInitialized){view.rayInitialized=true;rayFirst.checked=true;rayQuality.value='photo'}}
        const selectedFrames=view.sampleOneSecond?Math.min(item.fps,item.frames):item.frames;
        if(videoSample){videoSample.setAttribute('aria-pressed',String(!!view.sampleOneSecond));videoFull.setAttribute('aria-pressed',String(!view.sampleOneSecond));}
        videoSummary.textContent=(selectedFrames/item.fps).toFixed(2)+' s · '+item.fps+' fps · '+selectedFrames+' frames. '+(view.sampleOneSecond?'First-second sample; original video stays unchanged.':'Converts the entire video.');
      }
    }
    const photoChoice=!isVideo&&photoInference?currentPhotoChoice(view,item):null;
    if(!isVideo&&photoInference)getOriginalPhoto(view,item);
    const sourceItem=photoChoice?.item||item,variant=isVideo&&hasVideo?videoSource.value:photoChoice?.variant||view.variant,raw=variant==='raw',eligible=hasVideo||item.kind==='photo'&&(photoInference?!!photoChoice:(raw?mediaVariants(item).raw:item.status==='ready'&&(mediaVariants(item).rendered||mediaVariants(item).result)));
    if(photoInference){photoInference.hidden=isVideo||!eligible;photoBackend.value=view.photoBackend||'local';photoBackendNote.textContent=photoBackend.value==='rented-cuda'?'Paid GPU: selected when you submit. Resident can continue; on native rental failure or shared $1 floor, falls back to Mac.':'Mac is the default. Choose rented GPU before submitting a variation.';}

    transform.hidden=!eligible;loraLabel.hidden=!eligible||!!adapterPanel;if(adapterPanel){adapterPanel.hidden=!eligible;if(eligible&&!view.manualStack)loadManualStack(view)}
    transform.textContent=isVideo?(view.sampleOneSecond?(raw?'Test first second (unrendered)':item.rayKeyframes?'Test first second (preview)':'Test first second (ray-traced)'):(raw?'Transform unrendered video':item.rayKeyframes?'Transform video preview':'Transform ray-traced video')):(raw?'Photorealistic transform of raw preview':variant==='result'?'Photorealistic transform of this result':'Photorealistic transform of rendered photo')+(photoBackend&&photoBackend.value==='rented-cuda'?' on rented GPU':'');
    if(promptPanel)promptPanel.hidden=!eligible;
    if(sharedLoras){sharedLoras.hidden=!eligible;const count=item.sharedImportedLoras?.length||0;sharedLoras.textContent=count+' shared imported LoRA layers · edit in Training.';}
    if(inferenceControls){
      inferenceControls.hidden=!eligible;const option=isVideo?{available:!!vopt[variant+'Controls'],weightsReady:item.controlOptions?.weightsReady,faceCount:0}:sourceItem.controlOptions?.byVariant?.[variant]||sourceItem.controlOptions||{available:false};
      if(isVideo){if(!view.videoControlInitialized){view.videoControlInitialized=true;useControls.checked=false}if(!option.available)useControls.checked=false;}else if(view.controlAvailable!==option.available||view.controlSource!==sourceItem.id+":"+variant){view.controlAvailable=option.available;view.controlSource=sourceItem.id+":"+variant;useControls.checked=false}
      useControls.disabled=!option.available;depthStrength.disabled=poseStrength.disabled=!option.available||!useControls.checked;
      controlStatus.textContent=option.available?(option.faceCount?'Aligned depth + body pose + '+option.faceCount+' facial landmarks.':'Aligned depth + body pose; this older capture has no dense facial geometry.')+(option.weightsReady?'':' Union weights are installing; guided requests wait.'): 'No aligned pose/depth on this capture. RGB-only.';
      if(isVideo&&hasVideo)controlStatus.textContent=useControls.checked?'Frame-matched depth and pose enabled.':'RGB-only video inference (previous model settings). No ControlNet. Temporal guidance remains adjustable.';
      if(!isVideo&&option.available&&!useControls.checked)controlStatus.textContent='RGB-only photo inference. Captured depth and pose are available if you enable them.';
      if(item.controlsUsed?.length)controlStatus.textContent+=' This result used '+item.controlsUsed.join(' and ')+' controls.';
      view.controlOption=option;
    }
    if(mediaWork){const active=(item.transformJobs||[]).filter(transforming);mediaWork.hidden=!active.length;mediaWork.replaceChildren(...active.map(job=>workRow(transformTitle(job),transformDetail(job),transformFraction(job))));}
    if(usedPrompt){usedPrompt.hidden=!!item.inferenceProvenance||!item.generationPrompt;usedPrompt.textContent=item.generationPrompt?(item.sceneDescription?'Scene description: '+item.sceneDescription+'\n\n':'')+'Prompt used to create this '+item.kind+': '+item.generationPrompt:''}
    if(!eligible){checkpointNow.hidden=checkpointTest.hidden=true;transformResult.hidden=true;if(transformResume)transformResume.hidden=true;if(transformRent)transformRent.hidden=true;if(transformLocal)transformLocal.hidden=true;transformStatus.textContent=isVideo&&item.variant!=='photorealistic'?'No recorded timeline or completed aligned depth/pose archive is available for this video yet.':'';return}
    if(promptText){
      const current=item.imagePrompt;
      const edited=view.promptBaseline&&(promptText.value!==view.promptBaseline.text||promptTrigger.checked!==view.promptBaseline.includeTrigger);
      if(!view.promptInitialized||!edited&&current){
        view.promptInitialized=true;promptText.value=current?.text??'Natural photograph of the same scene and visible subjects. Preserve existing clothing, pose, hair, composition and framing. Realistic diffuse lighting, natural colors, photographic detail.';
        promptTrigger.checked=current?.includeTrigger??true;
        view.promptBaseline={text:promptText.value,includeTrigger:promptTrigger.checked};
        if(!view.promptStatusInitialized){view.promptStatusInitialized=true;promptStatus.textContent=''}
      }
    }
    const opts=item.transformOptions||[],signature=JSON.stringify(opts);
    if(view.optionSignature!==signature){const previous=lora.value;view.optionSignature=signature;lora.replaceChildren();const none=document.createElement('option');none.value='';none.textContent='No LoRA (base model)';lora.append(none);for(const option of opts){const o=document.createElement('option');o.value=option.id;o.textContent=option.label;lora.append(o)}lora.value=opts.some(x=>x.id===previous)?previous:''}
    const jobs=(sourceItem.transformJobs||[]).filter(j=>j.sourceVariant===variant&&(!isVideo||!!j.sampleOneSecond===!!view.sampleOneSecond));
    const activeJob=jobs.find(transforming),latest=activeJob||jobs[0];
    transform.disabled=!!view.requesting||(!photoInference||isVideo)&&!!activeJob;
    const checkpoint=(item.checkpointOptions||[]).find(x=>x.active)||(item.checkpointOptions||[])[0];
    view.checkpointOption=checkpoint;view.transformOptions=opts;updatePromptPreview();checkpointTest.hidden=!checkpoint?.active;checkpointNow.hidden=!checkpoint?.savedSteps;
    checkpointNow.disabled=checkpointTest.disabled=!!view.requesting||(!photoInference||isVideo)&&!!activeJob;
    if(checkpoint){const scope=isVideo?(view.sampleOneSecond?' 1-second sample':' full video'):'';checkpointTest.textContent='Test'+scope+' next checkpoint ('+checkpoint.targetSteps+'/'+checkpoint.totalSteps+')';checkpointNow.textContent='Test'+scope+' saved checkpoint now ('+checkpoint.savedSteps+'/'+checkpoint.totalSteps+')'}
    if(transformLocal){
      transformLocal.hidden=!activeJob?.ownerBackendChoicePending;transformLocal.disabled=!!view.requesting;
      transformLocal.onclick=async()=>{if(!activeJob?.ownerBackendChoicePending||view.requesting)return;view.requesting=true;transformLocal.disabled=true;view.actionFeedback='Requesting local Mac inference…';transformStatus.textContent=view.actionFeedback;
        try{const receipt=await (await api(mediaPath(sourceItem.id)+'/transform-local',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({jobId:activeJob.id})})).json();view.actionFeedback='';view.requesting=false;transformStatus.textContent=receipt.stage;await inspect(view)}
        catch(e){view.requesting=false;transformLocal.disabled=false;view.actionFeedback='Local selection not confirmed: '+e.message;transformStatus.textContent=view.actionFeedback}
      };
    }
    if(transformRent){
      const rent=!isVideo&&activeJob&&['queued','waiting','awaiting-worker'].includes(activeJob.status)&&activeJob.executionBackend!=='rented'&&!activeJob.photoRentalRequested&&!activeJob.resultId;
      transformRent.hidden=!rent;transformRent.disabled=!!view.requesting;
      transformRent.title='Paid GPU while the resident continues; on failure or the shared balance floor, returns to local processing.';
      transformRent.onclick=async()=>{if(!rent||view.requesting)return;
        view.requesting=true;transformRent.disabled=true;view.actionFeedback='Requesting rented GPU for this photo…';transformStatus.textContent=view.actionFeedback;
        try{if(view.rentRequest?.jobId!==activeJob.id)view.rentRequest={jobId:activeJob.id,requestId:mediaRequestId()};
          const receipt=await (await api(mediaPath(sourceItem.id)+'/transform-rent',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(view.rentRequest)})).json();
          if(receipt.id!==activeJob.id)throw Error('Unexpected rental receipt');
          view.rentRequest=null;view.actionFeedback='';view.requesting=false;transformStatus.textContent=receipt.stage;await inspect(view)
        }catch(e){view.requesting=false;transformRent.disabled=false;view.actionFeedback='Rental handoff not confirmed: '+e.message+' — retry uses the same receipt.';transformStatus.textContent=view.actionFeedback}
      };
    }
    const retry=jobs.find(j=>['failed','stopped'].includes(j.status)&&['rented-cuda','rented-wan'].includes(j.videoBackend));
    if(transformResume){
      transformResume.hidden=!retry||!!activeJob;
      transformResume.disabled=!!view.requesting;
      transformResume.onclick=async()=>{if(!retry)return;view.requesting=true;transformResume.disabled=true;
        try{await api(mediaPath(view.id)+'/transform-resume',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({jobId:retry.id})});view.requesting=false;await inspect(view)}
        catch(e){view.requesting=false;transformResume.disabled=false;transformStatus.textContent='Resume not confirmed: '+e.message}
      };
    }
    transformResult.hidden=!latest?.resultId&&!sourceItem.finalCaptureId;
    transformResult.onclick=()=>{if(latest?.resultId||sourceItem.finalCaptureId)open(latest?.resultId||sourceItem.finalCaptureId)};
    if(view.requesting)return;
    if(item.pipelineStage==='queued'&&!jobs.some(j=>j.id===item.autoPipelineJob)){
      transformStatus.textContent='Final inference queued with current saved settings.';
    }else if(latest){
      transformStatus.textContent=transformDetail(latest);
    }else if(checkpoint?.active&&checkpoint.backend==='rented')transformStatus.textContent=checkpoint.savedSteps?'Test received checkpoints locally while rented GPU training continues.':'The next checkpoint becomes available when received on the Mac; remote training continues.';else if(checkpoint?.active&&checkpoint.savedSteps)transformStatus.textContent='Test saved checkpoint now: replay '+Math.max(0,checkpoint.completedSteps-checkpoint.savedSteps)+' completed unsaved updates plus any in-progress update when training resumes. Test next checkpoint avoids that replay.';
    else transformStatus.textContent=checkpoint?.active?'Checkpoint tests wait for a saved training boundary, then resume training automatically. Original captures stay unchanged.':'Test only: fixed model, seed and strength. Original captures stay unchanged.';
    if(view.actionFeedback)transformStatus.textContent+=' · '+view.actionFeedback;
  }
  function updatePromptPreview(){
    if(!promptPreview||!session)return;
    const text=promptText.value,include=promptTrigger.checked;
    let trigger=session.transformOptions?.find(x=>x.id===lora.value)?.trigger||'';
    if(adapterPanel&&session.manualStack){const {settings,rows}=session.manualStack;const options=settings.defaultModelOptions||[];const chosen=session.overrideStack?rows:settings.adapterStack||rows;trigger=[...new Set(chosen.filter(v=>v.enabled!==false).map(v=>v.kind==='imported'?(v.trigger||''):(options.find(o=>o.value===(v.kind==='primary'?settings.defaultModel:v.model))?.trigger||'')).filter(Boolean))].join(', ')}
    const checkpoint=session.checkpointOption?.trigger||'';
    const full=t=>include&&t?t+(text?', '+text:''):text;
    promptPreview.textContent='Actual normal-transform prompt: '+full(trigger)+(session.checkpointOption&&full(checkpoint)!==full(trigger)?'\nCheckpoint-test prompt: '+full(checkpoint):'');
  }
  if(promptText){promptText.oninput=updatePromptPreview;promptTrigger.onchange=updatePromptPreview;lora.onchange=updatePromptPreview;
    promptSave.onclick=async()=>{const view=session;if(!view)return;const sent={text:promptText.value,includeTrigger:promptTrigger.checked};promptSave.disabled=true;
      try{const result=await (await api(mediaPath(view.id)+'/prompt',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(sent)})).json();if(session===view){view.promptBaseline=result;promptStatus.textContent='Saved as global default for future photos and videos.';if(promptText.value===sent.text&&promptTrigger.checked===sent.includeTrigger){promptText.value=result.text;promptTrigger.checked=result.includeTrigger;updatePromptPreview()}}}
      catch(e){if(session===view)promptStatus.textContent='Save not confirmed: '+e.message}
      finally{promptSave.disabled=false}
    }
  }
  if(useControls)useControls.onchange=()=>{depthStrength.disabled=poseStrength.disabled=useControls.disabled||!useControls.checked;if(session?.item)showTransform(session,session.item)};
  if(deleteButton)deleteButton.onclick=()=>{if(session?.item)deletePhoto(session.item,session.variant==='raw'?'raw':mainVariant(session.item))};
  if(prioritizeButton)prioritizeButton.onclick=async()=>{const view=session;if(!view)return;prioritizeButton.disabled=true;
    try{await api(mediaPath(view.id)+'/prioritize',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});await inspect(view)}
    catch(e){if(view===session)notice.textContent='Queue priority not confirmed: '+e.message;prioritizeButton.disabled=false}
  };
  async function submitTransform(checkpointTrain=null,now=false){
    const view=session;if(!view||transform.hidden||view.requesting||(checkpointTrain?(now?checkpointNow.disabled:checkpointTest.disabled):transform.disabled))return;
    view.requesting=true;view.actionFeedback='';transform.disabled=checkpointTest.disabled=checkpointNow.disabled=true;
    transformStatus.textContent=checkpointTrain?'Queueing checkpoint test…':'Queueing photorealistic test…';
    const selected=checkpointTrain||adapterPanel?null:lora.value;
    const custom=promptText?promptOverride(view.promptBaseline,promptText.value,promptTrigger.checked):{};
    if(adapterPanel){custom.stackMode=view.overrideStack?'override':'global';if(view.overrideStack){if(view.manualStack.rows.some(v=>!Number.isFinite(v.scale))){view.requesting=false;transform.disabled=checkpointTest.disabled=checkpointNow.disabled=false;transformStatus.textContent='Enter numeric strength for every layer.';return}custom.adapterStack=structuredClone(view.manualStack.rows)}}


    if(useControls)Object.assign(custom,{useControls:useControls.checked&&!useControls.disabled,depthStrength:Number(depthStrength.value),poseStrength:Number(poseStrength.value)});
    const isVideo=view.item?.kind==='video',choice=!isVideo&&photoInference?currentPhotoChoice(view,view.item):null,variant=isVideo?videoSource.value:choice?.variant||view.variant,sourceId=choice?.id||view.id;
    if(!isVideo&&photoInference)custom.photoBackend=view.photoBackend||'local';
    if(isVideo){Object.assign(custom,{sampleOneSecond:!!view.sampleOneSecond,temporalStrength:Number(videoTemporal.value),videoBackend:videoBackend?.value||'local'});if(rayFirst&&variant==='raw'&&rayFirst.checked)Object.assign(custom,{rayTraceFirst:true,rayQuality:rayQuality.value,raySamples:Number(raySamples.value),rayScale:Number(rayScale.value)});}
    const signature=JSON.stringify({sourceId,selected,checkpointTrain,now,variant,...custom});
    if(!view.transformRequest||view.transformRequest.signature!==signature)view.transformRequest={id:mediaRequestId(),lora:selected,checkpointTrain,checkpointNow:now,signature,...custom};
    try{
      const result=await (await api(mediaPath(sourceId)+'/transform',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({requestId:view.transformRequest.id,variant,lora:view.transformRequest.lora||null,checkpointTrain,checkpointNow:now,...custom})})).json();
      if(session!==view)return;
      view.transformRequest=null;view.requesting=false;transformStatus.textContent='Test accepted: '+result.stage;if(sourceId!==view.id){open(sourceId,variant);return}await inspect(view);
    }catch(e){if(session===view){view.actionFeedback='Request not confirmed. Retry to reuse this receipt. '+e.message;transformStatus.textContent=view.actionFeedback}}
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
    checkpointNow.hidden=checkpointTest.hidden=transform.hidden=transformResult.hidden=loraLabel.hidden=true;if(transformResume)transformResume.hidden=true;if(transformRent)transformRent.hidden=true;if(transformLocal)transformLocal.hidden=true;transformStatus.textContent='';if(photoInference)photoInference.hidden=true;if(promptPanel)promptPanel.hidden=true;if(sharedLoras)sharedLoras.hidden=true;if(inferenceControls)inferenceControls.hidden=true;if(videoTest)videoTest.hidden=true;if(deleteButton)deleteButton.hidden=true;if(prioritizeButton)prioritizeButton.hidden=true;
    retry.hidden=reload.hidden=progress.hidden=true;
    $('media-title').textContent='Camera roll';
    $('media-date').textContent=$('media-meta').textContent=quality.textContent=notice.textContent='';
    renderInferenceProvenance(provenancePanel,null);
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
