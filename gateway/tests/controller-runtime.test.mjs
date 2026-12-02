import {handleMcpRequest} from '../worker/index.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import {generateKeyPairSync,createHash,verify,webcrypto} from 'node:crypto';
import {spawnSync} from 'node:child_process';
import {controllerRuntimeConfig,controllerRuntimeTool,controllerRuntimeNative,controllerRuntimePair,controllerRuntimeEvent,pythonCanonical} from '../lib/controller-runtime.mjs';
import {discoverPage} from '../lib/discovery.mjs';
globalThis.crypto??=webcrypto;
const authority='a'.repeat(64),mac='b'.repeat(64),pi='c'.repeat(64),other='d'.repeat(64);
const keys=generateKeyPairSync('rsa',{modulusLength:2048});
const actor=createHash('sha256').update(keys.publicKey.export({type:'spki',format:'der'})).digest('hex');
const declaration={service_id:'site-controller',authority,controller_aliases:[mac,pi],operator_actor:actor};
class DB{
 constructor(){this.retained=new Map();this.scopes=new Map();this.created=false}
 prepare(sql){const db=this;let args=[];return{
  bind(...values){args=values;return this},
  async first(){
   if(sql.startsWith('SELECT name FROM sqlite_master'))return db.created?{name:'controller_runtime_scopes'}:null;
   if(sql.startsWith('SELECT site,')){
    if(!db.created)throw Error('D1_ERROR: no such table: controller_runtime_scopes: SQLITE_ERROR');
    return {site:'site',declaration:db.retained.get('site')??null};
   }
   if(sql.startsWith('SELECT declaration'))return db.retained.has(args[0])?{declaration:db.retained.get(args[0])}:null;
   if(sql.startsWith('SELECT site FROM controller_config'))return {site:'site'};
   if(sql.startsWith('SELECT service_id,authority FROM logical_service_scopes'))return db.scopes.get(args.join('|'))??null;
   throw Error('Unexpected query: '+sql);
  },
  async run(){
   if(sql.startsWith('CREATE TABLE')){db.created=true;return {}}
   if(sql.startsWith('INSERT INTO controller_runtime_scopes')){if(!db.retained.has(args[0]))db.retained.set(...args);return {}}
   if(sql.startsWith('INSERT INTO logical_service_scopes')){db.scopes.set(args.slice(0,3).join('|'),{service_id:args[3],authority:args[4]});return {}}
   throw Error('Unexpected mutation: '+sql);
  }
 }}
}
const env=()=>({DB:new DB(),CONTROLLER_RUNTIME_AUTHORITY:JSON.stringify(declaration),
 SERVICE_AUTHORITY_ORIGIN:'https://authority.example',CONTROLLER_RUNTIME_SIGNING_KEY:keys.privateKey.export({type:'pkcs8',format:'pem'})});
const envelope=controller=>({site:'site',realm:'site',operation:'provider.poll',
 arguments:{provider:other},id:'stable-request-id',...(controller?{controller}:{}),auth:{actor:other,signature:'YQ=='}});
