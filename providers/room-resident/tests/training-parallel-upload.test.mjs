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
for(const name of ['training-sources','training-status','training-upload','training-files','training-photo-files','training-photo-name','training-count','training-trigger','training-refresh','training-prepare','training-dataset','training-dataset-select','training-run-start','training-run-feedback','training-runs','training-estimate','training-epochs','training-rank','training-resolution','training-learning-rate','training-mode','training-parent','training-model-name','training-history','training-parent-row','training-history-row','training-model-name-row','training-lineage-help','training-caption-prompt','training-caption-save','training-caption-save-status','training-recaption-all','training-recaption-status','training-recaption-progress','training-groups','training-group-overview','training-group-select','training-group-summary','training-group-rename-name','training-group-rename','training-group-remove-missing','training-group-new-name','training-group-seed','training-group-create','training-group-status','training-group-library','training-upload-destination','training-video-queue','training-video-queue-status','training-upload-submit']){ids['#'+name]=new Element('div');root.append(ids['#'+name])}
ids['#training-upload'].append(new Element('button'));ids['#training-epochs'].value='10';ids['#training-rank'].value='16';ids['#training-resolution'].value='768';ids['#training-learning-rate'].value='0.0001';ids['#training-mode'].value='new';ids['#training-history'].checked=false;
globalThis.document={getElementById:id=>ids['#'+id],querySelector:q=>ids[q],createElement:t=>new Element(t),activeElement:null};
globalThis.Image=class {async decode(){}};
globalThis.setInterval=()=>1;globalThis.clearInterval=()=>{};

const faces='faces',legs='legs';
const state={sources:[],datasets:[],runs:[],groups:[{id:legs,name:'Legs',sources:[],members:[],datasets:[],availableCount:0,missingCount:0},{id:faces,name:'Faces',sources:[],members:[],datasets:[],availableCount:0,missingCount:0}],chunkBytes:4,captionSettings:{prompt:'Caption'}};
const $=id=>ids['#'+id],starts=[],chunks=[];
let activeChunks=0,peakChunks=0,failB=true,hold=null,failPhoto=false;
const response=body=>({json:async()=>structuredClone(body),blob:async()=>new Blob(['preview'])});
async function api(path,opts={}){
 if(path==='/api/training')return response(state);
 if(path.includes('/preview/'))return response({});
 const data=JSON.parse(opts.body||'{}');
 if(path==='/api/training/start'){
   starts.push(data);assert.equal(data.group,legs);
   let src=state.sources.find(s=>s.name===data.name);
   if(!src){src={...data,id:'source-'+data.name,status:'uploading',received:0,frames:[]};state.sources.push(src);state.groups[0].sources.push(src.id)}
   return response(src);
 }
 if(path.startsWith('/api/training/chunk/')){
   const [,id,offset]=path.match(/chunk\/([^/]+)\/(\d+)$/);const src=state.sources.find(x=>x.id===id);
   chunks.push([src.name,Number(offset)]);activeChunks++;peakChunks=Math.max(peakChunks,activeChunks);
   if(src.name==="held.mp4"&&hold)await hold;
   await wait(8);activeChunks--;
   if(src.name==="Photo test"&&Number(offset)===4&&failPhoto)throw Error("photo fixture temporary failure");
   if(src.name==='b.mp4'&&Number(offset)===4&&failB)throw Error('fixture temporary failure');
   assert.equal(src.received,Number(offset));src.received+=Buffer.from(data.bytes,'base64').length;
   if(src.received>=src.size){src.status='ready';src.frames=[{index:0,seconds:0,sharpness:10,selected:true,caption:'',rotation:0}];state.groups[0].members.push({source:src.id,index:0,seconds:0});state.groups[0].availableCount=state.groups[0].members.length;}
   return response(src);
 }
 throw Error(path);
}
const {mountTraining}=await import('data:text/javascript;base64,'+fs.readFileSync(new URL('../web/training.js',import.meta.url)).toString('base64'));
mountTraining(api).setActive(true);await wait(10);
assert.equal($('training-group-select').value,legs);
$('training-count').value='24';
const file=(name,text)=>Object.assign(new Blob([text]),{name,lastModified:2});
const a=file('a.mp4','aaaaaaaa'),b=file('b.mp4','bbbbbbbb'),c=file('c.mp4','cccccccc');
$('training-files').files=[a,b];$('training-files').onchange();$('training-files').files=[c];$('training-files').onchange();$('training-files').files=[];
assert.equal($('training-video-queue').children.length,3);
assert($('training-video-queue-status').textContent.includes('3 videos'));
await $('training-upload').onsubmit({preventDefault(){}});
assert.equal(starts.length,3);assert.equal(peakChunks,3,'actual independent outstanding chunk requests');
assert.deepEqual(state.sources.filter(x=>x.status==='ready').map(x=>x.name).sort(),['a.mp4','c.mp4']);
assert.equal($('training-video-queue').children.length,1,'only unsuccessful file stays in queue');
assert($('training-video-queue').children[0].children[0].textContent.includes('Paused'));
assert.equal(state.sources.find(x=>x.name==='b.mp4').received,4);
$('training-group-select').value=faces;$('training-group-select').onchange();
failB=false;
await $('training-upload').onsubmit({preventDefault(){}});
assert.equal(state.sources.find(x=>x.name==='b.mp4').received,8);
assert.equal(starts.at(-1).group,legs,'retry retains original active group');
assert.equal(chunks.at(-1)[1],4,'resumed existing offset without reuploading completed chunk');
assert.equal(state.groups[1].sources.length,0);
assert.equal($('training-video-queue').children.length,0);
console.log('PASS 3 simultaneous chunk uploads, independent failure, exact offset/group resume, repeated Android picker selection');

