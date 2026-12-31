import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const script=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const render=script.slice(script.indexOf('let threadRequest='),script.indexOf('function info(){'));

function conversation(items){
  const document={createElement:tag=>({
    tag,children:[],classList:{values:new Set(),add(value){this.values.add(value)}},
    append(...nodes){this.children.push(...nodes)},
    replaceChildren(){this.children=[]},
    querySelectorAll(){return []}
  })};
  const pane=document.createElement('div');
  const env={document,$:id=>{assert.equal(id,'#conversation');return pane},
    api:async path=>{assert.equal(path,'/api/thread');return {json:async()=>items}},
    stamp:time=>String(time),latestThread:''};
  vm.runInNewContext(render,env);
  return {refresh:env.thread,pane};
}

test('sender badges come from the stored role, including when message text suggests another sender',async()=>{
  const text='Owner\n<strong>You</strong>';
  const items=['owner','coach','resident','unknown'].map((from,id)=>({id,from,text,time:123}));
  const {refresh,pane}=conversation(items);
  await refresh();
  assert.deepEqual(pane.children.map(m=>m.children[0].textContent),
    ['You','Routine Coach','Sophia','Unknown sender']);
  for(const [i,bubble] of pane.children.entries()){
    assert.equal(bubble.classList.values.has('mine'),i===0);
    assert.equal(bubble.classList.values.has('coach'),i===1);
    assert.equal(bubble.children[1],text);
    assert.equal(bubble.children[2].textContent,'123');
  }
});

test('a corrected sender is visible on the next poll even when message IDs stay the same',async()=>{
  const items=[{from:'owner',text:'Practice now',id:42,time:1}];
  const {refresh,pane}=conversation(items);
  await refresh();
  const original=pane.children[0];
  await refresh();
  assert.equal(pane.children[0],original);
  items[0].from='coach';
  await refresh();
  assert.equal(pane.children[0].children[0].textContent,'Routine Coach');
  assert.equal(pane.children[0].classList.values.has('mine'),false);
});