async function fetched(fn,response=()=>Response.json({result:{ok:true}})){
 const original=globalThis.fetch,calls=[];
 globalThis.fetch=async(url,init)=>{calls.push({url,...init});return response(url,init)};
 try{return await fn(calls)}finally{globalThis.fetch=original}
}
test('disabled runtime preserves native routing without network calls',async()=>{
 await fetched(async calls=>{
  assert.equal(await controllerRuntimeConfig({}),null);
  assert.equal(await controllerRuntimeNative({DB:new DB()},JSON.stringify(envelope(pi))),null);
  assert.equal(calls.length,0);
 });
});
test('both aliases and an absent provider selector route to the same logical runtime without byte changes',async()=>{
 await fetched(async calls=>{
  const e=env();
  for(const selected of [mac,pi,authority,undefined]){
   const raw=JSON.stringify(envelope(selected)).replace('"arguments":{','"arguments":{"number":1.0,"large":9007199254740993,');
   assert.equal((await controllerRuntimeNative(e,raw)).status,200);
   assert.equal(calls.at(-1).body,raw);
   assert.equal(calls.at(-1).url,'https://authority.example/api/controller-runtimes/'+authority+'/call');
   assert.equal(calls.at(-1).redirect,'manual');
  }
 });
});
test('recorded native dispatch origin remains valid across another alias',async()=>{
 await fetched(async calls=>{
  const raw=JSON.stringify(envelope(mac));
  assert.equal((await controllerRuntimeNative(env(),raw,pi)).status,200);
  assert.equal(calls[0].body,raw);
 });
});
test('unrelated logical services remain outside controller scope',async()=>{
 await fetched(async calls=>{
  assert.equal(await controllerRuntimeNative(env(),JSON.stringify(envelope(other))),null);
  assert.equal(calls.length,0);
 });
});
test('resource status, acquisition and its continuation sign for the declared authority',async()=>{
 const e=env();
 e.SERVICE_AUTHORITY_DECLARATIONS=JSON.stringify([{service_id:'relays',authority:other,
  resources:['relay'],providers:['e'.repeat(64)]}]);
 await fetched(async calls=>{
  const status=await controllerRuntimeTool(e,'biome_invoke',{operation:'cap.resource.status',
   arguments:{resource:'relay'},request_id:'status'});
  assert.equal(JSON.parse(status.content[0].text).controller,other);
  const first=await controllerRuntimeTool(e,'biome_invoke',{operation:'cap.acquire',
   arguments:{contract:'relay.stream:1',resource:'relay',task:'watch'},request_id:'one'});
  const lease=JSON.parse(first.content[0].text);
  assert.equal(lease.controller,other);
  assert.equal(lease.next_call.controller,other);
  await controllerRuntimeTool(e,'biome_invoke',{...lease.next_call,request_id:'two'});
  const bodies=calls.filter(c=>c.url.endsWith('/call')).map(c=>JSON.parse(c.body));
  assert.deepEqual(bodies.map(x=>[x.controller,x.operation,x.id]),[[other,'cap.resource.status','status'],[other,'cap.acquire','one'],[other,'cap.lease','two']]);
  for(const {auth,...envelope} of bodies) {
   assert.equal(auth.actor,actor);
   assert.ok(verify('RSA-SHA256',Buffer.from(pythonCanonical(envelope)),keys.publicKey,Buffer.from(auth.signature,'base64')));
  }
 },url=>url.endsWith('/resolve')?Response.json({service_id:'relays',authority:other}):
   Response.json({result:{id:'lease',state:'fencing',next_call:{operation:'cap.lease',arguments:{lease:'lease'}}}}));
});
test('legacy logical status returns separately authorized catalog observations and preserves denials',async()=>{
 const e=env(),provider='e'.repeat(64);
 e.SERVICE_AUTHORITY_DECLARATIONS=JSON.stringify([{service_id:'relays',authority:other,resources:['relay'],providers:[provider]}]);
 const args={operation:'cap.resource.status',arguments:{resource:'relay'},request_id:'lookup'};
 for(const message of ['Operation is outside logical service scope','Permission denied']){
  await fetched(async calls=>{
   const reply=await controllerRuntimeTool(e,'biome_invoke',args);
   const ops=calls.filter(c=>c.url.endsWith('/call')).map(c=>JSON.parse(c.body).operation);
   if(message==='Permission denied'){
    assert.equal(reply.isError,true);
    assert.deepEqual(ops,['cap.resource.status']);
   }else{
    const value=JSON.parse(reply.content[0].text);
    assert.deepEqual(ops,['cap.resource.status','cap.discover']);
    assert.equal(value.state,'unknown');
    assert.equal(value.owners_visible,false);
    assert.deepEqual(value.providers,[{provider,state:'ready',execution_custody:false}]);
   }
  },(url,init)=>{
   if(url.endsWith('/resolve'))return Response.json({service_id:'relays',authority:other});
   const operation=JSON.parse(init.body).operation;
   if(operation==='cap.resource.status')return Response.json({error:message},{status:403});
   return Response.json({result:{offers:[{resource:'other',provider,state:'offline'},{resource:'relay',provider,state:'ready'}]}});
  });
 }
});
test('wrong site and realm are rejected before network forwarding',async()=>{
 await fetched(async calls=>{
  assert.equal((await controllerRuntimeNative(env(),JSON.stringify({...envelope(pi),site:'foreign'}))).status,403);
  assert.equal((await controllerRuntimeNative(env(),JSON.stringify({...envelope(pi),realm:'local'}))).status,400);
  assert.equal(calls.length,0);
 });
});
test('selected logical discovery paginates only the signed scoped capability catalog',async()=>{
 const e=env();
 e.SERVICE_AUTHORITY_DECLARATIONS=JSON.stringify([{service_id:'relays',authority:other,
  resources:['relay'],providers:['e'.repeat(64)]}]);
 const row=id=>({id,usage:{calls:[{operation:'cap.acquire'}]}});
 await fetched(async calls=>{
  const first=JSON.parse((await discoverPage(e,{section:'offers',controller:other,limit:1})).content[0].text);
  assert.equal(first.items[0].id,'a');assert.equal(first.items[0].usage.calls[0].controller,other);
  assert.equal(first.next_call.controller,other);assert.equal(first.section_total,2);
  const last=JSON.parse((await discoverPage(e,{controller:other,...first.next_call.arguments})).content[0].text);
  assert.equal(last.complete,true);assert.deepEqual(last.items.map(o=>o.id),['b']);
  assert.equal((await discoverPage(e,{controller:other,section:'contracts',cursor:first.next_cursor})).isError,true);
  assert.ok(calls.filter(c=>c.url.endsWith('/call')).every(c=>JSON.parse(c.body).operation==='cap.discover'));
 },url=>url.endsWith('/resolve')?Response.json({service_id:'relays',authority:other}):
   Response.json({result:{contracts:[],offers:[row('b'),row('a')]}}));
});
test('failed authority response never attempts native fallback',async()=>{
 await fetched(async calls=>{
  const r=await controllerRuntimeNative(env(),JSON.stringify(envelope(pi)));
  assert.equal(r.status,503);assert.equal(calls.length,1);
 },()=>new Response('',{status:503}));
});
test('network failure stays explicit and tells caller to reuse original request',async()=>{
 await fetched(async calls=>{
  const r=await controllerRuntimeNative(env(),JSON.stringify(envelope(pi)));
  assert.equal(r.status,503);assert.equal((await r.json()).retry_same_id,true);assert.equal(calls.length,1);
 },()=>{throw Error('offline')});
});
test('retained custody survives removal of both deployment flags',async()=>{
 const e=env();await controllerRuntimeConfig(e);
 const replacement={DB:e.DB,SERVICE_AUTHORITY_ORIGIN:e.SERVICE_AUTHORITY_ORIGIN};
 assert.equal((await controllerRuntimeConfig(replacement)).authority,authority);
 delete e.CONTROLLER_RUNTIME_AUTHORITY;
 assert.equal((await controllerRuntimeConfig(e)).authority,authority);
});
test('retained logical identity cannot change silently',async()=>{
 const e=env();await controllerRuntimeConfig(e);
 await assert.rejects(controllerRuntimeConfig({...e,CONTROLLER_RUNTIME_AUTHORITY:JSON.stringify({...declaration,authority:other})}),
  error=>error.status===409);
});
test('required runtime with missing config fails closed',async()=>{
 await assert.rejects(controllerRuntimeConfig({DB:new DB(),CONTROLLER_RUNTIME_REQUIRED:'1',SERVICE_AUTHORITY_ORIGIN:'https://authority.example'}));
});
test('unsafe origin and duplicate aliases fail before network',async()=>{
 await fetched(async calls=>{
  assert.equal((await controllerRuntimeNative({...env(),SERVICE_AUTHORITY_ORIGIN:'http://authority.example'},JSON.stringify(envelope(pi)))).status,503);
  assert.equal((await controllerRuntimeNative({...env(),CONTROLLER_RUNTIME_AUTHORITY:JSON.stringify({...declaration,controller_aliases:[pi,pi]})},JSON.stringify(envelope(pi)))).status,503);
  assert.equal(calls.length,0);
 });
});
test('only owner tool path signs; original request ID and selected alias are preserved',async()=>{
 const args={operation:'work.create',arguments:{title:'Example'},request_id:'request-original',controller:pi};
 await fetched(async calls=>{
  const r=await controllerRuntimeTool(env(),'biome_invoke',args);
  assert.equal(r.isError,undefined);
  const signed=JSON.parse(calls[0].body),auth=signed.auth;delete signed.auth;
  assert.equal(signed.id,args.request_id);assert.equal(signed.controller,pi);
  assert.equal(auth.actor,actor);
  assert.equal(verify('RSA-SHA256',Buffer.from(pythonCanonical(signed)),keys.publicKey,Buffer.from(auth.signature,'base64')),true);
  assert.deepEqual(signed.arguments,args.arguments);
 });
});
test('native actor is never elevated with the operator signer',async()=>{
 await fetched(async calls=>{
  const raw=JSON.stringify(envelope(pi));
  await controllerRuntimeNative(env(),raw);
  assert.equal(JSON.parse(calls[0].body).auth.actor,other);
  assert.equal(JSON.parse(calls[0].body).auth.signature,'YQ==');
 });
});
test('local maintenance and physical gateway operations retain their separate route',async()=>{
 await fetched(async calls=>{
  for(const a of [{realm:'local',operation:'work.list'},{operation:'maintenance.status'},{operation:'controller.status'}])
   assert.equal(await controllerRuntimeTool(env(),'biome_invoke',a),null);
  assert.equal(calls.length,0);
 });
});
test('pairing is URL-scoped and never an approval route',async()=>{
 await fetched(async calls=>{
  const raw='{"label":"untrusted","public_key":"example"}';
  assert.equal((await controllerRuntimePair(env(),'begin',raw,pi)).status,200);
  assert.equal(calls[0].url,'https://authority.example/api/controller-runtimes/'+authority+'/pair/begin');
  assert.equal(calls[0].body,raw);
  assert.equal((await controllerRuntimePair(env(),'approve',raw,pi)).status,400);
  assert.equal(calls.length,1);
 });
});
test('signing canonical form matches Python for real wire JSON, including numeric keys and Unicode',()=>{
 const cases=[
  {z:'é😀\u007f\n',a:'text',n:0.000001,s:1e21,b:9007199254740992},
  {'10':10,'2':2,'\uffff':1,'😀':2,'a':null},
  [1e-7,1e-6,0.0001,1.2345678901234567e-6,1.2e21,-0,-1e-8,1.2345678901234568e21],
  envelope(pi)
 ];
 for(const value of cases){
  const p=spawnSync('python3',['-c','import sys,json;print(json.dumps(json.load(sys.stdin),sort_keys=True,separators=(",",":"),allow_nan=False))'],{input:JSON.stringify(value),encoding:'utf8'});
  assert.equal(p.status,0,p.stderr);assert.equal(pythonCanonical(value),p.stdout.trim());
 }
});

