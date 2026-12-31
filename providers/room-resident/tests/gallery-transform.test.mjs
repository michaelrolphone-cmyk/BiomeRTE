import assert from 'node:assert/strict';
import {setTimeout as wait} from 'node:timers/promises';
import {mountGallery,transformDetail,mediaRequestId} from '../web/gallery.js';
class Element {
 constructor(tag){this.tagName=tag;this.children=[];this.dataset={};this.attributes={};this.className='';this.textContent='';this.hidden=false;this.style={};this.classList={toggle:()=>{}}}
 append(...items){this.children.push(...items)}
 after(...items){this.children.push(...items)}
 replaceChildren(...items){this.children=items}
 querySelectorAll(q){return this.walk().filter(x=>x.className.split(' ').includes(q.slice(1)))}
 walk(){return this.children.flatMap(x=>[x,...x.walk()])}
 get lastChild(){return this.children.at(-1)}
 setAttribute(k,v){this.attributes[k]=v;if(k==='src')this.src=v}
 getAttribute(k){return this.attributes[k]}
 hasAttribute(k){return k in this.attributes}
 removeAttribute(k){delete this.attributes[k];if(k==='src')delete this.src}
 showModal(){this.open=true}
 close(){this.open=false}
 pause(){}load(){}click(){this.onclick?.()}
}
const ids={};
for(const name of ['roll','roll-grid','roll-status','roll-empty','roll-work','roll-work-summary','roll-work-list','media-work','media-dialog','media-photo','media-video','media-stage','media-zoom','media-save','media-controls','media-retry','media-progress','media-quality','media-status','media-placeholder','media-refresh','media-title','media-date','media-meta','media-close','roll-refresh','media-transform','media-checkpoint-now','media-checkpoint-test','media-transform-result','media-transform-status','media-lora-label','media-lora','media-prompt-panel','media-prompt-text','media-prompt-trigger','media-prompt-preview','media-prompt-save','media-prompt-status','media-used-prompt','media-delete','media-inference-controls','media-use-controls','media-control-status','media-depth-strength','media-pose-strength','media-video-test','media-video-source','media-video-temporal','media-video-backend','media-ray-test','media-video-ray-first','media-video-ray-quality','media-video-ray-samples','media-video-ray-scale','media-video-summary','media-video-sample','media-video-full','media-hf-panel','media-hf-url','media-hf-browse','media-hf-filter','media-hf-files','media-hf-import','media-hf-status','media-hf-rows'])ids[name]=new Element(name);
ids['media-video-source'].options=[{},{}];ids['media-video-temporal'].value='0.35';ids['media-video-ray-samples'].value='32';ids['media-video-ray-scale'].value='1';ids['media-depth-strength'].value='0.8';ids['media-pose-strength'].value='0.8';globalThis.document={getElementById:n=>ids[n],createElement:n=>new Element(n),createTextNode:t=>Object.assign(new Element('#text'),{textContent:t}),hidden:false,addEventListener:()=>{}};
globalThis.window={addEventListener:()=>{},confirm:()=>true};
globalThis.IntersectionObserver=class{constructor(cb){this.cb=cb}observe(el){this.cb([{target:el,isIntersecting:true}])}unobserve(){}disconnect(){}};
globalThis.setTimeout=()=>1;globalThis.clearTimeout=()=>{};
const id='a'.repeat(32),item={id,kind:'photo',lens:'front',status:'ready',created:10,frames:1,fps:24,width:2160,height:3840,preRender:true,transformJobs:[],transformOptions:[],checkpointOptions:[{id:"d".repeat(32),active:true,savedSteps:0,targetSteps:18,totalSteps:180}]};
const requests=[];
async function api(path,opts={}){
 requests.push({path,opts});
 if(path==='/api/roll?work=1')return {json:async()=>({items:[structuredClone(item)],transforms:item.transformJobs.filter(j=>['queued','waiting','running'].includes(j.status)),training:[]})};
 if(path==='/api/roll/'+id)return {json:async()=>structuredClone(item)};
 if(path==='/api/lora/settings')return {json:async()=>({defaultModel:'base',defaultModelOptions:[{value:'base',label:'Base'},{value:'b'.repeat(32)+':final',label:'Face final',trigger:'face'}],adapterStack:[{kind:'primary',enabled:true,scale:1},{kind:'imported',id:'e'.repeat(32),scale:.6,enabled:true,trigger:'style'}]})};
 if(path==='/api/lora')return {json:async()=>[{id:'e'.repeat(32),status:'ready',filename:'Style'}]};
 if(path==='/api/lora/browse')return {json:async()=>({repo:'owner/model',files:[{filename:'a.safetensors',url:'https://huggingface.co/owner/model/resolve/abc/a.safetensors',bytes:30}]})};
 if(path==='/api/lora/import'){const a={id:'e'.repeat(32),filename:'a.safetensors',repo:'owner/model',status:'ready',stage:'Downloaded',bytes:30};item.importedLoraOptions=[a];return {json:async()=>a}};
 if(path.endsWith('/prompt')){const x=JSON.parse(opts.body);item.imagePrompt=x;return {json:async()=>x}}
 if(path.endsWith('/delete'))return {json:async()=>({id,status:'deleted'})};
 if(path.endsWith('/transform-rent')){const req=JSON.parse(opts.body),job=item.transformJobs.find(j=>j.id===req.jobId);job.executionBackend='rented';return {json:async()=>job}};
 if(path.endsWith('/transform')){const body=JSON.parse(opts.body),job={id:body.requestId,sourceVariant:body.variant,status:'queued',stage:'Queued'};item.transformJobs.push(job);return {json:async()=>job}}
 return {blob:async()=>new Blob(['neutral'],{type:'image/jpeg'})}
}
const gallery=mountGallery(api);await gallery.setActive(true);await wait(10);
const grid=ids['roll-grid'];assert.equal(grid.querySelectorAll('.roll-tile').length,1);assert.equal(grid.querySelectorAll('.roll-raw-tile').length,1);
grid.querySelectorAll('.roll-raw-tile')[0].onclick();await wait(10);
assert.equal(ids['media-transform'].textContent,'Photorealistic transform of raw preview');
assert(requests.some(x=>x.path.endsWith('/raw')));
await ids['media-transform'].onclick();assert.equal(JSON.parse(requests.find(x=>x.path.endsWith('/transform')).opts.body).variant,'raw');
gallery.open(id);await wait(10);assert.equal(ids['media-transform'].textContent,'Photorealistic transform of rendered photo');assert(requests.some(x=>x.path.endsWith('/master')));
await ids['media-transform'].onclick();assert.equal(JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body).variant,'rendered');
item.transformJobs=[];
gallery.open(id,'raw');await wait(10);
assert.equal(ids['media-checkpoint-test'].textContent,'Test next checkpoint (18/180)');
await ids['media-checkpoint-test'].onclick();
const checkpoint=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);
assert.equal(checkpoint.checkpointTrain,'d'.repeat(32));assert.equal(checkpoint.lora,null);assert.equal(checkpoint.variant,'raw');
item.transformJobs=[];item.checkpointOptions=[{id:'d'.repeat(32),active:true,savedSteps:18,targetSteps:36,totalSteps:180,completedSteps:24}];
gallery.open(id,'raw');await wait(10);
assert.equal(ids['media-checkpoint-now'].textContent,'Test saved checkpoint now (18/180)');
assert(ids['media-transform-status'].textContent.includes('replay 6'));
await ids['media-checkpoint-now'].onclick();const saved=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);
assert.equal(saved.checkpointNow,true);assert.equal(saved.checkpointTrain,'d'.repeat(32));
item.transformJobs=[];item.controlOptions={available:true,faceCount:468,weightsReady:true};gallery.open(id);await wait(10);
assert.equal(ids['media-use-controls'].checked,false);assert(ids['media-control-status'].textContent.includes('RGB-only'));ids['media-use-controls'].checked=true;ids['media-use-controls'].onchange();assert(ids['media-control-status'].textContent.includes('468 facial landmarks'));
ids['media-prompt-text'].value='Neutral custom prompt, exactly.';ids['media-prompt-trigger'].checked=false;ids['media-prompt-text'].oninput();
assert(ids['media-prompt-preview'].textContent.includes('Neutral custom prompt, exactly.'));
await ids['media-prompt-save'].onclick();assert.equal(item.imagePrompt.text,'Neutral custom prompt, exactly.');assert.equal(item.imagePrompt.includeTrigger,false);
await ids['media-transform'].onclick();
const custom=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);
assert.equal(custom.promptText,undefined);assert.equal(custom.includeTrigger,undefined);assert.equal(custom.useControls,true);assert.equal(custom.depthStrength,.8);
item.transformJobs=[];gallery.open(id);await wait(10);
ids['media-prompt-text'].value='One deliberate per-image override';ids['media-prompt-text'].oninput();
await ids['media-transform'].onclick();
const override=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);
assert.equal(override.promptText,'One deliberate per-image override');assert.equal(override.includeTrigger,false);
await ids['media-delete'].onclick();assert(requests.some(x=>x.path.endsWith('/delete')));
console.log('PASS source selection, checkpoint tests, editable exact prompt and delete receipt');

