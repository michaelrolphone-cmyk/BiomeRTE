import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const read=name=>readFileSync(new URL('../web/'+name,import.meta.url),'utf8');
const source=read('app.js'),html=read('index.html');
const body=source.slice(source.indexOf('function mountTikTokDM(api){'),source.indexOf('function mountTikTokStudy(api){'));
const create=new Function('$','document','noteQuery','setTimeout','clearTimeout',body+';return mountTikTokDM');
const tick=()=>new Promise(resolve=>setImmediate(resolve));

function setup(){
  const dom=new Map(),requests=[],timers=new Set(),search={};
  function node(tag){
    return {tag,children:[],dataset:{},textContent:'',contains(){return false},
      append(...children){this.children.push(...children)},
      replaceChildren(...children){this.children=children},
      click(){this.pressed=true}};
  }
  function $(key){
    if(!dom.has(key)){
      if(key.startsWith('#'))assert.ok(html.includes('id="'+key.slice(1)+'"'));
      dom.set(key,node(key));
    }
    return dom.get(key);
  }
  const state={rows:[{id:4,name:'<img onerror=alert(1)>',handle:'@lee',account:'@home',preview:'hello',visible:true,enabled:false},
                      {id:6,name:'Sky',handle:'@sky',account:'@home',visible:true,enabled:true,note:52,profile:81}]};
  async function api(path,options){
    assert.equal(path,'/api/memory');
    assert.equal(options.method,'POST');
    const req=JSON.parse(options.body);
    assert.equal(req.operation,'tiktok-dm');
    requests.push(req);
    if(req.action==='set')state.rows.find(row=>row.id===req.id).enabled=req.enabled;
    const copy=structuredClone(state.rows);
    const delay=state.delay;
    state.delay=null;
    return {async json(){
      if(delay)await delay;
      return {conversations:copy,active:req.action==='scan',status:{phase:'Ready'}};
    }};
  }
  const panel=create($,{createElement:node},search,f=>{timers.add(f);return f},t=>timers.delete(t))(api);
  return {panel,requests,timers,search,$,state,rows:()=>$('#dm-list').children,
          input:i=>$('#dm-list').children[i].children[0].children[1]};
}

test('owner-only list, individual selection, inert labels and exact note links',async()=>{
  const h=setup();
  assert.ok(html.includes('data-tab="direct"'));
  assert.equal(h.requests.length,0);
  await h.panel.setActive(true);
  assert.equal(h.rows()[0].children[0].children[0].textContent,h.state.rows[0].name);
  assert.equal(h.input(0).checked,false);
  assert.equal(h.input(1).checked,true);
  h.input(0).checked=true;
  await h.input(0).onchange();
  assert.deepEqual(h.requests.filter(x=>x.action==='set'),[{operation:'tiktok-dm',action:'set',enabled:true,id:4}]);
  assert.equal(h.$('#dm-count').textContent,'2 enabled · 2 total');
  h.rows()[1].children.at(-1).onclick();
  assert.equal(h.search.value,'#81');
  h.rows()[1].children.at(-2).onclick();
  assert.equal(h.search.value,'#52');
  await h.$('#dm-scan').onclick();
  assert.ok(h.requests.some(x=>x.action==='scan'));
  h.panel.setActive(false);
  assert.equal(h.timers.size,0);
  assert.equal(h.rows().length,0);
});

test('a late refresh cannot undo an edit or repopulate a hidden tab',async()=>{
  const h=setup();
  await h.panel.setActive(true);
  let release;
  h.state.delay=new Promise(r=>release=r);
  const slow=[...h.timers][0]();
  await tick();
  h.input(1).checked=false;
  await h.input(1).onchange();
  release();
  await slow;
  assert.equal(h.input(1).checked,false);
  h.panel.setActive(false);
  h.state.delay=new Promise(r=>release=r);
  const pending=h.panel.setActive(true);
  await tick();
  h.panel.setActive(false);
  release();
  await pending;
  assert.equal(h.rows().length,0);
});

test('one checkbox per route, corrected ambiguous routes remain switchable off',async()=>{
  const h=setup();
  h.state.rows.forEach(x=>x.ambiguous=true);
  await h.panel.setActive(true);
  assert.ok(h.input(0).disabled);
  assert.ok(!h.input(1).disabled);
  h.input(1).checked=false;
  await h.input(1).onchange();
  assert.equal(h.input(1).checked,false);
});