test('authenticated event mutations retain producer alias and verified owner context',async()=>{
 const e={...env(),CONTROLLER_RUNTIME_AUTHORITY:JSON.stringify({...declaration,event_default_controller:pi})};
 await fetched(async calls=>{
  const value=await controllerRuntimeEvent(e,'change',{method:'events/subscribe',params:{arguments:{}},owner:'owner-1',grant:'grant-1'});
  assert.deepEqual(value,{result:{ok:true}});
  const wire=JSON.parse(calls[0].body);
  assert.equal(wire.operation,'gateway.events.change');assert.equal(wire.controller,pi);
  assert.equal(wire.arguments.controller,pi);assert.equal(wire.arguments.owner,'owner-1');assert.equal(wire.arguments.grant,'grant-1');
 });
});
test('general tool invocation cannot forge internal event owner context',async()=>{
 await fetched(async calls=>{
  const value=await controllerRuntimeTool(env(),'biome_invoke',{operation:'gateway.events.change',arguments:{owner:'other',grant:null},request_id:'forge'});
  assert.equal(value.isError,true);assert.equal(value.structuredContent.status,403);assert.equal(calls.length,0);
 });
});
test('an operator using a worker claim receives a non-retryable permission denial and a readback',async()=>{
 const id='wait-42',operation='delegation.worker.claim',claimant='grok-run';
 await fetched(async calls=>{
  const result=await controllerRuntimeTool(env(),'biome_invoke',{controller:pi,operation,arguments:{id,claimant},request_id:'contact-1'});
  assert.equal(result.isError,true);
  assert.equal(result.structuredContent.status,403);
  assert.equal(result.structuredContent.error_code,'PERMISSION_DENIED');
  assert.equal(result.structuredContent.retry_same_id,false);
  assert.deepEqual(result.structuredContent.next_call,{operation:'delegation.get',arguments:{id},controller:pi});
  assert.deepEqual(calls.map(call=>JSON.parse(call.body).operation),[operation]);
 },()=>Response.json({error:'One enrolled delegation target required'},{status:403}));
});
test('a worker feed denied to the operator preserves its cursor for the operator feed',async()=>{
 const operation='delegation.worker.feed',page={after:115,limit:2};
 await fetched(async calls=>{
  const result=await controllerRuntimeTool(env(),'biome_invoke',{controller:pi,operation,arguments:page,request_id:'feed-1'});
  assert.equal(result.structuredContent.error_code,'PERMISSION_DENIED');
  assert.deepEqual(result.structuredContent.next_call,{operation:'delegation.feed',arguments:page,controller:pi});
  assert.deepEqual(calls.map(call=>JSON.parse(call.body).operation),[operation]);
 },()=>Response.json({error:'One enrolled delegation target required'},{status:403}));
});
test('delegation completion returns the stored outcome and a separately readable workflow state',async()=>{
 const id='wait-42',claimant='grok-run',error='Only one stream bound';
 const record={id,claimant,error,state:'failed',kind:'delegate',run:'run-42'};
 await fetched(async()=>{
  const e=env();
  const completed=await controllerRuntimeTool(e,'biome_invoke',{operation:'delegation.complete',arguments:{id,claimant,error},request_id:'report-1'});
  assert.deepEqual(completed.structuredContent,{...record,next_call:{operation:'delegation.get',arguments:{id},controller:authority}});
  assert.deepEqual(JSON.parse(completed.content[0].text),completed.structuredContent);
  const read=await controllerRuntimeTool(e,'biome_invoke',{...completed.structuredContent.next_call,request_id:'verify-1'});
  assert.deepEqual(read.structuredContent,{...record,run_state:'failed'});
 },(_url,init)=>Response.json({result:JSON.parse(init.body).operation==='delegation.get'?{...record,run_state:'failed'}:record}));
});
test('local event subscriptions retain local producer behavior',async()=>{
 await fetched(async calls=>{
  assert.equal(await controllerRuntimeEvent(env(),'change',{params:{arguments:{realm:'local'}}}),null);
  assert.equal(await controllerRuntimeEvent(env(),'grok',{args:{realm:'local'}}),null);
  assert.equal(calls.length,0);
 });
});