item.transformJobs=[];item.kind='video';item.frames=96;item.fps=24;item.preRender=false;item.videoOptions={raw:true,rendered:true,rawControls:true,renderedControls:true};gallery.open(id);await wait(10);
assert.equal(ids['media-video-test'].hidden,false);assert.equal(ids['media-transform'].textContent,'Transform ray-traced video');
ids['media-video-source'].value='raw';ids['media-video-source'].oninput();
assert.equal(ids['media-transform'].textContent,'Transform unrendered video');
await ids['media-transform'].onclick();
const clip=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);
assert.equal(clip.variant,'raw');assert.equal(clip.startFrame,undefined);assert.equal(clip.frameCount,undefined);assert.equal(clip.useControls,false);assert.equal(clip.sampleOneSecond,false);assert.equal(clip.temporalStrength,.35);assert.equal(clip.videoBackend,'rented-cuda');assert.equal(clip.rayTraceFirst,true);assert.equal(clip.raySamples,32);assert.equal(clip.rayScale,1);assert.equal(clip.rayQuality,'photo');
ids['media-video-source'].value='rendered';ids['media-video-source'].oninput();ids['media-video-sample'].onclick();ids['media-video-backend'].value='rented-wan';await ids['media-transform'].onclick();
const sample=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);assert.equal(sample.variant,'rendered');assert.equal(sample.sampleOneSecond,true);assert.equal(sample.useControls,false);assert.equal(sample.videoBackend,'rented-wan');assert.equal(sample.rayTraceFirst,undefined);
console.log('PASS whole video conversion for both sources, pose/depth and temporal guidance');

