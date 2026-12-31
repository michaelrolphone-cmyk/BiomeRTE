import assert from 'node:assert/strict';
import fs from 'node:fs';
import {setTimeout as wait} from 'node:timers/promises';
class Element {
  constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.parent=null;this.style={};this.textContent='';this.className='';this.classList={toggle:(key,value)=>{this[key]=value}}}
  append(...nodes){for(const n of nodes){n.parent=this;this.children.push(n)}}
  replaceChildren(...nodes){for(const n of this.children)n.parent=null;this.children=[];this.append(...nodes)}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(n=>n!==this);this.parent=null}
  get isConnected(){return this.parent!==null||this===root}
  setAttribute(){}
  querySelector(tag){return this.walk().find(n=>n.tagName===tag.toUpperCase())}
  walk(){return this.children.flatMap(n=>[n,...n.walk()])}
}
const root=new Element('root'),ids={};
for(const name of ['training-sources','training-status','training-upload','training-files','training-photo-files','training-photo-name','training-count','training-trigger','training-refresh','training-prepare','training-dataset','training-dataset-select','training-run-start','training-run-feedback','training-runs','training-estimate','training-epochs','training-rank','training-resolution','training-learning-rate','training-mode','training-parent','training-model-name','training-history','training-parent-row','training-history-row','training-model-name-row','training-lineage-help','training-caption-prompt','training-caption-save','training-caption-save-status','training-recaption-all','training-recaption-status','training-recaption-progress']){ids['#'+name]=new Element('div');root.append(ids['#'+name])}
ids['#training-upload'].append(new Element('button'));ids['#training-epochs'].value='10';ids['#training-rank'].value='16';ids['#training-resolution'].value='768';ids['#training-learning-rate'].value='0.0001';ids['#training-mode'].value='new';ids['#training-history'].checked=false;
globalThis.document={getElementById:id=>ids['#'+id],querySelector:q=>ids[q],createElement:t=>new Element(t),activeElement:null};
globalThis.Image=class {async decode(){}};
globalThis.setInterval=()=>1;globalThis.clearInterval=()=>{};
const state={sources:[{id:'source',status:'ready',name:'video',frames:[0,1,2].map(index=>({index,seconds:index+1,sharpness:10,selected:true,caption:'',rotation:0}))}],datasets:[{id:'prepared',count:3,trigger:'fixture',preparedAt:1}],runs:[],chunkBytes:32768,captionSettings:{prompt:'Original caption prompt',defaultPrompt:'Original caption prompt'}};
const requests=[],fetches=[],pending=[],trainingRequests=[];
function response(body){return {json:async()=>structuredClone(body),blob:async()=>new Blob(['preview'])}}
async function api(path,opts){
 if(path==='/api/training')return response(state);
 if(path==='/api/training/start'){const spec=JSON.parse(opts.body);globalThis.photoUploadSpec=spec;const source={...spec,id:'photo-set',status:'uploading',received:0,frames:[]};state.sources.push(source);return response(source)}
 if(path.startsWith('/api/training/chunk/photo-set/')){const source=state.sources.find(x=>x.id==='photo-set');const bytes=Buffer.from(JSON.parse(opts.body).bytes,'base64');globalThis.photoUploadBytes=Buffer.concat([globalThis.photoUploadBytes||Buffer.alloc(0),bytes]);source.received+=bytes.length;if(source.received===source.size){source.status='ready';source.frames=source.files.map((f,index)=>({index,name:f.name,seconds:0,sharpness:4,caption:'',selected:true,rotation:0}))}return response(source)}

 if(path==='/api/training/caption-prompt'){state.captionSettings.prompt=JSON.parse(opts.body).prompt;return response(state.captionSettings)}
 if(path==='/api/training/recaption-all'){globalThis.recaptionRequests=(globalThis.recaptionRequests||[]).concat(JSON.parse(opts.body));const chosen=state.sources.filter(s=>s.status==='ready'&&s.frames.some(f=>f.selected));return response({frameCount:chosen.reduce((n,s)=>n+s.frames.filter(f=>f.selected).length,0),videoCount:chosen.length,status:'complete'})}
 if(path.includes('/preview/')){fetches.push(path);return response({})}
 if(path==='/api/training/train'){const data=JSON.parse(opts.body);assert.equal(data.dataset,'prepared');assert.equal(data.epochs,10);assert.equal(data.rank,16);assert.equal(data.resolution,768);trainingRequests.push(data);const job={id:data.requestId,images:3,totalSteps:30,settings:data,status:'queued',stage:'Queued',stepsCompleted:0};state.runs.push(job);return response(job)}
 if(path.includes('/describe/')){const src=state.sources[0];src.captionJob={...src.captionJob,status:'running',pending:src.frames.filter(f=>f.selected&&!f.caption).map(f=>({index:f.index,rotation:f.rotation}))};return response(src.captionJob)}
 if(path.includes('/caption-control/')){const src=state.sources[0],paused=JSON.parse(opts.body).paused;src.captionJob={status:paused?'paused':'running',completed:9,skipped:1,errors:[],total:20,pending:src.frames.filter(f=>f.selected&&!f.caption).map(f=>({index:f.index,rotation:f.rotation}))};return response(src.captionJob)}
 if(path.includes('/caption-priority/')){state.sources[0].captionJob.priority=JSON.parse(opts.body).enabled;return response(state.sources[0].captionJob)}
 if(path.includes('/context/')){const context=JSON.parse(opts.body).context;state.sources[0].captionContext=context;return response({context})}
 if(path.includes('/frame/')){const index=Number(path.split('/').at(-1)),patch=JSON.parse(opts.body);requests.push({index,patch});return new Promise(resolve=>pending.push(()=>{Object.assign(state.sources[0].frames[index],patch);resolve(response(state.sources[0].frames[index]))}))}
 throw Error(path)
}
const {mountTraining}=await import('data:text/javascript;base64,'+fs.readFileSync(new URL('../web/training.js',import.meta.url)).toString('base64'));
let budget={};mountTraining(api,()=>budget).setActive(true);await wait(5);
const list=ids['#training-sources'];const overview=list.walk().find(x=>x.className==='training-source-summary');assert(overview);assert.equal(list.walk().filter(x=>x.className==='training-frame').length,0);assert.equal(fetches.length,1);assert(list.walk().some(x=>x.textContent==='3 selected · 0 captioned · 3 total frames'));overview.onclick();await wait(5);const cards=list.walk().filter(x=>x.className==='training-frame');
assert.equal(cards.length,3);assert.equal(fetches.length,4);
const image=n=>cards[n].querySelector('img');
const button=(n,d)=>cards[n].walk().filter(x=>x.tagName==='BUTTON')[d];
button(0,1).onclick();button(0,1).onclick();button(0,0).onclick();button(1,0).onclick();button(1,0).onclick();
assert.match(image(0).style.transform,/90deg/);assert.match(image(1).style.transform,/180deg/);
assert.equal(fetches.length,4,'no refresh while taps pending');
assert.equal(requests.length,2,'different frames can save in parallel; same-frame taps coalesce');
assert.equal(requests[0].patch.rotation,90);assert.equal(requests[1].patch.rotation,270);
pending.shift()();await wait(5);pending.shift()();await wait(5);
while(pending.length){pending.shift()();await wait(5)}
assert.equal(state.sources[0].frames[0].rotation,90);assert.equal(state.sources[0].frames[1].rotation,180);
assert.equal(state.sources[0].frames[2].rotation,0);
assert(!fetches.slice(4).some(p=>p.endsWith('/2')),'untouched frame preview never fetched again');
assert.equal(image(0).style.transform,'translate(-50%, -50%) rotate(0deg)');
state.sources[0].frames[2].caption='new generated caption';state.sources[0].captionJob={status:'running',completed:1,skipped:0,errors:[],total:3};
ids['#training-refresh'].onclick();await wait(5);
assert.equal(list.walk().filter(x=>x.className==='training-frame')[0],cards[0]);
assert.equal(cards[2].querySelector('textarea').value,'new generated caption');
assert.equal(fetches.filter(p=>p.endsWith('/2')).length,1);
const contextField=list.walk().find(x=>x.className==='training-context');contextField.value='A neutral test scene';contextField.oninput();assert.equal(state.sources[0].captionContext,undefined);const saveButton=list.walk().find(x=>x.textContent==='Save video context');await saveButton.onclick();assert.equal(state.sources[0].captionContext,'A neutral test scene');assert(list.walk().some(x=>x.className==='training-source-context'&&x.textContent==='A neutral test scene'));assert(list.walk().some(x=>x.textContent.includes('Saved on Mac (20 characters)')));
const clear=cards[2].walk().find(x=>x.textContent==='Clear this caption');clear.onclick();assert.equal(cards[2].querySelector('textarea').value,'');await wait(5);pending.shift()();await wait(5);assert.equal(state.sources[0].frames[2].caption,'');
state.sources[0].captionJob={status:'running',completed:9,skipped:0,errors:[],total:20,current:1,pending:[{index:1}]};ids['#training-refresh'].onclick();await wait(5);assert(list.walk().some(x=>x.textContent.includes('0 of 3 selected captions saved')&&x.textContent.includes('2 blank, not queued')));const update=list.walk().find(x=>x.textContent.startsWith('Update caption queue from'));await update.onclick();assert.equal(state.sources[0].captionJob.pending.length,3);assert(list.walk().some(x=>x.textContent.includes('Caption queue saved')));const pause=list.walk().find(x=>x.textContent==='Pause after current caption');await pause.onclick();assert.equal(state.sources[0].captionJob.status,'paused');assert(list.walk().some(x=>x.textContent.includes('Paused. No new captions')));const resumed=list.walk().find(x=>x.textContent.startsWith('Resume captioning'));await resumed.onclick();assert.equal(state.sources[0].captionJob.status,'running');const priority=list.walk().find(x=>x.textContent==='Prioritize caption inference');await priority.onclick();assert.equal(state.sources[0].captionJob.priority,true);assert(list.walk().some(x=>x.textContent==='Restore normal resident inference'));budget={active:{1:{}}};ids['#training-refresh'].onclick();await wait(5);assert(list.walk().some(x=>x.textContent.includes('finishing 1 resident inference')));budget={active:{'training-caption':{}}};ids['#training-refresh'].onclick();await wait(5);assert(list.walk().some(x=>x.textContent.includes('Caption inference active')));const retry=list.walk().find(x=>x.textContent.startsWith('Replace sampled frames'));globalThis.confirm=()=>false;await retry.onclick();assert(list.walk().some(x=>x.textContent.includes('Frame extraction cancelled')));assert.equal(list.walk().filter(x=>x.className==='training-frame')[0],cards[0]);state.sources[0].captionJob={status:'complete',priority:true,completed:3,pending:[],errors:[],total:3,skipped:0};state.sources[0].frames.forEach(x=>x.caption='complete');budget={active:{1:{}}};ids['#training-refresh'].onclick();await wait(5);assert(list.walk().some(x=>x.textContent.includes('3 of 3 selected captions saved')&&x.textContent.includes('Normal inference sharing')));
await ids['#training-run-start'].onclick();assert.equal(state.runs[0].totalSteps,30);assert(ids['#training-run-feedback'].textContent.includes('Training request saved'));assert(ids['#training-runs'].walk().some(x=>x.textContent==='Stop this training run'));
state.runs[0].status='complete';state.runs[0].adapterReady=true;state.runs[0].savedCheckpoints=[3,6];state.runs[0].modelName='Base character';state.runs[0].modelVersion=1;state.runs[0].historyImageCount=3;state.runs[0].trigger='fixture';
ids['#training-refresh'].onclick();await wait(5);
const parent=state.runs[0].id;
ids['#training-mode'].value='continue';ids['#training-mode'].onchange();
assert.equal(ids['#training-parent-row'].hidden,false);assert.equal(ids['#training-rank'].disabled,true);
ids['#training-parent'].value=parent+':final';ids['#training-history'].checked=true;ids['#training-history'].onchange();
assert.match(ids['#training-estimate'].textContent,/Up to 6 unique images/);
await ids['#training-run-start'].onclick();assert.equal(trainingRequests.at(-1).trainingMode,'continue');assert.equal(trainingRequests.at(-1).parentRun,parent);assert.equal(trainingRequests.at(-1).includeHistory,true);assert.equal(trainingRequests.at(-1).parentCheckpoint,null);
ids['#training-mode'].value='fork';ids['#training-mode'].onchange();ids['#training-parent'].value=parent+':3';ids['#training-parent'].onchange();ids['#training-model-name'].value='Variant A';ids['#training-history'].checked=false;
await ids['#training-run-start'].onclick();assert.equal(trainingRequests.at(-1).trainingMode,'fork');assert.equal(trainingRequests.at(-1).parentCheckpoint,3);assert.equal(trainingRequests.at(-1).modelName,'Variant A');
console.log('PASS rapid rotation, caption controls, new/continue/fork training selection and exact parent checkpoint');

