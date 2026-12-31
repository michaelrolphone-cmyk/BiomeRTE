import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const source=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const markup=readFileSync(new URL('../web/index.html',import.meta.url),'utf8');
const code=source.slice(source.indexOf('function mountSleep(api){'),source.indexOf('function renderThoughtStreams'));
const mount=new Function('$',code+';return mountSleep');
const fresh=()=>({asleep:false,start:'00:00',end:'08:00',timezone:'America/Boise',
  nextTransition:1798268400,compute:{summary:'Ready'},
  effective:{night:'2026-12-26',startLocal:'2026-12-26T00:00',endLocal:'2026-12-26T08:00',
    normalWakeLocal:'2026-12-26T08:00',override:false},override:null});

function harness(){
  const nodes=new Map(),requests=[];
  const get=id=>{
    assert.match(markup,new RegExp('id="'+id.slice(1)+'"'));
    if(!nodes.has(id))nodes.set(id,{value:'',checked:false,disabled:false,hidden:false,textContent:''});
    return nodes.get(id);
  };
  let state=fresh();
  const api=async(path,options)=>{
    assert.equal(path,'/api/sleep');assert.equal(options.method,'POST');
    const req=JSON.parse(options.body);requests.push(req);
    if(req.override){
      const v=req.override;
      state=structuredClone(state);state.override={...v,end:v.end||'2026-12-26T08:00',
        customWake:!!v.end,startFold:v.startFold||0,endFold:v.endFold||0};
      state.effective={...state.effective,startLocal:v.start,endLocal:state.override.end,override:true};
    }else if('override' in req)state=fresh();
    return {json:async()=>structuredClone(state)};
  };
  const render=mount(get)(api);render(state);
  const fire=(id,value)=>{const n=get(id);if(typeof value==='boolean')n.checked=value;else n.value=value;n.oninput();};
  const submit=()=>get('#sleep-once-form').onsubmit({preventDefault(){}});
  return {get,fire,submit,requests,render,state:()=>structuredClone(state)};
}

test('one-night toggle preserves normal wake, then permits explicit changed wake',async()=>{
  const h=harness();
  assert.equal(h.get('#sleep-once-form').hidden,false);
  h.fire('#sleep-once-enabled',true);
  h.fire('#sleep-once-start','2026-12-26T02:00');
  assert.equal(h.get('#sleep-once-end').value,'2026-12-26T08:00');
  assert.equal(h.get('#sleep-once-end').disabled,true);
  await h.submit();
  assert.deepEqual(h.requests[0],{override:{night:'2026-12-26',start:'2026-12-26T02:00',startFold:0}});
  assert.match(h.get('#sleep-effective').textContent,/02:00.*08:00/);
  h.fire('#sleep-once-wake-enabled',true);
  h.fire('#sleep-once-end','2026-12-26T10:00');
  await h.submit();
  assert.equal(h.requests[1].override.end,'2026-12-26T10:00');
  assert.match(h.get('#sleep-effective').textContent,/02:00.*10:00/);
  assert.equal(h.get('#sleep-start').value,'00:00');
});

test('polling preserves edits, cancel is local, clear sends explicit null',async()=>{
  const h=harness();
  h.fire('#sleep-once-enabled',true);
  h.fire('#sleep-once-start','2026-12-26T03:15');
  h.render(h.state());
  assert.equal(h.get('#sleep-once-start').value,'2026-12-26T03:15');
  h.get('#sleep-once-cancel').onclick();
  assert.equal(h.requests.length,0);
  assert.equal(h.get('#sleep-once-enabled').checked,false);
  h.fire('#sleep-once-enabled',true);
  h.fire('#sleep-once-start','2026-12-26T01:30');
  h.fire('#sleep-once-start-fold','1');
  await h.submit();
  assert.equal(h.requests[0].override.startFold,1);
  h.fire('#sleep-once-enabled',false);
  await h.submit();
  assert.deepEqual(h.requests[1],{override:null});
  assert.equal(h.get('#sleep-once-enabled').checked,false);
  assert.equal(h.get('#sleep-once-save').disabled,true);
});

test('sleep panel keeps compute status and shows study progress without exposing handles',()=>{
  const h=harness();
  h.render({...fresh(),asleep:true,tiktokStudy:{
    phase:'browsing',friends:4,friend:2,section:'likes',retained:18,added:5,private:1,failures:2
  }});
  const text=h.get('#sleep-compute').textContent;
  assert.match(text,/Ready.*TikTok.*browsing.*4 mutuals.*friend 2.*likes.*18 retained/);
  assert.match(text,/5 added this pass.*1 private.*2 pending retry/);
  h.render(fresh());
  assert.equal(h.get('#sleep-compute').textContent,'Ready');
});
