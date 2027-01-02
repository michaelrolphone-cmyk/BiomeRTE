import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const code=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const html=readFileSync(new URL('../web/index.html',import.meta.url),'utf8');
const css=readFileSync(new URL('../web/room.css',import.meta.url),'utf8');
const body=code.slice(code.indexOf('function mountTikTokStudy(api){'),code.indexOf('function mountSleep(api){'));
const create=new Function('$','document','Option','setTimeout','clearTimeout',body+';return mountTikTokStudy');
const next=()=>new Promise(resolve=>setImmediate(resolve));
const submit={preventDefault(){}};
const account=(handle,requested=false,retained=1)=>({handle,requested,retained,phase:retained?'indexed':'queued'});
function detail(row){
  return {...row,sections:{posts:{count:row.retained,status:'complete'},likes:{count:0,status:'private'},
    reposts:{count:0,status:'incomplete'},following:{count:0,status:'pending'}},overview:row.retained?'Summary of '+row.handle:''};
}

function harness(initial=[account('@first'),account('@second')]){
  const nodes=new Map(),calls=[],timers=new Map();
  const node=name=>({name,dataset:{},textContent:'',value:'',children:[],hidden:false,disabled:false,
    replaceChildren(...children){this.children=children},append(...items){this.children.push(...items)},after(){}});
  const $=id=>{
    if(!nodes.has(id)){
      const tag=html.match(new RegExp('<[^>]* id="'+id.slice(1)+'"[^>]*>'))?.[0];
      assert.ok(tag,id+' missing from actual room HTML');
      nodes.set(id,{...node(id),hidden:tag.includes(' hidden'),disabled:tag.includes(' disabled')});
    }
    return nodes.get(id);
  };
  const fixture={accounts:initial,overrides:{},threads:new Map(),next:0};
  const api=async(path,opts)=>{
    assert.equal(path,'/api/memory');
    assert.equal(opts.method,'POST');
    const payload=JSON.parse(opts.body);
    assert.equal(payload.operation,'tiktok-study');
    calls.push(payload);
    const {action,handle,ticket}=payload;
    const json=async()=>{
      if(fixture.overrides[action])return fixture.overrides[action](payload);
      if(action==='detail')return detail(fixture.accounts.find(row=>row.handle===handle));
      if(action==='add')fixture.accounts.push(account('@'+handle.replace(/^@/,'').toLowerCase(),true,0));
      if(action==='remove')fixture.accounts.find(a=>a.handle===handle).requested=false;
      if(action==='thread-list')return {handle,threads:[...fixture.threads.values()].filter(t=>t.handle===handle).map(t=>({...t,pending:t.turns.filter(x=>x.status==='pending').length}))};
      if(action==='thread-new'){
        const id='thread-'+(++fixture.next),thread={id,title:'New discussion',handle,turns:[]};fixture.threads.set(id,thread);return {handle,thread:structuredClone(thread)};
      }
      if(action==='thread-detail')return {handle,thread:structuredClone(fixture.threads.get(payload.thread))};
      if(action==='thread-save'){const thread=fixture.threads.get(payload.thread);thread.title=payload.title;return {handle,thread:structuredClone(thread)}}
      if(action==='ask'){
        const thread=fixture.threads.get(payload.thread);
        thread.turns.push({ticket,question:payload.question,status:'pending'});
        return {status:'pending',handle,ticket,thread:payload.thread};
      }
      return {accounts:fixture.accounts};
    };
    return {json};
  };
  const panel=create($,{createElement:node,createTextNode:text=>({textContent:text})},function Option(label,value){this.value=value;this.text=label},
    (fn,delay)=>{const id=Symbol();timers.set(id,{fn,delay});return id},id=>timers.delete(id))(api);
  const tick=async delay=>{
    const [id,job]=[...timers].find(([_,value])=>value.delay===delay)||[];
    assert.ok(job,'no timer at '+delay);
    timers.delete(id);
    await job.fn();
  };
  const select=value=>{$('#profiles-account').value=value;return $('#profiles-account').onchange()};
  const draft=value=>{$('#profiles-question').value=value;$('#profiles-question').oninput()};
  const ask=()=>$('#profiles-ask').onsubmit(submit);
  return {...fixture,$,panel,calls,timers,tick,select,draft,ask};
}