test('pairing finish adapts the public proof envelope without changing signed values',async()=>{
 await fetched(async calls=>{
  const proof={site:'site',challenge:'f'.repeat(64),key:other,signature:'YQ=='};
  const response=await controllerRuntimePair(env(),'finish',JSON.stringify(proof),pi);
  assert.equal(response.status,200);
  assert.deepEqual(JSON.parse(calls[0].body),{proof:{key:proof.key,signature:proof.signature}});
  assert.deepEqual(await response.json(),{result:{ok:true}});
  assert.equal((await controllerRuntimePair(env(),'finish',JSON.stringify({...proof,site:'foreign'}),pi)).status,403);
  assert.equal(calls.length,1);
 });
});


test('a signed runtime redirect is rejected without sending the envelope to another host',async()=>{
 await fetched(async calls=>{
  const raw=JSON.stringify(envelope(mac));
  const response=await controllerRuntimeNative(env(),raw);
  assert.equal(response.status,503);
  assert.equal(calls.length,1);
  assert.equal(calls[0].redirect,'manual');
  assert.equal(calls[0].body,raw);
 },()=>new Response(null,{status:307,headers:{Location:'https://other.example/forward'}}));
});

test('native and MCP preserve trusted placement fences without changing operation data',async()=>{
 const headers={'X-Biome-Boot-Epoch':'boot-42','X-Biome-Grant-Generation':'7'};
 const fence={service_id:'site-controller',boot_epoch:'boot-42',grant_generation:7};
 for(const [status,body] of [[200,{result:[{id:'lease'}]}],[202,{result:{id:'lease'},durability:'durability_pending'}],
      [429,{error:'Managed controller busy',band:'read',retry_after:1}]]){
  await fetched(async()=>{
   const raw=await controllerRuntimeNative(env(),JSON.stringify(envelope(pi)));
   assert.equal(raw.status,status);
   assert.equal(raw.headers.get('X-Biome-Boot-Epoch'),'boot-42');
   assert.equal(raw.headers.get('X-Biome-Grant-Generation'),'7');
   const response=await controllerRuntimeTool(env(),'biome_invoke',{
    operation:'cap.lease.list',arguments:{},request_id:'checked-'+status});
   assert.deepEqual(response._meta['biomerte/controller_fence'],fence);
   if(status===200){
    assert.deepEqual(JSON.parse(response.content[0].text),body.result);
    assert.equal(response.structuredContent,undefined);
   }else if(status===202){
    assert.deepEqual(response.structuredContent,{id:'lease',status:202,durability:'durability_pending',request_id:'checked-202'});
   }else{
    assert.equal(response.structuredContent.status,429);
    assert.equal(response.structuredContent.retry_after,1);
   }
  },()=>Response.json(body,{status,headers}));
 }
});
test('older or incomplete fence headers do not produce a synthetic placement token',async()=>{
 for(const headers of [{},{'X-Biome-Boot-Epoch':'boot-42'},
     {'X-Biome-Boot-Epoch':'boot-42','X-Biome-Grant-Generation':'9007199254740993'}]){
  await fetched(async()=>{
   const native=await controllerRuntimeNative(env(),JSON.stringify(envelope(pi)));
   assert.equal(native.headers.has('X-Biome-Boot-Epoch'),false);
   assert.equal(native.headers.has('X-Biome-Grant-Generation'),false);
   const mcp=await controllerRuntimeTool(env(),'biome_work_list',{});
   assert.equal(mcp._meta,undefined);
   assert.deepEqual(JSON.parse(mcp.content[0].text),{ok:true});
  },()=>Response.json({result:{ok:true}},{headers}));
 }
});
test('MCP status combines only identical observed fences across legacy reads',async()=>{
 const body={result:{}};
 for(const mixed of [false,true]){
  let gen=2;
  await fetched(async()=>{
   const mcp=await controllerRuntimeTool(env(),'biome_status',{});
   assert.equal(mcp._meta?.['biomerte/controller_fence']?.grant_generation,mixed?undefined:2);
  },(_url,init)=>{
   const {operation}=JSON.parse(init.body);
   if(['system.status','system.health'].includes(operation))return Response.json({error:'Unknown operation'},{status:404});
   return Response.json(body,{headers:{'X-Biome-Boot-Epoch':'boot-42','X-Biome-Grant-Generation':String(mixed?gen++:gen)}});
  });
 }
});

