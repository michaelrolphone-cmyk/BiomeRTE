import assert from 'node:assert/strict';
import {mountImportedLoras} from '../web/training.js';
class Element {
 constructor(tag){this.tagName=tag;this.children=[];this.value='';this.textContent='';this.disabled=false;}
 append(...items){this.children.push(...items)}
 replaceChildren(...items){this.children=items}
}
const ids={};
for(const suffix of ['panel','url','browse','filter','files','import','status','rows','save','receipt','trained-weight','default-model'])ids['training-hf-'+suffix]=new Element(suffix);
globalThis.document={getElementById:n=>ids[n],createElement:n=>new Element(n),createTextNode:t=>Object.assign(new Element('#text'),{textContent:t})};
const $=n=>ids['training-hf-'+n],id='e'.repeat(32),item={id,filename:'a.safetensors',repo:'owner/model',status:'ready',stage:'Downloaded',bytes:30};
let settings={importedLoras:[],defaultModel:'auto'},catalog=[],calls=[];
const trainedId='a'.repeat(32),savedModel=trainedId+':54';
const modelOptions=[{value:'auto',label:'Automatic'},{value:'base',label:'Base'},{value:savedModel,label:'Model checkpoint 54'}];
async function api(path,opts={}){calls.push(path);let value;
 if(path==='/api/lora')value=catalog;
 if(path==='/api/lora/settings'){if(opts.method==='POST')settings=JSON.parse(opts.body);value={...settings,defaultModelOptions:modelOptions};}
 if(path==='/api/lora/browse')value={repo:'owner/model',files:[{filename:'a.safetensors',url:'https://huggingface.co/owner/model/resolve/abc/a.safetensors',bytes:30}]};
 if(path==='/api/lora/import'){catalog=[item];value=item;}
 return {json:async()=>structuredClone(value)};
}
const ui=mountImportedLoras(api);await ui.refresh();
$('url').value='https://huggingface.co/owner/model/tree/main';await $('browse').onclick();
assert.equal($('files').children.length,1);$('files').value=$('files').children[0].value;await $('import').onclick();
assert.equal($('rows').children.length,1);
await ui.refresh(); // Repeated status poll must not detach edit bindings.
const check=$('rows').children[0].children[0].children[0],scale=$('rows').children[0].children[2].children[0];
assert.equal(check.checked,false);check.checked=true;check.onchange();scale.valueAsNumber=.6;scale.oninput();
$('default-model').value=savedModel;$('default-model').onchange();await ui.refresh();assert.equal($('default-model').value,savedModel);$('trained-weight').valueAsNumber=1.25;$('trained-weight').oninput();await $('save').onclick();assert.deepEqual(settings.importedLoras,[{id,scale:.6}]);assert.equal(settings.trainedAdapterWeight,1.25);assert.equal(settings.defaultModel,savedModel);
assert($('receipt').textContent.includes('Saved'));
const fresh=mountImportedLoras(api);await fresh.refresh();
assert.equal($('rows').children[0].children[0].children[0].checked,true);
assert.equal($('rows').children[0].children[2].children[0].value,'0.6');assert.equal($('trained-weight').value,'1.25');assert.equal($('default-model').value,savedModel);
const unset=$('rows').children[0].children[0].children[0];unset.checked=false;unset.onchange();await $('save').onclick();assert.deepEqual(settings.importedLoras,[]);assert.equal(settings.trainedAdapterWeight,1.25);
console.log('PASS global LoRA browse, download, strength, save, reopen, remove');
