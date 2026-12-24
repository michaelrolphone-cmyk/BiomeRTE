import assert from 'node:assert/strict';
import fs from 'node:fs';
import {setTimeout as wait} from 'node:timers/promises';
class Element {
  constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.parent=null;this.style={};this.textContent='';this.className='';this.classList={toggle:(key,value)=>{this[key]=value}}}
  append(...nodes){for(const n of nodes){n.parent=this;this.children.push(n)}}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(n=>n!==this);this.parent=null}
  get isConnected(){return this.parent!==null||this===root}
  setAttribute(){}
  querySelector(tag){return this.walk().find(n=>n.tagName===tag.toUpperCase())}
  walk(){return this.children.flatMap(n=>[n,...n.walk()])}
}
const root=new Element('root'),ids={};
for(const name of ['training-sources','training-status','training-upload','training-files','training-count','training-trigger','training-refresh','training-prepare','training-dataset']){ids['#'+name]=new Element('div');root.append(ids['#'+name])}
ids['#training-upload'].append(new Element('button'));
globalThis.document={querySelector:q=>ids[q],createElement:t=>new Element(t),activeElement:null};
globalThis.Image=class {async decode(){}};
globalThis.setInterval=()=>1;globalThis.clearInterval=()=>{};
const state={sources:[{id:'source',status:'ready',name:'video',frames:[0,1,2].map(index=>({index,seconds:index+1,sharpness:10,selected:true,caption:'',rotation:0}))}],datasets:[],chunkBytes:32768};
const requests=[],fetches=[],pending=[];
function response(body){return {json:async()=>structuredClone(body),blob:async()=>new Blob(['preview'])}}
async function api(path,opts){
 if(path==='/api/training')return response(state);
 if(path.includes('/preview/')){fetches.push(path);return response({})}
 if(path.includes('/caption-control/')){const src=state.sources[0],paused=JSON.parse(opts.body).paused;src.captionJob={status:paused?'paused':'running',completed:9,skipped:1,errors:[],total:20,pending:src.frames.filter(f=>f.selected&&!f.caption).map(f=>({index:f.index,rotation:f.rotation}))};return response(src.captionJob)}
 if(path.includes('/caption-priority/')){state.sources[0].captionJob.priority=JSON.parse(opts.body).enabled;return response(state.sources[0].captionJob)}
 if(path.includes('/context/')){const context=JSON.parse(opts.body).context;state.sources[0].captionContext=context;return response({context})}
 if(path.includes('/frame/')){const index=Number(path.split('/').at(-1)),patch=JSON.parse(opts.body);requests.push({index,patch});return new Promise(resolve=>pending.push(()=>{Object.assign(state.sources[0].frames[index],patch);resolve(response(state.sources[0].frames[index]))}))}
 throw Error(path)
}
const {mountTraining}=await import('data:text/javascript;base64,'+fs.readFileSync(new URL('../web/training.js',import.meta.url)).toString('base64'));
let budget={};mountTraining(api,()=>budget).setActive(true);await wait(5);
const list=ids['#training-sources'],cards=list.walk().filter(x=>x.className==='training-frame');
assert.equal(cards.length,3);assert.equal(fetches.length,3);
const image=n=>cards[n].querySelector('img');
const button=(n,d)=>cards[n].walk().filter(x=>x.tagName==='BUTTON')[d];
button(0,1).onclick();button(0,1).onclick();button(0,0).onclick();button(1,0).onclick();button(1,0).onclick();
assert.match(image(0).style.transform,/90deg/);assert.match(image(1).style.transform,/180deg/);
assert.equal(fetches.length,3,'no refresh while taps pending');
assert.equal(requests.length,2,'different frames can save in parallel; same-frame taps coalesce');
assert.equal(requests[0].patch.rotation,90);assert.equal(requests[1].patch.rotation,270);
pending.shift()();await wait(5);pending.shift()();await wait(5);
while(pending.length){pending.shift()();await wait(5)}
assert.equal(state.sources[0].frames[0].rotation,90);assert.equal(state.sources[0].frames[1].rotation,180);
assert.equal(state.sources[0].frames[2].rotation,0);
assert(!fetches.slice(3).some(p=>p.endsWith('/2')),'untouched frame preview never fetched again');
assert.equal(image(0).style.transform,'translate(-50%, -50%) rotate(0deg)');
state.sources[0].frames[2].caption='new generated caption';state.sources[0].captionJob={status:'running',completed:1,skipped:0,errors:[],total:3};
ids['#training-refresh'].onclick();await wait(5);
assert.equal(list.walk().filter(x=>x.className==='training-frame')[0],cards[0]);
assert.equal(cards[2].querySelector('textarea').value,'new generated caption');
assert.equal(fetches.filter(p=>p.endsWith('/2')).length,1);
const contextField=list.walk().find(x=>x.className==='training-context');contextField.value='A neutral test scene';contextField.oninput();assert.equal(state.sources[0].captionContext,undefined);const saveButton=list.walk().find(x=>x.textContent==='Save video context');await saveButton.onclick();assert.equal(state.sources[0].captionContext,'A neutral test scene');assert(list.walk().some(x=>x.textContent.includes('Saved on Mac (20 characters)')));
const clear=cards[2].walk().find(x=>x.textContent==='Clear this caption');clear.onclick();assert.equal(cards[2].querySelector('textarea').value,'');await wait(5);pending.shift()();await wait(5);assert.equal(state.sources[0].frames[2].caption,'');
state.sources[0].captionJob={status:'running',completed:9,skipped:0,errors:[],total:20,current:1,pending:[{index:1}]};ids['#training-refresh'].onclick();await wait(5);assert(list.walk().some(x=>x.textContent.includes('0 of 3 selected captions saved')&&x.textContent.includes('2 blank, not queued')));const update=list.walk().find(x=>x.textContent.startsWith('Update caption queue from'));await update.onclick();assert.equal(state.sources[0].captionJob.pending.length,3);assert(list.walk().some(x=>x.textContent.includes('Caption queue updated')));const pause=list.walk().find(x=>x.textContent==='Pause after current caption');await pause.onclick();assert.equal(state.sources[0].captionJob.status,'paused');assert(list.walk().some(x=>x.textContent.includes('Paused. No new captions')));const resumed=list.walk().find(x=>x.textContent.startsWith('Resume captioning'));await resumed.onclick();assert.equal(state.sources[0].captionJob.status,'running');const priority=list.walk().find(x=>x.textContent==='Prioritize caption inference');await priority.onclick();assert.equal(state.sources[0].captionJob.priority,true);assert(list.walk().some(x=>x.textContent==='Restore normal resident inference'));budget={active:{1:{}}};ids['#training-refresh'].onclick();await wait(5);assert(list.walk().some(x=>x.textContent.includes('finishing 1 resident inference')));budget={active:{'training-caption':{}}};ids['#training-refresh'].onclick();await wait(5);assert(list.walk().some(x=>x.textContent.includes('Caption inference active')));const retry=list.walk().find(x=>x.textContent.startsWith('Replace sampled frames'));globalThis.confirm=()=>false;await retry.onclick();assert(list.walk().some(x=>x.textContent.includes('Frame extraction cancelled')));assert.equal(list.walk().filter(x=>x.className==='training-frame')[0],cards[0]);state.sources[0].captionJob={status:'complete',priority:true,completed:3,pending:[],errors:[],total:3,skipped:0};state.sources[0].frames.forEach(x=>x.caption='complete');budget={active:{1:{}}};ids['#training-refresh'].onclick();await wait(5);assert(list.walk().some(x=>x.textContent.includes('3 of 3 selected captions saved')&&x.textContent.includes('Normal inference sharing')));
console.log('PASS rapid independent rotations, immediate CSS, coalesced saves, in-place caption progress, untouched previews');