test('native and MCP preserve the same locally committed pending lease without retry',async()=>{
 const lease={id:'owned-lease',state:'released',generation:7},id='same-release';
 await fetched(async calls=>{
  const native=await controllerRuntimeNative(env(),JSON.stringify(envelope(pi)));
  assert.equal(native.status,202);
  assert.deepEqual(await native.json(),{result:lease,durability:'durability_pending'});
  const result=await controllerRuntimeTool(env(),'biome_invoke',{operation:'cap.release',
    arguments:{lease:lease.id},request_id:id});
  const expected={...lease,status:202,durability:'durability_pending',request_id:id};
  assert.deepEqual(result.structuredContent,expected);
  assert.deepEqual(JSON.parse(result.content[0].text),expected);
  assert.equal(result.isError,undefined);
  assert.equal(calls.length,2);
 },()=>Response.json({result:lease,durability:'durability_pending'},{status:202}));
});

test('signed result and lease reads preserve plain upstream overload and outage responses',async()=>{
 for(const [status,operation,message] of [
  [429,'cap.status','The shared controller runtime is busy'],
  [503,'cap.lease','The shared controller runtime is temporarily unavailable']
 ]){
  await fetched(async calls=>{
   const id='stable-'+operation;
   const result=await controllerRuntimeTool(env(),'biome_invoke',{
    operation,arguments:operation==='cap.status'?{operation:'existing'}:{lease:'existing'},request_id:id
   });
   assert.equal(calls.length,1);
   assert.equal(JSON.parse(calls[0].body).id,id);
   assert.equal(result.isError,true);
   assert.equal(result.structuredContent.status,status);
   assert.equal(result.structuredContent.retry_same_id,true);
   assert.equal(result.content[0].text,message);
  },()=>new Response('upstream detail',{status}));
 }
});

