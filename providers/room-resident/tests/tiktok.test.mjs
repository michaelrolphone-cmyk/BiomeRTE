import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const script=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const controls=script.slice(script.indexOf('let refreshTikTok;'),script.indexOf('function phoneControls(){'));
const app='com.zhiliaoapp.musically';
function setup(){
  const requests=[],nodes={};
  const $=key=>nodes[key]??={
    value:'',children:[],textContent:'',
    removeAttribute(key){delete this[key]},
    replaceChildren(...options){this.options=options;this.value=options[0].value},
    async decode(){},
    click(){if(!this.disabled)this.onclick({detail:0})}
  };
  const h={device:'play',apps:[app],package:app,view:'snapshot1',canCompose:true};
  const env={
    $,pendingPhone:false,screenView:h.view,s:{handset:h},
    send:async(path,data)=>{requests.push({path,...structuredClone(data)});return true},
    notifyPhone:()=>env.refresh(),Option:class{constructor(label,value){this.value=value}},
    shortDate:()=>'',URL:{revokeObjectURL(){}},
    api:async path=>{assert.equal(path,'/api/roll');return {json:async()=>env.roll}},
    url:async path=>path
  };
  $('#tt-current').children=['like','save','follow'].map(ttCurrent=>({dataset:{ttCurrent}}));
  $('#tiktok').open=true;
  vm.runInNewContext(controls+';tikTokControls(send);this.refresh=refreshTikTok;refreshTikTok()',env);
  return {env,$,h,requests};
}
const settle=()=>new Promise(resolve=>setImmediate(resolve));

test('TikTok buttons bind the displayed item and lock requests until state catches up',async()=>{
  const {env,$,h,requests}=setup(),like=$('#tt-current').children[0];
  like.onpointerdown();
  env.screenView=h.view='snapshot2';
  like.onclick({detail:1});
  assert.equal(requests.length,0);
  like.onpointerdown();like.onclick({detail:1});
  await settle();
  like.onclick({detail:0});
  assert.deepEqual(requests,[{path:'phone-goal',action:'tiktok',view:'snapshot2',routine:{kind:'like'}}]);
  env.s.phoneTask={id:1,status:'active'};env.refresh();assert.ok(like.disabled);
  env.s.phoneTask.status='done';env.refresh();assert.ok(!like.disabled);
  h.sensitive=true;env.refresh();assert.ok($('#tiktok').hidden);
  h.sensitive=false;h.physical=true;env.refresh();assert.ok($('#tiktok').hidden);
});

test('Enter searches a handle and only the separate follow action follows',async()=>{
  const {env,$,requests}=setup(),query=$('#tt-query');
  query.value='@.wrong';query.oninput();assert.ok($('#tt-follow').hidden);
  query.value='@Example';query.oninput();assert.ok(!$('#tt-follow').hidden);
  query.onkeydown({key:'Enter',preventDefault(){}});
  await settle();
  assert.deepEqual(requests[0].routine,{kind:'search',query:'@Example'});
  env.s.phoneTask={id:1,status:'done'};env.refresh();
  $('#tt-follow').click();await settle();
  assert.deepEqual(requests[1].routine,{kind:'follow',handle:'@example'});
});

test('Only explicit, previewed, synced selections are eligible for draft and publication',async()=>{
  for(const kind of ['draft','post']){
    const {env,$,requests}=setup(),media=$('#tt-media'),button=$('#tt-'+kind);
    const item={status:'ready',phone:true,kind:'video',id:'a'.repeat(32)};
    env.roll=[item,{...item,phone:false},{...item,status:'rendering'},{...item,id:'../other'}];
    $('#tt-create').open=true;
    await $('#tt-refresh').onclick();
    assert.deepEqual(media.options.map(o=>o.value),['',item.id+'.mp4']);
    assert.ok(button.disabled);
    media.value=item.id+'.mp4';await media.onchange();
    assert.equal($('#tt-preview').src,'/api/roll/'+item.id+'/preview');
    $('#tt-caption').value='Invalid  spaces';button.click();
    assert.equal(requests.length,0);
    $('#tt-caption').value='My video';button.click();await settle();
    assert.deepEqual(requests[0].routine,{kind,media:item.id+'.mp4',caption:'My video'});
  }
});

test('A late gallery preview never replaces the newer selection',async()=>{
  const {env,$}=setup(),media=$('#tt-media');
  let resolveFirst;
  const preview=env.url;
  env.url=()=>new Promise(resolve=>{resolveFirst=resolve});
  media.value='a'.repeat(32)+'.mp4';
  const first=media.onchange();
  assert.ok($('#tt-post').disabled);
  env.url=preview;
  media.value='b'.repeat(32)+'.jpg';await media.onchange();
  resolveFirst('late');await first;
  assert.equal($('#tt-preview').src,'/api/roll/'+'b'.repeat(32)+'/preview');
});
