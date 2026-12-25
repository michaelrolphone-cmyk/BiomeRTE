import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {mountPromptNavigation} from '../web/training.js';
const html=readFileSync(new URL('../web/index.html',import.meta.url),'utf8');
const group=html.indexOf('id="training-prompts"');
const panels=['training-image-prompt-panel','training-scene-prompt-panel','training-caption-settings'];
const loRa=html.indexOf('id="training-hf-panel"');
assert(group>=0);
let previous=group;
for(const panel of panels){
  const section=new RegExp('<section[^>]+id="'+panel+'"[^>]*>');
  const match=section.exec(html);assert(match, panel+' is always expanded');
  assert(match.index>previous&&match.index<loRa);previous=match.index;
  assert(!match[0].includes('hidden'));
  assert.equal(html.split('id="'+panel+'"').length,2);
}
for(const id of ['training-image-prompt','training-scene-prompt','training-caption-prompt']){
  assert.equal(html.split('id="'+id+'"').length,2);
  assert.match(html,new RegExp('<textarea[^>]+id="'+id+'"'));
}
const scroll=[],buttons=panels.map(id=>({dataset:{trainingPrompt:id}}));
mountPromptNavigation({getElementById:id=>id==='training-prompts'?{querySelectorAll:selector=>{assert.equal(selector,'[data-training-prompt]');return buttons}}:{scrollIntoView:opts=>scroll.push([id,opts])}});
buttons.forEach(b=>b.onclick());
assert.deepEqual(scroll,panels.map(id=>[id,{block:'start'}]));
console.log('PASS all three distinct editors grouped, open, unique and jump navigation targets exact panels');
