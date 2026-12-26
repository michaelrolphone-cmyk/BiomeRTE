import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const js=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const html=readFileSync(new URL('../web/index.html',import.meta.url),'utf8');
const source=js.slice(js.indexOf('function mountSleep('),js.indexOf('function renderThoughtStreams('));
const night={asleep:true,start:'00:00',end:'08:00',timezone:'America/Boise',
  nextTransition:Date.parse('2026-12-25T15:00:00Z')/1000,compute:{summary:'SenseNova stopped'}};

function panel(api){
  const nodes={};
  for(const [,id] of html.matchAll(/id="(sleep-[a-z]+)"/g))nodes[id]={disabled:false};
  const mount=vm.runInNewContext('('+source+')',{$:selector=>nodes[selector.slice(1)]});
  return {render:mount(api),nodes,input:nodes['sleep-start'],save:nodes['sleep-save'],
    submit:()=>nodes['sleep-form'].onsubmit({preventDefault(){}})};
}

test('Activity uses Boise time in winter and summer and displays actual compute status',()=>{
  const {render,nodes,input,save}=panel();
  render(undefined);
  assert.equal(nodes['sleep-panel'].hidden,true);
  render(night);
  assert.equal(nodes['sleep-panel'].hidden,false);
  assert.equal(nodes['sleep-state'].textContent,'Asleep until 8:00 AM Boise time');
  assert.equal(nodes['sleep-hours'].textContent,'00:00–08:00');
  assert.equal(nodes['sleep-compute'].textContent,'SenseNova stopped');
  assert.equal(input.value,'00:00');
  assert.equal(save.disabled,true);
  render({...night,asleep:false,nextTransition:Date.parse('2026-07-09T06:00:00Z')/1000,
    compute:{summary:'Could not start SenseNova'}});
  assert.equal(nodes['sleep-state'].textContent,'Awake · sleeps at 12:00 AM Boise time');
  assert.equal(nodes['sleep-compute'].textContent,'Could not start SenseNova');
});

test('Polling and failed saves retain the draft. Only submit can change the schedule',async()=>{
  const calls=[];
  const {render,nodes,input,save,submit}=panel(async(path,options)=>{
    calls.push({path,method:options.method,body:JSON.parse(options.body)});
    if(calls.length===1)throw Error('HTTP 503');
    return {json:async()=>({...night,start:'23:30',end:'07:30',nextTransition:night.nextTransition-1800})};
  });
  render(night);
  input.value='23:30';
  input.oninput();
  render(night);
  assert.equal(input.value,'23:30');
  assert.equal(calls.length,0);
  await submit();
  render(night);
  assert.match(nodes['sleep-feedback'].textContent,/Try again/);
  assert.equal(input.value,'23:30');
  assert.equal(save.disabled,false);
  const saving=submit();
  render(night);
  assert.equal(input.disabled,true);
  await submit();
  await saving;
  assert.deepEqual(calls,Array(2).fill({path:'/api/sleep',method:'POST',body:{start:'23:30'}}));
  assert.equal(input.disabled,false);
  assert.equal(save.disabled,true);
  assert.equal(nodes['sleep-hours'].textContent,'23:30–07:30');
  assert.match(nodes['sleep-feedback'].textContent,/saved/);
});