// Add a photo set and a new video while an already-admitted video is blocked
// inside its first chunk (not merely all present at original submit).
$('training-group-select').value=legs;$('training-group-select').onchange();
const long=file('held.mp4','xxxxxxxxxxxxxxxx');
let releaseHeld;hold=new Promise(resolve=>releaseHeld=resolve);
$('training-files').files=[long];$('training-files').onchange();$('training-files').files=[];
const original=$('training-upload').onsubmit({preventDefault(){}});
for(let i=0;i<100&&!chunks.some(x=>x[0]==='held.mp4');i++)await wait(2);
assert(chunks.some(x=>x[0]==='held.mp4'),'original upload in flight');
$('training-photo-name').value='Photo test';
$('training-photo-files').files=[file('first.jpg','1111'),file('second.jpg','2222')];
$('training-photo-files').onchange();$('training-photo-files').files=[];
assert($('training-video-queue-status').textContent.includes('1 photo set'));
assert.equal($('training-upload-submit').disabled,false,'photo selection can be admitted while video is active');
$('training-files').files=[file('extra.mp4','eeeeeeee')];$('training-files').onchange();$('training-files').files=[];
failPhoto=true;
const additions=$('training-upload').onsubmit({preventDefault(){}});
for(let i=0;i<100&&!chunks.some(x=>x[0]==='Photo test');i++)await wait(4);
assert.equal(state.sources.find(x=>x.name==='held.mp4').received,0,'video still blocked by fixture');
assert(chunks.some(x=>x[0]==='Photo test'),'photo set chunks started before original video ends');
assert(chunks.some(x=>x[0]==='extra.mp4'),'additional video also started');
await additions;
assert.equal(state.sources.find(x=>x.name==='Photo test').received,4);
assert.equal(state.sources.find(x=>x.name==='extra.mp4').status,'ready');
assert.equal(starts.find(x=>x.name==='Photo test').kind,'photos');
assert.deepEqual(starts.find(x=>x.name==='Photo test').files,[{name:'first.jpg',size:4},{name:'second.jpg',size:4}]);
$('training-group-select').value=faces;$('training-group-select').onchange();
failPhoto=false;
await $('training-upload').onsubmit({preventDefault(){}});
assert.equal(state.sources.find(x=>x.name==='Photo test').received,8);
assert.equal(starts.at(-1).group,legs,'photo retry retains original group');
assert.equal(chunks.at(-1)[1],4,'photo retry retains original byte offset');
assert.equal(state.sources.find(x=>x.name==='held.mp4').received,0);
releaseHeld();await original;assert.equal(state.sources.find(x=>x.name==='held.mp4').received,16);
assert.equal($('training-video-queue').children.length,0);
console.log('PASS late photo set and video admitted independently during active video transfer, photo resume preserves exact bytes/group');
