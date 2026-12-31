import assert from 'node:assert/strict';
import {mountImportedLoras} from '../web/training.js';
class Element {
 constructor(tag){this.tagName=tag;this.children=[];this.value='';this.textContent='';this.disabled=false;}
 append(...items){this.children.push(...items)}
 replaceChildren(...items){this.children=items}
}
const ids={};
for(const suffix of ['panel','url','browse','filter','files','import','status','rows','save','receipt','trained-weight','default-model','stack-rows','stack-model','stack-add'])ids['training-hf-'+suffix]=new Element(suffix);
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

const ordered=mountImportedLoras(api);await ordered.refresh();
$('stack-model').value=savedModel;$('stack-model').onchange();$('stack-add').onclick();
let rows=$('stack-rows').children;assert.equal(rows.length,3); // primary, disabled imported entry, trained
let added=rows.at(-1);added.children[2].children[0].valueAsNumber=.4;added.children[2].children[0].oninput();
added.children[3].onclick(); // move above the imported entry
rows=$('stack-rows').children;rows[1].children[3].onclick(); // move above primary
await $('save').onclick();
assert.equal(settings.adapterStack[0].kind,'trained');
assert.equal(settings.adapterStack[0].scale,.4);
assert.equal(settings.adapterStack[1].kind,'primary');
const restored=mountImportedLoras(api);await restored.refresh();
assert($('stack-rows').children[0].children[0].textContent.includes('checkpoint 54'));
$('stack-rows').children[0].children[1].children[0].checked=false;
$('stack-rows').children[0].children[1].children[0].onchange();await $('save').onclick();
assert.equal(settings.adapterStack[0].enabled,false);
console.log('PASS trained adapter stack, ordered move, strength, disabling, persisted reopening');

// Production unified stack: a single picker covers both trained and imported,
// including independent enable/strength and no duplicate catalogue switches.
ids['training-hf-unified']=new Element('p');
settings={importedLoras:[],trainedAdapterWeight:1,defaultModel:'auto'};
const unified=mountImportedLoras(api);await unified.refresh();
assert.equal($('stack-rows').children.length,1);
$('stack-rows').children[0].children[1].children[0].checked=false;
$('stack-rows').children[0].children[1].children[0].onchange();
$('stack-model').value=savedModel;$('stack-add').onclick();
$('stack-model').value='imported:'+id;$('stack-add').onclick();
$('stack-rows').children[1].children[2].children[0].valueAsNumber=.5;
$('stack-rows').children[1].children[2].children[0].oninput();
$('stack-rows').children[2].children[2].children[0].valueAsNumber=.75;
$('stack-rows').children[2].children[2].children[0].oninput();
$('stack-rows').children[2].children[3].children[0].value='style_word';
$('stack-rows').children[2].children[3].children[0].oninput();
await $('save').onclick();
assert.deepEqual(settings.adapterStack.map(x=>[x.kind,x.enabled,x.scale]),[['primary',false,1],['trained',true,.5],['imported',true,.75]]);
assert.deepEqual(settings.importedLoras,[{id,scale:.75}]);
assert.equal(settings.adapterStack[2].trigger,'style_word');
const unifiedRestored=mountImportedLoras(api);await unifiedRestored.refresh();
assert.equal($('stack-rows').children[0].children[1].children[0].checked,false);
assert.equal($('stack-rows').children[2].children[2].children[0].value,'0.75');
assert.equal($('stack-rows').children[2].children[3].children[0].value,'style_word');
assert.equal($('rows').children[0].children.length,2);
console.log('PASS unified trained/imported picker, disabled default, independent strengths and persistence');