item.status='ready';gallery.open(id);await wait(10);assert.equal(ids['media-delete'].hidden,false);assert.equal(ids['media-delete'].textContent,'Delete ray-traced video');await ids['media-delete'].onclick();assert(requests.some(x=>x.path.endsWith('/delete')));
item.status='rendering';gallery.open(id);await wait(10);assert.equal(ids['media-delete'].hidden,false);
console.log('PASS video delete and active-render delete controls');

const measured=transformDetail({status:'running',stage:'Converting',transformKind:'video',useControls:false,workProgress:{framesCompleted:8,framesTotal:24,denoiseCompleted:2,denoiseTotal:5,lastLogAt:100,etaSeconds:1200}},110);assert(measured.includes('8/24 frames'));assert(measured.includes('step 2/5'));assert(measured.includes('10s ago'));assert(measured.includes('20 min'));
console.log('PASS measured frame, denoise, heartbeat, ETA');

item.kind='photo';item.status='ready';item.frames=1;item.transformJobs=[];item.preRender=true;item.videoOptions={};item.sharedImportedLoras=[{id:'e'.repeat(32),scale:.6}];
gallery.open(id);await wait(10);await ids['media-transform'].onclick();
const imported=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);assert.equal(imported.importedLoras,undefined);
console.log('PASS camera roll leaves shared imported LoRAs to server defaults');

item.variant='photorealistic';item.preRender=false;item.sceneDescription='A blue panel';item.generationPrompt='Base prompt, A blue panel';gallery.open(id);await wait(10);
assert.equal(ids['media-used-prompt'].hidden,false);assert(ids['media-used-prompt'].textContent.includes('Scene description: A blue panel'));
assert(ids['media-used-prompt'].textContent.includes('Base prompt, A blue panel'));
console.log('PASS generated scene caption and effective prompt visible');

