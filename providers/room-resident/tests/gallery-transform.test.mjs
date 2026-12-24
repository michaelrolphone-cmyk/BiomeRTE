import assert from 'node:assert/strict';
import {setTimeout as wait} from 'node:timers/promises';
import {mountGallery} from '../web/gallery.js';
class Element {
 constructor(tag){this.tagName=tag;this.children=[];this.dataset={};this.attributes={};this.className='';this.textContent='';this.hidden=false;this.style={};this.classList={toggle:()=>{}}}
 append(...items){this.children.push(...items)}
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
for(const name of ['roll','roll-grid','roll-status','roll-empty','media-dialog','media-photo','media-video','media-stage','media-zoom','media-save','media-controls','media-retry','media-progress','media-quality','media-status','media-placeholder','media-refresh','media-title','media-date','media-meta','media-close','roll-refresh','media-transform','media-checkpoint-now','media-checkpoint-test','media-transform-result','media-transform-status','media-lora-label','media-lora'])ids[name]=new Element(name);
globalThis.document={getElementById:n=>ids[n],createElement:n=>new Element(n),hidden:false,addEventListener:()=>{}};
globalThis.window={addEventListener:()=>{}};
globalThis.IntersectionObserver=class{constructor(cb){this.cb=cb}observe(el){this.cb([{target:el,isIntersecting:true}])}unobserve(){}disconnect(){}};
globalThis.setTimeout=()=>1;globalThis.clearTimeout=()=>{};
const id='a'.repeat(32),item={id,kind:'photo',lens:'front',status:'ready',created:10,frames:1,fps:24,width:2160,height:3840,preRender:true,transformJobs:[],transformOptions:[],checkpointOptions:[{id:"d".repeat(32),active:true,savedSteps:0,targetSteps:18,totalSteps:180}]};
const requests=[];
async function api(path,opts={}){
 requests.push({path,opts});
 if(path==='/api/roll')return {json:async()=>[structuredClone(item)]};
 if(path==='/api/roll/'+id)return {json:async()=>structuredClone(item)};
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
console.log('PASS normal, next-checkpoint and saved-checkpoint tests');
