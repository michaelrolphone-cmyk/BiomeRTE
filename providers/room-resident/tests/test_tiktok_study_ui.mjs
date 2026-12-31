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
    replaceChildren(...children){this.children=children},append(...items){this.children.push(...items)}});
  const $=id=>{
    if(!nodes.has(id)){
      const tag=html.match(new RegExp('<[^>]* id="'+id.slice(1)+'"[^>]*>'))?.[0];
      assert.ok(tag,id+' missing from actual room HTML');
      nodes.set(id,{...node(id),hidden:tag.includes(' hidden'),disabled:tag.includes(' disabled')});
    }
    return nodes.get(id);
  };
  const fixture={accounts:initial,overrides:{}};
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
      if(action==='ask')return {status:'pending',handle,ticket:handle+'-ticket'};
      if(action==='result')return {status:'complete',handle,ticket,answer:'Notes for '+handle,
        sources:[{section:'posts',id:45,text:'<img onerror=unsafe()> observed'}]};
      return {accounts:fixture.accounts};
    };
    return {json};
  };
  const panel=create($,{createElement:node},function Option(label,value){this.value=value;this.text=label},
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
  assert.match($('#profiles-counts').children[1].children[1].textContent,/private/);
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

test('status refresh keeps drafts, followed profiles and account answers isolated',async()=>{
  const h=harness(),{$,panel}=h;
  await panel.setActive(true);
  h.draft('What is their hobby?');
  $('#profiles-username').value='typing';
  await h.tick(20000);
  assert.equal($('#profiles-question').value,'What is their hobby?');
  assert.equal($('#profiles-username').value,'typing');
  await h.select('@second');
  assert.equal($('#profiles-question').value,'');
  h.draft('What did they make?');
  await h.ask();
  assert.equal(h.calls.at(-2).handle,'@second');
  assert.equal(h.calls.at(-2).question,'What did they make?');
  assert.deepEqual(h.calls.at(-1),{operation:'tiktok-study',action:'result',handle:'@second',ticket:'@second-ticket'});
  assert.equal($('#profiles-answer').textContent,'Notes for @second');
  const evidence=$('#profiles-sources').children[0];
  assert.equal(evidence.children[0].textContent,'Posts · Note 45');
  assert.equal(evidence.children[1].textContent,'<img onerror=unsafe()> observed');
  assert.doesNotMatch(body,/innerHTML/);
  await h.select('@first');
  assert.equal($('#profiles-question').value,'What is their hobby?');
  assert.equal($('#profiles-answer').textContent,'');
  assert.equal($('#profiles-sources').children.length,0);
  await h.select('@second');
  assert.equal($('#profiles-answer').textContent,'Notes for @second');
});

test('a late Qwen reply or profile read cannot appear under the next handle',async()=>{
  const h=harness(),{$}=h;
  await h.panel.setActive(true);
  let finish,respond;
  h.overrides.result=({handle,ticket})=>new Promise(resolve=>{
    respond=()=>resolve({handle,ticket,status:'complete',answer:'First account only'});
  });
  h.draft('First question');
  const asking=h.ask();
  await next();
  h.overrides.detail=({handle})=>handle==='@first'?
    new Promise(resolve=>{finish=()=>resolve(detail(account(handle)))}):detail(account(handle));
  const reading=$('#profiles-refresh').onclick();
  await next();
  await h.select('@second');
  finish();respond();
  await Promise.all([asking,reading]);
  assert.equal($('#profiles-account').value,'@second');
  assert.equal($('#profiles-summary').textContent,'Summary of @second');
  assert.equal($('#profiles-answer').textContent,'');
  assert.equal($('#profiles-question').value,'');
});

test('pending requests resume by ticket and preserve a newly typed question',async()=>{
  const h=harness(),{$}=h;
  await h.panel.setActive(true);
  h.overrides.result=({handle,ticket})=>({handle,ticket,status:'pending'});
  h.draft('Question one');
  await h.ask();
  h.draft('Question two');
  await h.ask();
  await h.tick(1500);
  h.panel.setActive(false);
  assert.equal(h.timers.size,0);
  h.overrides.result=()=>{throw Error('offline')};
  await h.panel.setActive(true);
  assert.match($('#profiles-reply-state').textContent,/reconnect/);
  delete h.overrides.result;
  await h.tick(5000);
  assert.equal($('#profiles-question').value,'Question two');
  assert.equal($('#profiles-send').disabled,false);
  assert.equal(h.calls.filter(c=>c.action==='ask').length,1);
  assert.equal($('#profiles-answer').textContent,'Notes for @first');
});

test('server rejection retains the username or question and leaves controls usable',async()=>{
  const h=harness(),{$}=h;
  await h.panel.setActive(true);
  h.overrides.add=()=>({error:'Invalid username'});
  $('#profiles-username').value='Bad username';
  await $('#profiles-add').onsubmit(submit);
  assert.equal($('#profiles-feedback').textContent,'Invalid username');
  assert.equal($('#profiles-username').value,'Bad username');
  assert.equal($('#profiles-queue').disabled,false);
  h.overrides.result=()=>({error:'No observations available.'});
  h.draft('Can you describe the video?');
  await h.ask();
  assert.equal($('#profiles-reply-state').textContent,'No observations available.');
  assert.equal($('#profiles-question').value,'Can you describe the video?');
  assert.equal($('#profiles-send').disabled,false);
});

test('a refresh invalidates a displayed answer after evidence changes',async()=>{
  const h=harness(),{$}=h;
  await h.panel.setActive(true);
  h.draft('What was shown?');
  await h.ask();
  h.overrides.detail=({handle,displayTicket})=>{
    assert.equal(displayTicket,'@first-ticket');
    return {...detail(account(handle)),answerCurrent:false};
  };
  await h.tick(20000);
  assert.equal($('#profiles-reply').hidden,true);
  assert.equal($('#profiles-sources').children.length,0);
  assert.equal($('#profiles-question').value,'What was shown?');
  assert.match($('#profiles-reply-state').textContent,/cited note changed/);
});
