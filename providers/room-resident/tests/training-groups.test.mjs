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
for(const name of ['training-sources','training-status','training-upload','training-files','training-photo-files','training-photo-name','training-count','training-trigger','training-refresh','training-prepare','training-dataset','training-dataset-select','training-run-start','training-run-feedback','training-runs','training-estimate','training-epochs','training-rank','training-resolution','training-learning-rate','training-mode','training-parent','training-model-name','training-history','training-parent-row','training-history-row','training-model-name-row','training-lineage-help','training-caption-prompt','training-caption-save','training-caption-save-status','training-recaption-all','training-recaption-status','training-recaption-progress','training-groups','training-group-overview','training-group-select','training-group-summary','training-group-rename-name','training-group-rename','training-group-remove-missing','training-group-new-name','training-group-seed','training-group-create','training-group-status','training-group-library','training-upload-destination']){ids['#'+name]=new Element('div');root.append(ids['#'+name])}
ids['#training-upload'].append(new Element('button'));ids['#training-epochs'].value='10';ids['#training-rank'].value='16';ids['#training-resolution'].value='768';ids['#training-learning-rate'].value='0.0001';ids['#training-mode'].value='new';ids['#training-history'].checked=false;
globalThis.document={getElementById:id=>ids['#'+id],querySelector:q=>ids[q],createElement:t=>new Element(t),activeElement:null};
globalThis.Image=class {async decode(){}};
globalThis.setInterval=()=>1;globalThis.clearInterval=()=>{};