overview.onclick();assert(list.walk().some(x=>x.className==='training-source-editor'&&x.hidden===true));state.sources.push({id:'new-upload',status:'ready',name:'new clip',frames:[{index:0,seconds:1,sharpness:4,selected:true,caption:'',rotation:0}]});ids['#training-refresh'].onclick();await wait(5);const summaries=list.walk().filter(x=>x.className==='training-source-summary');assert.equal(summaries.length,2);const editors=list.walk().filter(x=>x.className==='training-source-editor');assert(editors[0].hidden);assert(!editors[1].hidden);assert.equal(editors[1].walk().filter(x=>x.className==='training-frame').length,1);overview.onclick();await wait(5);assert.equal(list.walk().filter(x=>x.className==='training-frame')[0],cards[0]);console.log('PASS collapsed overview, thumbnail, saved-context counts and new upload expanded');

const instruction=ids['#training-caption-prompt'];assert.equal(instruction.value,'Original caption prompt');instruction.value='Specific owner caption prompt';instruction.oninput();await ids['#training-caption-save'].onclick();assert.equal(state.captionSettings.prompt,'Specific owner caption prompt');assert.equal(globalThis.recaptionRequests,undefined);await ids['#training-recaption-all'].onclick();assert.equal(globalThis.recaptionRequests.length,1);assert.match(ids['#training-recaption-status'].textContent,/selected frames across 2 sources queued/);console.log('PASS editable global prompt and recaption-all selected request');

const photo1=new Blob(['first synthetic photo']);photo1.name='portrait.jpg';photo1.lastModified=1;const photo2=new Blob(['second synthetic photo']);photo2.name='full-body.png';photo2.lastModified=2;
ids['#training-files'].files=[];ids['#training-photo-files'].files=[photo1,photo2];ids['#training-photo-name'].value='Test photo set';await ids['#training-upload'].onsubmit({preventDefault(){}});
assert.equal(globalThis.photoUploadSpec.kind,'photos');assert.equal(globalThis.photoUploadSpec.name,'Test photo set');assert.equal(globalThis.photoUploadSpec.files.length,2);
assert.equal(globalThis.photoUploadBytes.toString(),'first synthetic photosecond synthetic photo');
const uploadedSet=state.sources.find(s=>s.id==='photo-set');assert.equal(uploadedSet.frames.length,2);
assert(list.walk().some(x=>x.textContent==='2 selected · 0 captioned · 2 total photos'));assert(list.walk().some(x=>x.textContent===' portrait.jpg'));assert(list.walk().some(x=>x.textContent===' full-body.png'));assert(list.walk().some(x=>x.textContent==='Save photo set context'));
console.log('PASS direct multi-photo grouped upload, byte transfer, expanded photo cards and saved context');
