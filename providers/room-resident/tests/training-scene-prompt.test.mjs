import assert from 'node:assert/strict';
import {mountSceneDescriptionPrompt} from '../web/training.js';
const ids=Object.fromEntries(['panel','save','status'].map(x=>['training-scene-prompt-'+x,{}]));
ids['training-scene-prompt']={value:''};
globalThis.document={getElementById:id=>ids[id]};
const field=ids['training-scene-prompt'],save=ids['training-scene-prompt-save'],status=ids['training-scene-prompt-status'];
let settings={prompt:'Neutral default'},fail=false,finishSave=null;
async function api(path,opts={}){
  assert.equal(path,'/api/scene-description-prompt');
  if(opts.method==='POST'){
    if(fail)throw Error('offline');
    const sent=JSON.parse(opts.body);
    return new Promise(resolve=>finishSave=()=>{settings=sent;resolve({json:async()=>structuredClone(settings)})});
  }
  return {json:async()=>structuredClone(settings)};
}
const ui=mountSceneDescriptionPrompt(api);await ui.refresh();
assert.equal(field.value,'Neutral default');assert.equal(save.disabled,true);
field.value='Owner draft';field.oninput();assert.equal(save.disabled,false);
await ui.refresh();assert.equal(field.value,'Owner draft');
const saving=save.onclick();assert.equal(save.disabled,true);
field.value='Newer draft';field.oninput();finishSave();await saving;
assert.equal(settings.prompt,'Owner draft');assert.equal(field.value,'Newer draft');assert.match(status.textContent,/Unsaved/);
fail=true;await save.onclick();assert.match(status.textContent,/Save not confirmed/);
assert.equal(field.value,'Newer draft');assert.equal(save.disabled,false);
fail=false;const final=save.onclick();finishSave();await final;assert.equal(settings.prompt,'Newer draft');assert.match(status.textContent,/Saved for newly queued/);
settings={prompt:''};await ui.refresh();assert.equal(field.value,'');assert.equal(field.disabled,false);assert.equal(save.disabled,true);
console.log('PASS scene-description prompt independent receipt, drafts, failure, empty saved prompt');