test('native and operator failures identify a transport deadline and preserve a stable request ID',async()=>{
 const args={operation:'cap.acquire',arguments:{task:'probe',contract:'test:1'},request_id:'same-request'};
 await fetched(async calls=>{
  const e=env(),raw=JSON.stringify(envelope(mac));
  const native=await controllerRuntimeNative(e,raw);
  const operator=await controllerRuntimeTool(e,'biome_invoke',args);
  const details=operator.structuredContent;
  assert.equal(details.status,503);
  assert.equal(details.dependency,'authority_rpc');
  assert.equal(details.reason,'reply_timeout');
  assert.equal(details.retry_same_id,true);
  assert.equal((await native.json()).reason,details.reason);
  assert.equal(calls[0].body,raw);
  assert.equal(JSON.parse(calls[1].body).id,args.request_id);
  assert.equal(calls.length,4);
  assert.equal(details.request_id,args.request_id);
  assert.ok(calls.slice(1).every(c=>c.body===calls[1].body));
 },()=>new Response('Authority RPC deadline exceeded',{status:503}));
});

test('an ambiguous legacy 503 identifies the observed placement after bounded identical retries',async()=>{
 const e={...env(),maintenanceActor:'owner',STREAM_ROUTER_SECRET:'test-secret'};
 const args={operation:'cap.acquire',arguments:{task:'test'},request_id:'one-acquire'};
 await fetched(async calls=>{
  const r=await controllerRuntimeTool(e,'biome_invoke',args);
  assert.equal(r.structuredContent.dependency,'service_placement');
  assert.equal(r.structuredContent.reason,'awaiting_state_preparation');
  assert.deepEqual(r.structuredContent.placement,{state:'awaiting_state_preparation',worker_id:pi});
  assert.equal(calls.filter(c=>c.method==='POST').length,3);
 },url=>url.endsWith('/status')?Response.json({
  protocol:'biomerte-service-coordinator/1',services:{'site-controller':{
   service_id:'site-controller',manifest_revision:'e'.repeat(64),state:'awaiting_state_preparation',
   candidates:[],conflicting_revisions:[],desired_manifest:null,owner:{worker_id:pi}
  }}}):new Response('Service authority is unavailable',{status:503}));
});

