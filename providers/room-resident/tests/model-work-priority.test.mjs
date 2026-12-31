import assert from 'node:assert/strict';
import {mountModelPriority} from '../web/training.js';
class Node {attributes={};setAttribute(k,v){this.attributes[k]=v}}
const buttons=[new Node(),new Node()],labels=[new Node(),new Node()];
globalThis.document={querySelectorAll:s=>s==='[data-model-priority]'?buttons:labels};
let state={enabled:false,active:false,yielded:0},calls=[];
const api=async(path,opts)=>{assert.equal(path,'/api/model-work-priority');const req=JSON.parse(opts.body);calls.push(req);return {json:async()=>req.enabled?{enabled:true,active:false,yielded:0}:{enabled:false,active:false,yielded:0}}};
const ui=mountModelPriority(api,()=>state,x=>state=x);
await buttons[0].onclick();assert.equal(calls.length,1);assert(buttons.every(x=>x.attributes['aria-pressed']==='true'));assert(labels.every(x=>x.textContent.includes('Armed')));
state={enabled:true,active:true,yielded:3};ui.render(state);assert(labels.every(x=>x.textContent.includes('3 resident thoughts yielded')));
await buttons[1].onclick();assert.equal(calls[1].enabled,false);assert(buttons.every(x=>x.attributes['aria-pressed']==='false'));
state={enabled:true,active:true,yielded:4};ui.render(state);state={enabled:false,active:false,yielded:4};ui.render(state);assert(buttons.every(x=>x.textContent==='Prioritize queued model work'));
console.log('PASS shared Training and Camera roll priority control, arm, yield and auto restore');