const a='source-a',b='source-b',faces='faces',dance='legs';
const frames=(color)=>[{index:0,seconds:1,sharpness:8,selected:true,caption:color+' panel',rotation:0},{index:1,seconds:2,sharpness:9,selected:false,caption:'other panel',rotation:0}];
const member=(source,f)=>({source,index:f.index,seconds:f.seconds});
const state={sources:[{id:a,status:'ready',name:'clip A',frames:frames('red')},{id:b,status:'ready',name:'clip B',frames:frames('blue')}],datasets:[{id:'face-snapshot',count:1,trigger:'fixture',preparedAt:1},{id:'earlier',count:2,trigger:'fixture',preparedAt:2}],runs:[],groups:[{id:faces,name:'Faces',sources:[a,b],members:[{source:a,index:0,seconds:1}],datasets:['face-snapshot'],availableCount:1,missingCount:0},{id:dance,name:'Legs',sources:[],members:[],datasets:[],availableCount:0,missingCount:0}],chunkBytes:32768,captionSettings:{prompt:'Original caption prompt'}};
const requests=[];
const response=body=>({json:async()=>structuredClone(body),blob:async()=>new Blob(['preview'])});
async function api(path,opts={}){
 if(path==='/api/training')return response(state);
 if(path.includes('/preview/'))return response({});
 const data=JSON.parse(opts.body||'{}');requests.push({path,data});
 if(path==='/api/training/start'){
   const g=state.groups.find(x=>x.id===data.group);assert(g);
   const source={...data,id:'uploaded-legs',status:'uploading',received:0,frames:[]};state.sources.push(source);g.sources.push(source.id);return response(source)
 }
 if(path.startsWith('/api/training/chunk/uploaded-legs/')){
   const source=state.sources.find(s=>s.id==='uploaded-legs'),g=state.groups.find(x=>x.id===source.group);
   source.received+=Buffer.from(data.bytes,'base64').length;
   if(source.received===source.size){source.status='ready';source.frames=[{index:0,seconds:0,sharpness:10,selected:true,caption:'',rotation:0}];g.members.push(member(source.id,source.frames[0]));g.availableCount=g.members.length}
   return response(source)
 }

 if(path==='/api/training/groups'){
   const imported=data.dataset==='face-snapshot'?[...state.groups[0].members]:[];
   const g={id:data.requestId,name:data.name,sources:[...new Set(imported.map(f=>f.source))],members:imported,datasets:data.dataset?[data.dataset]:[],availableCount:imported.length,missingCount:0};state.groups.push(g);return response(g);
 }
 if(path.startsWith('/api/training/groups/')){
   const [,id,action]=path.match(/groups\/([^/]+)(?:\/(members))?/);const g=state.groups.find(x=>x.id===id);
   if(!action){g.name=data.name;return response(g)}
   const src=state.sources.find(s=>s.id===data.source);
   if('associate' in data){if(data.associate){if(!g.sources.includes(src.id))g.sources.push(src.id)}else{g.sources=g.sources.filter(x=>x!==src.id);g.members=g.members.filter(f=>f.source!==src.id)}g.availableCount=g.members.length;return response(g)}
   if(data.mode==='clear')g.members=g.members.filter(f=>f.source!==src.id);
   else{
     const selected=data.index!==undefined?src.frames.filter(f=>f.index===data.index):src.frames.filter(f=>data.mode==='all'||f.selected);
     for(const f of selected){
       g.members=g.members.filter(m=>m.source!==src.id||m.index!==f.index);
       if(data.included!==false){g.members.push(member(src.id,f));if(!g.sources.includes(src.id))g.sources.push(src.id)}
     }
   }
   g.availableCount=g.members.length;return response(g);
 }
 if(path==='/api/training/prepare'){
   const g=state.groups.find(x=>x.id===data.group);assert(g);
   const d={id:'new-group-snapshot',count:g.members.length,trigger:data.trigger,preparedAt:3,path:'/fixture/dataset'};state.datasets.push(d);g.datasets.push(d.id);return response(d)
 }
 if(path==='/api/training/train'){
   const g=state.groups.find(x=>x.id===data.group);assert(g.datasets.includes(data.dataset));
   const j={id:data.requestId,images:state.datasets.find(d=>d.id===data.dataset).count,totalSteps:20,settings:data,status:'queued',stage:'Queued',stepsCompleted:0};state.runs.push(j);return response(j)
 }
 throw Error(path);
}
const {mountTraining}=await import('data:text/javascript;base64,'+fs.readFileSync(new URL('../web/training.js',import.meta.url)).toString('base64'));
mountTraining(api).setActive(true);await wait(10);
const $=id=>ids['#'+id],list=$('training-sources'),select=$('training-group-select'),datasets=$('training-dataset-select');
assert.equal(select.value,faces);
assert.equal(datasets.value,'face-snapshot');
assert.equal(datasets.children.length,1);
const summaries=list.walk().filter(x=>x.className==='training-source-summary');summaries[0].onclick();summaries[1].onclick();await wait(5);
const cards=list.walk().filter(x=>x.className==='training-frame');
const box=i=>cards[i].walk().find(x=>x.className==='training-group-member').querySelector('input');
assert.equal(box(0).checked,true);assert.equal(box(1).checked,false);
const visibleSources=()=>list.walk().filter(x=>x.className==='training-source'&&!x.hidden);
assert.equal(visibleSources().length,2);
select.value=dance;select.onchange();assert.equal(datasets.children.length,0);
assert.equal(visibleSources().length,0);assert(list.walk().some(x=>x.textContent.includes('Legs has no assigned sources')&&!x.hidden));
$('training-group-library').onclick();assert.equal(visibleSources().length,2);assert.equal(box(0).checked,false);
const editors=list.walk().filter(x=>x.className==='training-source-editor');
const addOnly=editors[0].walk().find(x=>x.textContent==='Add source to this group');await addOnly.onclick();
assert.deepEqual(state.groups[1].sources,[a]);assert.equal(state.groups[1].members.length,0);
$('training-group-library').onclick();assert.equal(visibleSources().length,1);
assert.equal(box(1).checked,false);box(1).checked=true;await box(1).onchange();assert.equal(box(1).checked,true);assert.equal(state.sources[0].frames[1].selected,false);
$('training-group-library').onclick();assert.equal(visibleSources().length,2);
const bulk=editors[1].walk().find(x=>x.textContent==='Add source-selected frames to group');await bulk.onclick();
$('training-group-library').onclick();assert.equal(visibleSources().length,2);
assert.equal(state.groups[1].availableCount,2);assert.equal(state.groups[0].availableCount,1);
$('training-group-rename-name').value='Moves';$('training-group-rename-name').oninput();$('training-group-rename').onclick();await wait(5);assert.equal(state.groups[1].name,'Moves');
$('training-trigger').value='fixture';await $('training-prepare').onclick();await wait(5);
assert.equal(requests.find(x=>x.path==='/api/training/prepare').data.group,dance);
assert.equal(datasets.value,'new-group-snapshot');assert.equal(datasets.children.length,1);
await $('training-run-start').onclick();
const train=requests.find(x=>x.path==='/api/training/train').data;assert.equal(train.group,dance);assert.equal(train.dataset,'new-group-snapshot');
const photo=new Blob(['synthetic group upload']);photo.name='legs.jpg';photo.lastModified=2;
$('training-files').files=[];$('training-photo-files').files=[photo];$('training-photo-name').value='New Legs source';
await $('training-upload').onsubmit({preventDefault(){}});
assert.equal(requests.find(x=>x.path==='/api/training/start').data.group,dance);
assert(state.groups[1].sources.includes('uploaded-legs'));assert.equal(visibleSources().length,3);
select.value=faces;select.onchange();assert.equal(visibleSources().length,2);assert(!state.groups[0].sources.includes('uploaded-legs'));assert.equal(datasets.value,'face-snapshot');assert.equal(box(0).checked,true);assert.equal(box(1).checked,false);
$('training-group-new-name').value='Portraits';$('training-group-seed').value='face-snapshot';$('training-group-create').onclick();await wait(5);assert.equal(state.groups.at(-1).name,'Portraits');assert.equal(state.groups.at(-1).members.length,1);assert.equal(datasets.value,'face-snapshot');
select.value='';select.onchange();assert.equal(visibleSources().length,3);assert.equal(datasets.value,'earlier');assert.equal($('training-prepare').disabled,true);
console.log('PASS Faces versus empty Legs, explicit library add/source association, upload into active group, no cross-group leakage, group-scoped prepare/train and historical library');
