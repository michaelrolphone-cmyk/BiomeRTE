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
for(const name of ['training-sources','training-status','training-upload','training-files','training-count','training-trigger','training-refresh','training-prepare','training-dataset','training-dataset-select','training-run-start','training-run-feedback','training-runs','training-estimate','training-epochs','training-rank','training-resolution','training-learning-rate','training-mode','training-parent','training-model-name','training-history','training-parent-row','training-history-row','training-model-name-row','training-lineage-help']){ids['#'+name]=new Element('div');root.append(ids['#'+name])}
ids['#training-upload'].append(new Element('button'));ids['#training-epochs'].value='10';ids['#training-rank'].value='16';ids['#training-resolution'].value='768';ids['#training-learning-rate'].value='0.0001';ids['#training-mode'].value='new';ids['#training-history'].checked=false;
globalThis.document={getElementById:id=>ids['#'+id],querySelector:q=>ids[q],createElement:t=>new Element(t),activeElement:null};
globalThis.Image=class {async decode(){}};
globalThis.setInterval=()=>1;globalThis.clearInterval=()=>{};

const id='e'.repeat(32);
const state={sources:[],datasets:[],runs:[{id,kind:'train',images:19,totalSteps:190,settings:{epochs:10,rank:16,resolution:768},status:'stopped',stage:'Stopped',stepsCompleted:171,checkpointSteps:171,savedCheckpoints:[171],modelName:'fixture',modelVersion:2}],chunkBytes:32768};
const calls=[];let loseReceipt=false;
async function api(path,opts){if(path==='/api/training')return {json:async()=>structuredClone(state)};calls.push(path);assert.equal(path,'/api/training/run/'+id+'/resume');assert.equal(opts.method,'POST');state.runs[0]={...state.runs[0],status:'queued',stage:'Resuming same run from saved checkpoint 171'};if(loseReceipt)throw Error('502 receipt lost');return {json:async()=>structuredClone(state.runs[0])}}
const {mountTraining}=await import('data:text/javascript;base64,'+fs.readFileSync(new URL('../web/training.js',import.meta.url)).toString('base64'));
mountTraining(api,()=>({})).setActive(true);await wait(10);
const resume=ids['#training-runs'].walk().find(x=>x.textContent==='Resume training from checkpoint 171');assert(resume);await resume.onclick();await wait(5);
assert.deepEqual(calls,['/api/training/run/'+id+'/resume']);assert.equal(state.runs.length,1);assert.equal(state.runs[0].id,id);assert.match(ids['#training-run-feedback'].textContent,/171 \/ 190/);assert(ids['#training-runs'].walk().some(x=>x.textContent==='Stop this training run'));
console.log('PASS same-run native checkpoint resume UI');

state.runs[0].status='stopped';loseReceipt=true;ids['#training-refresh'].onclick();await wait(5);const retry=ids['#training-runs'].walk().find(x=>x.textContent==='Resume training from checkpoint 171');assert(retry);await retry.onclick();await wait(5);assert.equal(calls.length,2);assert.equal(state.runs.length,1);assert.match(ids['#training-run-feedback'].textContent,/Resume accepted: 171 \/ 190/);console.log('PASS lost resume receipt reconciles same run without replay');
