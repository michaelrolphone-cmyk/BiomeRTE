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
  env.s.phoneTask={id:1,status:'active'};env.refresh();assert.ok(!like.disabled);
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

test('New shortcuts can replace active, waiting, retrying and blocked phone tasks',async()=>{
  const {env,$,h,requests}=setup();
  for(const status of ['active','waiting','retrying','blocked']){
    env.s.phoneTask={id:status,status};
    const query=$('#tt-query');query.value='yoga';env.refresh();
    $('#tt-search').click();await settle();
    assert.deepEqual(requests.at(-1)?.routine,{kind:'search',query:'yoga'});
    assert.equal(requests.pop().action,'tiktok');
    assert.equal(requests.length,0);
  }
  env.s.phoneTask={id:'fresh',status:'active'};
  h.busy=true;env.refresh();assert.ok($('#tt-search').disabled);
  h.busy=false;env.s.paused=true;env.refresh();assert.ok($('#tt-search').disabled);
});

test('Android task status stays passive with only an optional stop action',()=>{
  const html=readFileSync(new URL('../web/index.html',import.meta.url),'utf8');
  assert.doesNotMatch(html,/id="(?:approval|approval-dot|attention|review-phone|goal-resume|phone-task)"/);
  assert.doesNotMatch(script,/phone-approval|phoneApproval|goal-resume/);
  const {env,$}=setup();
  const progress=script.slice(script.indexOf('function phoneProgress(){'),script.indexOf('function notifyPhone('));
  env.human=String;
  vm.runInNewContext(progress+';this.paint=phoneProgress',env);
  env.paint();assert.ok($('#phone-progress').hidden);
  for(const status of ['active','retrying','blocked','done','cancelled']){
    env.s.phoneTask={status,goal:'Browse TikTok',step:'Watching'};
    env.paint();
    assert.equal($('#phone-stop').hidden,['done','cancelled'].includes(status));
    assert.ok($('#phone-state').textContent.includes('Browse TikTok'));
  }
});

test('Comment stays with the original clip even after the screen changes',async()=>{
  const {env,$,h,requests}=setup(),input=$('#tt-comment'),post=$('#tt-send-comment');
  h.videoItem='first';
  input.value='Great timing!';
  input.oninput();
  assert.equal(post.disabled,false);
  h.videoItem='second';
  post.click();
  assert.equal(requests.length,0);
  input.value='';input.oninput();
  input.value='Nice work!';input.oninput();
  post.click();await settle();
  assert.equal(requests.length,1);
  assert.equal(requests[0].item,'second');
  assert.deepEqual(requests[0].routine,{kind:'comment',text:'Nice work!'});
  assert.equal(input.value,'');
});