test('a lost reply to a committed acquire reuses the signed bytes and returns the one lease',async()=>{
 const e=env(),receipts=new Map();let posts=0;
 await fetched(async calls=>{
  const args={operation:'cap.acquire',arguments:{contract:'sensor:1'},request_id:'caller-key'};
  const answer=await controllerRuntimeTool(e,'biome_invoke',args);
  assert.deepEqual(JSON.parse(answer.content[0].text),{lease:'lease-1'});
  assert.equal(receipts.size,1);assert.equal(posts,2);
  assert.equal(calls[0].body,calls[1].body);
 },(_url,request)=>{
  posts++;const {id}=JSON.parse(request.body);
  if(!receipts.has(id))receipts.set(id,{lease:'lease-'+(receipts.size+1)});
  if(posts===1)throw Error('reply lost after commit');
  return Response.json({result:receipts.get(id)});
 });
});
test('explicit upstream denial of replay stops after the first attempt',async()=>{
 const args={operation:'stream.open',arguments:{},request_id:'no-replay'};
 await fetched(async calls=>{
  const result=await controllerRuntimeTool(env(),'biome_invoke',args);
  assert.equal(calls.length,1);
  assert.equal(result.structuredContent.retry_same_id,false);
  assert.equal(result.structuredContent.request_id,args.request_id);
 },()=>Response.json({error:'Service authority is unavailable',retry_same_id:false},{status:503}));
});
test('deadline, missing socket, disconnect and checkpoint failure include the independent placement',async()=>{
 const e={...env(),maintenanceActor:'owner',STREAM_ROUTER_SECRET:'test-secret'};
 for(const [message,dependency,reason] of [
  ['Authority RPC deadline exceeded','authority_rpc','reply_timeout'],
  ['Authority socket not connected','authority_socket','not_connected'],
  ['Service placement grant_expired','service_placement','grant_expired'],
  ['Authority socket disconnected','authority_socket','disconnected'],
  ['Service checkpoint transport unavailable','checkpoint_transport','unavailable']]){
  await fetched(async calls=>{
   const reply=await controllerRuntimeTool(e,'biome_invoke',{operation:'cap.lease.list',arguments:{},request_id:'read-orphans'});
   assert.deepEqual(reply.structuredContent.placement,{state:'active',worker_id:'mac'});
   assert.equal(reply.structuredContent.dependency,dependency);assert.equal(reply.structuredContent.reason,reason);
   assert.equal(calls.length,2);
  },url=>url.endsWith('/status')?Response.json({protocol:'biomerte-service-coordinator/1',services:{
   'site-controller':{service_id:'site-controller',manifest_revision:'e'.repeat(64),state:'active',
    candidates:[],conflicting_revisions:[],desired_manifest:null,owner:{worker_id:'mac'}}}}):new Response(message,{status:503}));
 }
});
test('partial aggregate health and release metadata survive failure of one status part',async()=>{
 const e={...env(),CF_GATEWAY_COMMIT:'1'.repeat(40)},metadata={commit:'f'.repeat(40),image_digest:'sha256:'+'3'.repeat(64)};
 await fetched(async calls=>{
  const reply=await controllerRuntimeTool(e,'biome_status',{});
  const report=JSON.parse(reply.content[0].text);
  assert.equal(calls.length,1);assert.equal(JSON.parse(calls[0].body).operation,'system.status');
  assert.equal(report.controller.site,'site');assert.deepEqual(report.health.consumer_health,{ok:true});
  assert.equal(report.cluster,null);assert.equal(report.site_runtime.state,'degraded');
  assert.deepEqual(report.errors,{'cluster.status':'cluster read failed'});
  assert.deepEqual(report.components.checkpoint_helper,metadata);assert.equal(report.components.cf_gateway.commit,e.CF_GATEWAY_COMMIT);
  assert.deepEqual(report.components.heroku_gateway,{commit:null,image_digest:null});
 },()=>Response.json({result:{controller:{site:'site'},progress:{ok:true},errors:{'cluster.status':'cluster read failed'},
  components:{checkpoint_helper:metadata}}}));
});
test('older controllers retain independent status parts when aggregate read is absent',async()=>{
 await fetched(async calls=>{
  const answer=JSON.parse((await controllerRuntimeTool(env(),'biome_status',{})).content[0].text);
  assert.equal(calls.length,5);assert.ok(answer.errors['cluster.status']);
  assert.deepEqual(answer.controller,{ok:true});assert.deepEqual(answer.health.consumer_health,{ok:true});
 },(_url,init)=>{
  const {operation}=JSON.parse(init.body);
  if(['system.status','system.health'].includes(operation))return Response.json({error:'Unknown operation: '+operation},{status:404});
  if(operation==='cluster.status')return new Response('Authority RPC deadline exceeded',{status:503});
  return Response.json({result:{ok:true}});
 });
});

