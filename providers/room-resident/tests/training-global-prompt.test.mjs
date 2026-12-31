import assert from 'node:assert/strict';
import {mountGlobalImagePrompt} from '../web/training.js';
const ids=Object.fromEntries(['panel','save','status'].map(x=>['training-image-prompt-'+x,{}]));
ids['training-image-prompt']={value:''};
ids['training-image-trigger']={checked:false};
globalThis.document={getElementById:id=>ids[id]};
const field=ids['training-image-prompt'],trigger=ids['training-image-trigger'],save=ids['training-image-prompt-save'],status=ids['training-image-prompt-status'];
let settings={text:'Neutral default',includeTrigger:true},requests=[],fail=false,finishSave=null;
async function api(path,opts={}){
  assert.equal(path,'/api/image-prompt');requests.push({path,opts});
  if(opts.method==='POST'){
    if(fail)throw Error('offline');
    const sent=JSON.parse(opts.body);
    return new Promise(resolve=>finishSave=()=>{settings=sent;resolve({json:async()=>structuredClone(settings)})});
  }
  return {json:async()=>structuredClone(settings)};
}
const ui=mountGlobalImagePrompt(api);await ui.refresh();
assert.equal(field.value,'Neutral default');assert.equal(trigger.checked,true);assert.equal(save.disabled,true);
field.value='Owner draft';field.oninput();assert.equal(save.disabled,false);
await ui.refresh();assert.equal(field.value,'Owner draft');
const saving=save.onclick();assert.equal(save.disabled,true);
field.value='Newer draft';field.oninput();finishSave();await saving;
assert.equal(settings.text,'Owner draft');assert.equal(field.value,'Newer draft');assert.match(status.textContent,/Unsaved/);
fail=true;await save.onclick();assert.match(status.textContent,/Save not confirmed/);
assert.equal(field.value,'Newer draft');assert.equal(save.disabled,false);
fail=false;const final=save.onclick();finishSave();await final;assert.equal(settings.text,'Newer draft');assert.match(status.textContent,/Saved for future/);
settings={text:'Edited elsewhere',includeTrigger:false};await ui.refresh();assert.equal(field.value,'Edited elsewhere');assert.equal(trigger.checked,false);
console.log('PASS global prompt receipt, draft retention, save failure, refreshed shared default');