test('owner tab loads only on activation and empty queue can accept a username',async()=>{
  const h=harness([]),{$,panel,calls}=h;
  assert.match(code,/if\(!source\)\{[^}]+controls\(\)/);
  assert.match(html,/data-tab="profiles"/);
  assert.match(css,/#profiles\{flex:1;min-height:0;min-width:0;overflow:auto/);
  assert.equal(calls.length,0);
  await panel.setActive(true);
  assert.equal($('#profiles-list').hidden,true);
  assert.match($('#profiles-status').textContent,/No accounts/);
  $('#profiles-username').value=' New_Name ';
  await $('#profiles-add').onsubmit(submit);
  assert.equal(calls[1].handle,'New_Name');
  assert.equal($('#profiles-account').value,'@new_name');
  assert.equal($('#profiles-remove').hidden,false);
  assert.match($('#profiles-counts').children.find(c=>c.children[0].textContent.startsWith('Likes')).children[1].textContent,/private/);
  h.draft('A question before indexing');
  await h.ask();
  assert.equal($('#profiles-send').disabled,true);
  assert.ok(!calls.some(call=>call.action==='ask'));
  await $('#profiles-remove').onclick();
  assert.equal($('#profiles-remove').hidden,true);
  assert.match($('#profiles-feedback').textContent,/notes remain/);
  panel.setActive(false);
  assert.equal(h.timers.size,0);
});

test('multiple discussions preserve draft, independent pending status, and complete history',async()=>{
  const h=harness(),{$,panel}=h;
  await panel.setActive(true);
  h.draft('First question');
  await h.ask();
  const first=$('#profiles-thread').value;
  assert.ok(first);
  assert.equal($('#profiles-history').children[0].children[0].textContent,'First question');
  h.draft('Unsent first followup');
  await $('#profiles-thread-new').onclick();
  const second=$('#profiles-thread').value;
  assert.notEqual(second,first);
  h.draft('Second question');await h.ask();
  assert.equal(h.threads.get(first).turns[0].status,'pending');
  assert.equal(h.threads.get(second).turns[0].question,'Second question');
  h.threads.get(first).turns[0]={...h.threads.get(first).turns[0],status:'complete',answer:'First answer',
    sources:[{section:'posts',id:45,text:'<img onerror=unsafe()> observed'}]};
  $('#profiles-thread').value=first;await $('#profiles-thread').onchange();
  assert.equal($('#profiles-question').value,'Unsent first followup');
  assert.equal($('#profiles-history').children[0].children[1].textContent,'First answer');
  assert.equal($('#profiles-history').children[0].children[2].children[0].children[1].textContent,'<img onerror=unsafe()> observed');
  assert.doesNotMatch(body,/innerHTML/);
  await h.ask();
  assert.equal(h.threads.get(first).turns.length,2);
  $('#profiles-thread-title').value='Saved first';
  $('#profiles-thread-title').oninput();await $('#profiles-thread-save').onclick();
  assert.equal(h.threads.get(first).title,'Saved first');
  await h.select('@second');
  assert.equal($('#profiles-history').children.length,0);
  await h.select('@first');
  assert.equal($('#profiles-thread').value,first);
  assert.equal($('#profiles-history').children.length,2);
  panel.setActive(false);assert.equal(h.timers.size,0);
});

test('late response after thread switch never appears in another discussion',async()=>{
  const h=harness(),{$}=h;await h.panel.setActive(true);
  await $('#profiles-thread-new').onclick();const first=$('#profiles-thread').value;
  await $('#profiles-thread-new').onclick();const second=$('#profiles-thread').value;
  let resolve;
  h.overrides['thread-detail']=({handle,thread})=>thread===first?new Promise(r=>resolve=()=>r({handle,thread:{id:first,title:'First',turns:[{question:'Earlier',status:'complete',answer:'First only'}]}})):({handle,thread:structuredClone(h.threads.get(thread))});
  $('#profiles-thread').value=first;const pending=$('#profiles-thread').onchange();await next();
  $('#profiles-thread').value=second;await $('#profiles-thread').onchange();
  resolve();await pending;
  assert.equal($('#profiles-thread').value,second);
  assert.equal($('#profiles-history').children.length,0);
});

test('server rejection retains the owner draft',async()=>{
  const h=harness(),{$}=h;await h.panel.setActive(true);
  h.overrides.add=()=>({error:'Invalid username'});
  $('#profiles-username').value='Bad username';await $('#profiles-add').onsubmit(submit);
  assert.equal($('#profiles-feedback').textContent,'Invalid username');
  assert.equal($('#profiles-username').value,'Bad username');
  await $('#profiles-thread-new').onclick();
  h.overrides.ask=()=>({error:'No observations available.'});
  h.draft('Can you describe the video?');await h.ask();
  assert.equal($('#profiles-reply-state').textContent,'No observations available.');
  assert.equal($('#profiles-question').value,'Can you describe the video?');
  assert.equal($('#profiles-send').disabled,false);
});