test('band-local pressure preserves the server retry interval without an internal retry',async()=>{
 await fetched(async calls=>{
  const result=await controllerRuntimeTool(env(),'biome_invoke',{operation:'cap.invoke',arguments:{},request_id:'busy-read'});
  assert.equal(calls.length,1);assert.equal(result.structuredContent.status,429);
  assert.equal(result.structuredContent.retry_after,1);assert.equal(result.structuredContent.band,'read');
 },()=>Response.json({error:'Managed controller is busy',band:'read',retry_after:1},{status:429}));
});

test('session MCP aliases preserve flat arguments, fencing, route and receipt identity',async()=>{
 const {runTool}=await import('../lib/bridge.mjs');
 const e=env();
 await fetched(async calls=>{
  const scenarios={acquire:{robot:'spider',task:'mapping',purpose:'survey'},renew:{session_id:'held',generation:3,ttl_s:70},
   release:{session_id:'held',generation:3},status:{session_id:'held'}};
  for(const [action,inputs] of Object.entries(scenarios)){
   const result=await runTool(e,'biome_session_'+action,{...inputs,controller:mac,...(action==='status'?{}:{request_id:'id-'+action})});
   assert.equal(result.isError,undefined);
   const raw=JSON.parse(calls.at(-1).body);assert.deepEqual(raw.arguments,inputs);
   assert.equal(raw.operation,'session.'+action);assert.equal(raw.controller,mac);
   assert.ok(raw.id);if(action!=='status')assert.equal(raw.id,'id-'+action);
  }
  assert.ok((await runTool(e,'biome_session_release',{session_id:'held',generation:3})).isError);
  assert.equal(calls.length,4);
 });
});
test('robots discovery forwards requirements and the world coordinate goal to the authority',async()=>{
 const {discoverPage}=await import('../lib/discovery.mjs');
 await fetched(async calls=>{
  const args={section:'robots',requirements:{sensors:['lidar'],localized_in:'house'},goal:{world_id:'house',x_m:1,y_m:2}};
  const result=await discoverPage(env(),args);assert.equal(result.isError,undefined);
  assert.deepEqual(JSON.parse(calls[0].body).arguments,args);
 });
});

test('timed owner RPC preserves the entire native result and its placement metadata',async()=>{
 const conf=env(),db=conf.DB,origin='https://bus.test';
 conf.BIOME_OWNER_EMAIL='owner@example.test';
 let now=100;
 const prepare=db.prepare.bind(db);
 db.prepare=sql=>sql.startsWith('SELECT user_id FROM biome_owner')?
  {async first(){now+=9;return {user_id:'owner'}}}:prepare(sql);
 const args={operation:'cap.leases',arguments:{},request_id:'timed-owner',controller:pi};
 await fetched(async()=>{
  const original=await controllerRuntimeTool(conf,'biome_invoke',args);
  const request=new Request(origin+'/mcp',{method:'POST',headers:{
   'oai-authenticated-user-id':'owner','oai-authenticated-user-email':conf.BIOME_OWNER_EMAIL},
   body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name:'biome_invoke',arguments:args}})});
  const response=await handleMcpRequest(request,conf,()=>now);
  const {result}=await response.json();
  assert.deepEqual(result,{...original,_meta:{...original._meta,'biomerte/worker-timing':{auth_ms:9,total_ms:29}}});
  assert.ok(Array.isArray(JSON.parse(result.content[0].text)));
 },()=>{
  now+=20;
  return Response.json({result:[{id:'lease'}]}, {headers:{
   'X-Biome-Boot-Epoch':'timing-epoch','X-Biome-Grant-Generation':'7'}});
 });
});

test('twenty independently authenticated request contexts validate retained routing with twenty reads',async()=>{
 const e=env();
 await controllerRuntimeConfig(e);
 const statements=[],prepare=e.DB.prepare.bind(e.DB);
 e.DB.prepare=sql=>{statements.push(sql);return prepare(sql)};
 const results=await Promise.all(Array.from({length:20},()=>controllerRuntimeConfig({...e})));
 assert.ok(results.every(result=>result.authority===authority));
 assert.equal(statements.length,20);
 assert.ok(statements.every(sql=>sql.startsWith('SELECT site,')));
 e.DB.retained.set('site',JSON.stringify({...declaration,authority:other}));
 await assert.rejects(controllerRuntimeConfig({...e}),error=>error.status===409);
});