for(const name of ['media-adapter-panel','media-adapter-override','media-adapter-editor','media-adapter-rows','media-adapter-model','media-adapter-add','media-adapter-status'])ids[name]=new Element(name);
item.variant='view-capture';item.preRender=true;item.transformJobs=[];
const manual=mountGallery(api);await manual.setActive(true);manual.open(id,'raw');await wait(15);
assert.equal(ids['media-adapter-panel'].hidden,false);assert.equal(ids['media-adapter-override'].checked,false);assert.equal(ids['media-adapter-editor'].hidden,true);
await ids['media-transform'].onclick();
let sent=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);assert.equal(sent.stackMode,'global');assert.equal(sent.adapterStack,undefined);
item.transformJobs=[];manual.open(id);await wait(15);
ids['media-adapter-override'].checked=true;ids['media-adapter-override'].onchange();
const rows=ids['media-adapter-rows'];assert.equal(rows.children.length,2);
const weight=rows.children[1].children.find(x=>x.tagName==='label'&&x.textContent==='Strength ').children[0];weight.valueAsNumber=.25;weight.oninput();
ids['media-adapter-model'].value='b'.repeat(32)+':final';ids['media-adapter-add'].onclick();
rows.children[2].children.find(x=>x.tagName==='button'&&x.textContent==='Move up').onclick();
await ids['media-transform'].onclick();
sent=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);assert.equal(sent.stackMode,'override');assert.deepEqual(sent.adapterStack.map(v=>v.kind),['primary','trained','imported']);assert.equal(sent.adapterStack[2].scale,.25);assert.equal(sent.adapterStack[2].trigger,'style');assert.equal(requests.filter(x=>x.path==='/api/lora/settings'&&x.opts.method==='POST').length,0);
console.log('PASS this-job override rows, global default, order, strength and no global save');

ids['media-transform-rent']=new Element('button');
const rented=mountGallery(api);await rented.setActive(true);
item.transformJobs=[{id:'f'.repeat(32),sourceVariant:'rendered',status:'waiting',stage:'Waiting for local model',executionBackend:'local'}];rented.open(id);await wait(15);
assert.equal(ids['media-transform-rent'].hidden,false);await ids['media-transform-rent'].onclick();
const sentRent=JSON.parse(requests.filter(x=>x.path.endsWith('/transform-rent')).at(-1).opts.body);assert.equal(sentRent.jobId,'f'.repeat(32));assert.match(sentRent.requestId,/^[a-f0-9]{32}$/);assert.equal(ids['media-transform-rent'].hidden,true);
console.log('PASS owner-selected waiting photo handoff, no duplicate rental control');

for(const name of ['media-photo-inference','media-photo-source','media-photo-backend','media-photo-backend-note'])ids[name]=new Element(name);
item.transformJobs=[];item.variant='photorealistic';item.preRender=false;item.status='ready';item.variants={raw:false,rendered:false,result:true};
const direct=mountGallery(api);await direct.setActive(true);direct.open(id);await wait(15);
assert.equal(ids['media-photo-inference'].hidden,false);
assert.equal(ids['media-photo-source'].value,id+':result');assert.equal(ids['media-photo-backend'].value,'local');
ids['media-photo-backend'].value='rented-cuda';ids['media-photo-backend'].onchange();
assert(ids['media-transform'].textContent.includes('rented GPU'));await ids['media-transform'].onclick();
let directBody=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);
assert.equal(directBody.variant,'result');assert.equal(directBody.photoBackend,'rented-cuda');assert.match(directBody.requestId,/^[a-f0-9]{32}$/);
assert.match(mediaRequestId(),/^[a-f0-9]{32}$/);
item.transformJobs=[];item.variant='view-capture';item.variants={raw:true,rendered:true,result:false};direct.open(id,'raw');await wait(15);
assert.equal(ids['media-photo-backend'].value,'local');assert.equal(ids['media-photo-source'].value,id+':raw');
ids['media-photo-source'].value=id+':rendered';ids['media-photo-source'].onchange();
ids['media-photo-backend'].value='rented-cuda';ids['media-photo-backend'].onchange();await ids['media-transform'].onclick();
directBody=JSON.parse(requests.filter(x=>x.path.endsWith('/transform')).at(-1).opts.body);
assert.equal(directBody.variant,'rendered');assert.equal(directBody.photoBackend,'rented-cuda');
console.log('PASS direct Mac/rented backend selection before submission for raw, ray and completed result');
