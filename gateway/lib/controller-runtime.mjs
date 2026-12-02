import {controllerFence,copyFenceHeaders} from './authority-fence.mjs';
import {logProviderFailure} from './diagnostics.mjs';
import {declaredServiceScope,logicalServiceCall} from './service-authorities.mjs';
import {projectLogicalOffers} from './logical-catalog.mjs';
// One durable site runtime, independent of the two physical gateway links.
// Only owner-authenticated runTool calls may use the dedicated operator signer.
const hash=v=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const object=v=>v!==null&&typeof v==='object'&&!Array.isArray(v);
const fault=(message,status=503,dependency='controller_configuration',reason='unavailable')=>
 Object.assign(Error(message),{status,runtimePublic:true,dependency,reason});
const transportFaults=new Map([
 ['Authority RPC deadline exceeded',['authority_rpc','reply_timeout']],
 ['Authority socket not connected',['authority_socket','not_connected']],
 ['Authority socket disconnected',['authority_socket','disconnected']],
 ['Authority placement is not admitted',['service_placement','not_admitted']],
 ['Service placement changed during request',['service_placement','changed']],
 ['Service placement grant_expired',['service_placement','grant_expired']],
 ['Service discovery restart grace',['service_placement','restart_grace']],
 ['Service authority is unavailable',['authority_rpc','unavailable']],
 ['Service checkpoint transport unavailable',['checkpoint_transport','unavailable']],
 ['Service effect admission is unavailable',['service_placement','not_admitted']],
 ['Managed controller request expired before dispatch',['controller_queue','expired']],
 ['Managed controller busy',['controller_queue','busy']],
]);
function upstreamFault(status,message){
 const known=transportFaults.get(message);
 if(known)return fault(message,status,...known);
 if(status===429)return fault(message||'The shared controller runtime is busy',429,'controller_queue','busy');
 return fault(message||(status===503?'The shared controller runtime is temporarily unavailable':'Controller runtime reply unavailable'),
  status,'controller_runtime','upstream_response');
}
const requestFaultCodes=new Map([[400,'INVALID_ARGUMENT'],[401,'UNAUTHENTICATED'],[403,'PERMISSION_DENIED'],
 [404,'NOT_FOUND'],[409,'CONFLICT'],[410,'GONE'],[413,'PAYLOAD_TOO_LARGE']]);
const failureDetails=error=>({error_code:requestFaultCodes.get(error.status)??'CONTROLLER_RUNTIME_UNAVAILABLE',status:error.status??503,
 dependency:error.dependency??'controller_configuration',reason:error.reason??'unavailable',...(error.placement?{placement:error.placement}:{}),retry_same_id:error.retrySameId??(error.status!==401&&error.status!==403),
 ...(error.nextCall?{next_call:error.nextCall}:{}),
 ...(error.requestId?{request_id:error.requestId}:{}),
 ...(error.band?{band:error.band}:{}),...(error.retryAfter!==undefined?{retry_after:error.retryAfter}:{})});
function admissionDetails(error,body){
 if(error.status!==429)return;
 if(typeof body?.band==='string'&&/^[a-z_]{1,48}$/.test(body.band))error.band=body.band;
 if(Number.isFinite(body?.retry_after)&&body.retry_after>=0)error.retryAfter=body.retry_after;
}
const configured=new WeakMap();
const bundledCommit=null; // Stamped by the Worker bundler for a clean source checkout.
const component=value=>({
 commit:typeof value?.commit==='string'&&/^[a-f0-9]{40}$/.test(value.commit)?value.commit:null,
 image_digest:typeof value?.image_digest==='string'&&/^sha256:[a-f0-9]{64}$/.test(value.image_digest)?value.image_digest:null
});
function componentReport(env,components={},heroku){
 return {controller_app:component(components.controller_app),service_daemon:component(components.service_daemon),
  checkpoint_helper:component(components.checkpoint_helper),heroku_gateway:component(heroku??components.heroku_gateway),
  cf_gateway:component({commit:bundledCommit??env.CF_GATEWAY_COMMIT,image_digest:env.CF_GATEWAY_IMAGE_DIGEST})};
}
const success=value=>({content:[{type:'text',text:JSON.stringify(value)}]});
const failure=error=>({isError:true,content:[{type:'text',text:error.runtimePublic?error.message:'Controller runtime unavailable'}],
 structuredContent:failureDetails(error)});
function validDeclaration(value){
 if(!object(value)||Object.keys(value).some(k=>!['service_id','authority','controller_aliases','operator_actor','event_default_controller'].includes(k))||
    typeof value.service_id!=='string'||!value.service_id||!hash(value.authority)||!hash(value.operator_actor)||
    !Array.isArray(value.controller_aliases)||!value.controller_aliases.length||
    value.controller_aliases.some(v=>!hash(v)||v===value.authority)||
    new Set(value.controller_aliases).size!==value.controller_aliases.length||
    value.event_default_controller!==undefined&&!value.controller_aliases.includes(value.event_default_controller))
  throw fault('Invalid controller runtime declaration');
 return {service_id:value.service_id,authority:value.authority,
         controller_aliases:[...value.controller_aliases].sort(),operator_actor:value.operator_actor,
         ...(value.event_default_controller===undefined?{}:{event_default_controller:value.event_default_controller})};
}
function serviceOrigin(env){
 let url;try{url=new URL(env.SERVICE_AUTHORITY_ORIGIN)}catch{throw fault('Controller runtime origin unavailable')}
 if(url.protocol!=='https:'||url.username||url.password||url.pathname!=='/'||url.search||url.hash)
  throw fault('Invalid controller runtime origin');
 return url.origin;
}
export async function controllerRuntimeConfig(env){
 const raw=env.CONTROLLER_RUNTIME_AUTHORITY??'';
 const previous=configured.get(env);
 if(previous?.raw===raw)return {...previous.value,origin:serviceOrigin(env)};
 if(!raw&&!env.CONTROLLER_RUNTIME_REQUIRED&&!previous){
  if(!env.DB)return null;
  const table=await env.DB.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='controller_runtime_scopes'").first();
  if(!table)return null;
 }
 // A request may carry a freshly wrapped environment even in a warm isolate.
 // Read both authoritative rows together. Only first enrollment needs a write.
 const select=()=>env.DB.prepare(`SELECT site,(SELECT declaration FROM controller_runtime_scopes s
    WHERE s.site=c.site) AS declaration FROM controller_config c WHERE c.id=1`).first();
 let config;
 try{config=await select()}catch(error){
  if(!/no such table: (?:main\.)?controller_runtime_scopes\b/i.test(String(error?.message)))throw error;
  await env.DB.prepare('CREATE TABLE IF NOT EXISTS controller_runtime_scopes(site TEXT PRIMARY KEY,declaration TEXT NOT NULL)').run();
  config=await select();
 }
 if(!config?.site)throw fault('Controller site is unavailable');
 let declared;
 try{declared=raw?validDeclaration(JSON.parse(raw)):config.declaration?validDeclaration(JSON.parse(config.declaration)):null}
 catch{throw fault('Invalid controller runtime declaration')}
 if(!declared){if(!raw&&!env.CONTROLLER_RUNTIME_REQUIRED)return null;throw fault('Required controller runtime has no retained declaration');}
 const encoded=JSON.stringify(declared);
 if(config.declaration!==null&&config.declaration!==undefined){
  if(config.declaration!==encoded)throw fault('Controller runtime custody changed; explicit migration is required',409);
 }else{
  await env.DB.prepare('INSERT INTO controller_runtime_scopes(site,declaration) VALUES(?,?) ON CONFLICT(site) DO NOTHING').bind(config.site,encoded).run();
  const retained=await select();
  if(retained?.site!==config.site||retained.declaration!==encoded)throw fault('Controller runtime declaration changed concurrently',409);
 }
 const value={...declared,site:config.site,origin:serviceOrigin(env)};
 configured.set(env,{raw,value});return value;
}

const statusFields=(value,fields)=>Object.fromEntries(fields.filter(key=>Object.hasOwn(value,key)).map(key=>[key,value[key]]));
// Independent owner recovery read. The coordinator credential stays inside the
// gateway; this path cannot select another service or perform a coordinator write.
export async function controllerRuntimeStatus(env,args,timeoutMs=30000){
 try{
  if(typeof env.maintenanceActor!=='string'||!env.maintenanceActor)
   throw fault('Owner sign-in required',403);
  if(args.controller!==undefined||args.provider_context!==undefined||
     (args.realm??'site')!=='site'||!object(args.arguments)||Object.keys(args.arguments).length)
   throw fault('Controller runtime status accepts empty arguments in the site realm and no selector',400);
  const config=await controllerRuntimeConfig(env);
  if(!config)throw fault('Controller runtime is not configured');
  if(typeof env.STREAM_ROUTER_SECRET!=='string'||!env.STREAM_ROUTER_SECRET)
   throw fault('Controller runtime coordinator authentication unavailable');
  const key=await crypto.subtle.importKey('raw',new TextEncoder().encode(env.STREAM_ROUTER_SECRET),
   {name:'HMAC',hash:'SHA-256'},false,['sign']);
  const signature=await crypto.subtle.sign('HMAC',key,new TextEncoder().encode('biomerte/service-coordinator/v1'));
  const credential=Array.from(new Uint8Array(signature),byte=>byte.toString(16).padStart(2,'0')).join('');
  let response;
  try{response=await fetch(config.origin+'/api/service-coordinator/status',{
   method:'GET',headers:{Authorization:'Bearer '+credential},redirect:'manual',
   signal:AbortSignal.timeout(timeoutMs)
  })}catch{throw fault('Controller runtime coordinator status unavailable')}
  if(response.status!==200)throw fault('Controller runtime coordinator returned HTTP '+response.status);
  let status;
  try{status=await response.json()}catch{throw fault('Invalid controller runtime coordinator status')}
  if(!object(status)||status.protocol!=='biomerte-service-coordinator/1'||!object(status.services))
   throw fault('Invalid controller runtime coordinator status');
  const row=Object.hasOwn(status.services,config.service_id)?status.services[config.service_id]:null;
  if(row!==null&&(!object(row)||row.service_id!==config.service_id||!hash(row.manifest_revision)||
     !Array.isArray(row.candidates)||!Array.isArray(row.conflicting_revisions)||
     !(row.owner===null||object(row.owner))||
     !(row.desired_manifest===null||object(row.desired_manifest))))
   throw fault('Invalid controller runtime coordinator status');
  const manifest=row?.desired_manifest;
  if(manifest&&(manifest.id!==config.service_id||manifest.revision!==row.manifest_revision||
     manifest.authority?.kind!=='controller'||manifest.authority?.id!==config.authority))
   throw fault('Controller runtime coordinator identity mismatch');
  const coordinator=statusFields(status,['protocol','authority_mode','boot_epoch','max_lease_ttl_s',
   'boot_grace_remaining_s','supported_features','durable_witness_ready']);
  coordinator.authority_transport=object(status.authority_transport)?
   statusFields(status.authority_transport,['registration_timeout_s','rpc_timeout_s']):null;
  let service=null;
  if(row){
   service=statusFields(row,['service_id','manifest_revision','state','conflicting_revisions','desired_manifest']);
   service.owner=row.owner===null?null:statusFields(row.owner,['worker_id','worker_incarnation','lease_ttl_s','draining']);
   service.candidates=row.candidates.map(candidate=>{
    if(!object(candidate))throw fault('Invalid controller runtime coordinator status');
    return {...statusFields(candidate,['worker_id','worker_incarnation','reason']),
     checkpoint:object(candidate.checkpoint)?
      statusFields(candidate.checkpoint,['service_id','sequence','digest','boot_epoch']):null};
   });
  }
  return success({service_id:config.service_id,authority:config.authority,coordinator,service,
   heroku_gateway:component(status.heroku_gateway)});
 }catch(error){return failure(error)}
}

function addresses(config,controller){
 return controller===undefined||controller===config.authority||config.controller_aliases.includes(controller);
}
function asciiString(value){
 return JSON.stringify(value).replace(/[\u007f-\uffff]/g,c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0'));
}
function codepointOrder(a,b){
 const x=[...a],y=[...b];
 for(let i=0;i<Math.min(x.length,y.length);i++){
  const d=x[i].codePointAt(0)-y[i].codePointAt(0);if(d)return d;
 }
 return x.length-y.length;
}
// Canonicalize the JSON values that Python will parse from our wire body.
// Native provider envelopes never pass through this encoder.
export function pythonCanonical(value){
 if(value===null||typeof value==='boolean')return JSON.stringify(value);
 if(typeof value==='string')return asciiString(value);
 if(typeof value==='number'){
  if(!Number.isFinite(value))throw fault('Non-finite JSON number',400);
  const wire=JSON.stringify(value);
  if(!/[.eE]/.test(wire))return wire; // Python parses this as an integer.
  const n=Math.abs(value);
  if(n!==0&&(n<0.0001||n>=1e16)){
   const [mantissa,exponent]=value.toExponential().split('e'),e=Number(exponent);
   return mantissa+'e'+(e<0?'-':'+')+String(Math.abs(e)).padStart(2,'0');
  }
  return wire;
 }
 if(Array.isArray(value))return '['+value.map(pythonCanonical).join(',')+']';
 if(object(value))return '{'+Object.keys(value).sort(codepointOrder).map(k=>asciiString(k)+':'+pythonCanonical(value[k])).join(',')+'}';
 throw fault('Unsupported JSON value',400);
}
async function signEnvelope(env,config,envelope){
 const pem=env.CONTROLLER_RUNTIME_SIGNING_KEY;
 const match=typeof pem==='string'&&/^\s*-----BEGIN PRIVATE KEY-----([\s\S]+?)-----END PRIVATE KEY-----\s*$/.exec(pem);
 if(!match)throw fault('Controller runtime operator signer unavailable');
 let bytes;try{bytes=Uint8Array.from(atob(match[1].replace(/\s/g,'')),c=>c.charCodeAt(0))}
 catch{throw fault('Controller runtime operator signer unavailable')}
 const key=await crypto.subtle.importKey('pkcs8',bytes,{name:'RSASSA-PKCS1-v1_5',hash:'SHA-256'},false,['sign']);
 const signature=await crypto.subtle.sign('RSASSA-PKCS1-v1_5',key,new TextEncoder().encode(pythonCanonical(envelope)));
 return {...envelope,auth:{actor:config.operator_actor,signature:btoa(String.fromCharCode(...new Uint8Array(signature)))}};
}
function withFence(value,fence){
 if(!fence)return value;
 return {...value,_meta:{...value._meta,'biomerte/controller_fence':fence}};
}
function observeFence(observed,fence){
 if(!observed)return;
 if(!Object.hasOwn(observed,'fence'))observed.fence=fence;
 else if(!fence||!observed.fence||observed.fence.boot_epoch!==fence.boot_epoch||
         observed.fence.grant_generation!==fence.grant_generation)observed.fence=null;
}
async function forward(config,raw,path='call',timeoutMs=30000){
 let response,body;
 try{
  response=await fetch(config.origin+'/api/controller-runtimes/'+config.authority+'/'+path,{
   method:'POST',headers:{'Content-Type':'application/json'},body:raw,redirect:'manual',
   signal:AbortSignal.timeout(timeoutMs)
  });
  body=await response.text();
 }catch(error){
  const timeout=['TimeoutError','AbortError'].includes(error.name);
  throw Object.assign(fault('Controller runtime reply unavailable',503,'authority_gateway',timeout?'reply_timeout':'connection_failed'),{retrySameId:true});
 }
 if(![200,202,400,401,403,404,409,410,413,429,503].includes(response.status))
  throw fault('Controller runtime reply unavailable',503,'authority_gateway','http_'+response.status);
 const headers={'Content-Type':'application/json','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'};
 copyFenceHeaders(response.headers,headers,config.service_id);
 // Older transport releases report admission, disconnects and deadlines as plain text.
 // Expose only known messages from a non-JSON upstream.
 if(response.status===503||response.status===429){
  let detail;
  try{detail=JSON.parse(body)}catch{}
  const message=typeof detail?.error==='string'?detail.error:
   transportFaults.has(body.trim())?body.trim():undefined;
  const error=upstreamFault(response.status,message);
  admissionDetails(error,detail);
  if(typeof detail?.retry_same_id==='boolean')error.retrySameId=detail.retry_same_id;
  return Response.json({error:error.message,...failureDetails(error)},{status:response.status,headers});
 }
 return new Response(body,{status:response.status,headers});
}
async function placementDiagnosis(env,error){
 if(!env.maintenanceActor||error.status!==503||
    !['authority_rpc','authority_socket','checkpoint_transport','service_placement'].includes(error.dependency))return;
 const report=await controllerRuntimeStatus(env,{arguments:{}},2000);
 if(report.isError)return;
 const {service,heroku_gateway}=JSON.parse(report.content[0].text);
 const state=service?.state??'unconfigured',owner=service?.owner?.worker_id;
 if(typeof state!=='string'||!/^[a-z_]{1,64}$/.test(state))return;
 error.placement={state,...(typeof owner==='string'?{worker_id:owner}:{})};
 error.herokuGateway=heroku_gateway;
 if(error.dependency==='authority_rpc'&&error.reason==='unavailable'&&state!=='active'){
  error.dependency='service_placement';error.reason=state;error.message='Controller placement: '+state;
 }
}
async function operatorCall(env,config,operation,args,id,controller,timeoutMs=30000,observed){
 const envelope={site:config.site,realm:'site',operation,arguments:args,id,
                 controller:controller??config.authority};
 const raw=JSON.stringify(await signEnvelope(env,config,envelope));
 const replay=['cap.acquire','cap.release','cap.invoke','session.acquire','session.renew','session.release','session.invoke'].includes(operation)||operation.startsWith('stream.');
 let deadline;
 for(let attempt=1;;attempt++){
  let fence=null;
  try{
   const timeout=attempt===1?timeoutMs:Math.max(1,deadline-Date.now());
   const response=await forward(config,raw,'call',timeout);
   fence=controllerFence(response.headers,config.service_id);
   let body;
   try{body=await response.json()}catch{throw fault('Invalid controller runtime reply',503,'authority_gateway','invalid_reply')}
   if(response.status!==200&&response.status!==202){
    const error=upstreamFault(response.status,body?.error);
    admissionDetails(error,body);
    if(typeof body?.retry_same_id==='boolean')error.retrySameId=body.retry_same_id;
    throw error;
   }
   if(!object(body)||!Object.hasOwn(body,'result'))throw fault('Invalid controller runtime result');
   const result=body.result;
   if(object(result)&&result.next_call)result.next_call={...result.next_call,controller:envelope.controller};
   if(response.status===202){
    if(body.durability!=='durability_pending')throw fault('Invalid controller runtime result');
    observeFence(observed,fence);
    return {...(object(result)?result:{result}),status:202,durability:body.durability,request_id:id};
   }
   observeFence(observed,fence);
   return result;
  }catch(error){
   error.controllerFence=fence;
   error.requestId=id;
   deadline??=Date.now()+10000; // Preserve the original RPC budget, then bound recovery after a lost reply.
   const delay=100*attempt;
   if(replay&&attempt<3&&error.status===503&&error.retrySameId===true&&Date.now()+delay<deadline){
    await new Promise(resolve=>setTimeout(resolve,delay));
    continue;
   }
   await placementDiagnosis(env,error);
   throw error;
  }
 }
}
const healthSchemas=new WeakSet();
async function lastHealthy(db,site,observedAt){
 try{
  if(!healthSchemas.has(db)){
   await db.prepare('CREATE TABLE IF NOT EXISTS controller_runtime_health(site TEXT PRIMARY KEY,last_ok_at INTEGER NOT NULL)').run();
   healthSchemas.add(db);
  }
  if(observedAt){
   await db.prepare('INSERT INTO controller_runtime_health VALUES(?,?) ON CONFLICT(site) DO UPDATE SET last_ok_at=MAX(last_ok_at,excluded.last_ok_at)').bind(site,observedAt).run();
   return observedAt;
  }
  return (await db.prepare('SELECT last_ok_at FROM controller_runtime_health WHERE site=?').bind(site).first())?.last_ok_at??null;
 }catch{return observedAt??null}
}
function statusError(error){
 return {message:error.runtimePublic?error.message:'Controller runtime unavailable',
  dependency:error.dependency??'controller_runtime',reason:error.reason??'unavailable'};
}
async function statusSnapshot(env,config,controller,timeoutMs,observed){
 // The daemon collects its three parts in one read transaction and returns per-part errors.
 // A transport failure still leaves gateway observations and release metadata available.
 let value={},error;
 try{
  value=await operatorCall(env,config,'system.status',{},'runtime-status-'+crypto.randomUUID(),controller,timeoutMs,observed);
  if(!object(value)||!object(value.errors))throw fault('Invalid aggregate status response',503,'controller_runtime','invalid_reply');
 }catch(e){
  value={errors:{}};
  if(e.status===404&&['Unknown operation','Unknown operation: system.status'].includes(e.message)){
   // Rolling deployment: only an explicit unknown aggregate operation allows legacy reads.
   let legacy;
   try{
    legacy=await operatorCall(env,config,'system.health',{},'runtime-status-'+crypto.randomUUID(),controller,timeoutMs,observed);
    if(!object(legacy)||!object(legacy.health))throw fault('Invalid legacy health response',503,'controller_runtime','invalid_reply');
    value={controller:legacy.controller,progress:legacy.health.consumer_health,cluster:legacy.cluster,errors:{}};
   }catch(legacyError){
    if(legacyError.status!==404||!['Unknown operation','Unknown operation: system.health'].includes(legacyError.message)){
     error=legacyError;
    }else{
     // Old releases share a single admission slot. Keep the other answers when one read fails.
     const operations=['system.info','system.progress','cluster.status'],fields=['controller','progress','cluster'];
     let previous=Promise.resolve();
     const calls=operations.map(op=>{
      const call=previous.then(()=>operatorCall(env,config,op,{},'runtime-status-'+crypto.randomUUID(),controller,timeoutMs,observed));
      previous=call.catch(()=>{});
      return call;
     });
     const parts=await Promise.allSettled(calls);
     parts.forEach((part,i)=>{
      if(part.status==='fulfilled')value[fields[i]]=part.value;
      else value.errors[operations[i]]=statusError(part.reason);
     });
    }
   }
   value.components={controller_app:value.controller?.release};
  }else error=e;
 }
 if(error&&[401,403].includes(error.status))throw error;
 const errors=error?{'system.status':statusError(error)}:value.errors;
 const degraded=Object.keys(errors).length>0;
 const owner=value.cluster?.placement_binding?.worker_id??error?.placement?.worker_id??null;
 const placementState=error?.placement?.state;
 const state=placementState&&placementState!=='active'?placementState:degraded?'degraded':'active';
 const last_ok_at=await lastHealthy(env.DB,config.site,degraded?null:Date.now());
 const site_runtime={state,owner,last_error:degraded?errors:null,last_ok_at};
 return {node:config.authority,health:{realms:{site:degraded?'degraded':'ready'},consumer_health:value.progress??null},
  controller:value.controller??null,cluster:value.cluster??null,errors,site_runtime,
  components:componentReport(env,value.components,error?.herokuGateway)};
}
export async function catalogRuntimeHealth(env){
 try{
  const config=await controllerRuntimeConfig(env);
  if(!config)return {state:'unconfigured',owner:null,last_error:null,last_ok_at:null};
  return (await statusSnapshot(env,config,undefined,2000)).site_runtime;
 }catch(error){
  return {state:'unavailable',owner:null,last_error:error.runtimePublic?error.message:'Controller runtime unavailable',last_ok_at:null};
 }
}
export async function controllerRuntimeTool(env,name,args){
 if((args.realm??'site')!=='site'||name==='biome_invoke'&&/^(maintenance\.|controller\.)/.test(args.operation))return null;
 if(name==='biome_invoke'&&/^gateway\.events\./.test(args.operation))return failure(fault('Use the authenticated event subscription methods',403));
 try{
  const config=await controllerRuntimeConfig(env);
  if(!config)return null;
  async function scopedCall(authority,operation,arguments_,id) {
   const envelope={site:config.site,realm:'site',operation,arguments:arguments_,id,controller:authority};
   const raw=JSON.stringify(await signEnvelope(env,config,envelope));
   const response=await logicalServiceCall(env,{authority},raw);
   if(!response)throw fault('Logical authority route unavailable');
   const body=await response.json();
   if(!response.ok||!Object.hasOwn(body,'result'))throw upstreamFault(response.status,body.error);
   const result=body.result;
   if(!object(result))return result;
   const routed={...result,controller:authority};
   for(const field of ['next_call','status_query'])
    if(result[field])routed[field]={...result[field],controller:authority};
   if(response.status===202)Object.assign(routed,{status:202,durability:body.durability,request_id:id});
   return routed;
  }
  const resourceSelector = name === 'biome_invoke' && args.operation === 'cap.resource.status'
   ? args.arguments.resource : name === 'biome_invoke' && ['cap.acquire','cap.submit'].includes(args.operation)
   ? args.arguments.resource ?? args.arguments.placement?.resource : undefined;
  const selected=args.controller!==undefined?declaredServiceScope(env,'authority',args.controller):
   resourceSelector ? declaredServiceScope(env,'resource',resourceSelector) : null;
  if(selected&&name==='biome_invoke'){
   try{return success(await scopedCall(selected.authority,args.operation,args.arguments,args.request_id))}
   catch(error){
    // Older physical authorities accept catalog reads but lack a resource-status endpoint.
    // Preserve explicit read denial and require a separate signed catalog authorization.
    if(args.operation!=='cap.resource.status'||error.status!==403||error.message!=='Operation is outside logical service scope'||
       Object.keys(args.arguments).length!==1||declaredServiceScope(env,'resource',args.arguments.resource)?.authority!==selected.authority)throw error;
    const catalog=await scopedCall(selected.authority,'cap.discover',{},'catalog-'+crypto.randomUUID());
    const providers=catalog.offers.filter(o=>o.resource===args.arguments.resource).map(o=>({
     provider:o.provider,state:o.state,execution_custody:o.configuration?.execution_custody===true}));
    return success({controller:selected.authority,resource:args.arguments.resource,state:'unknown',providers,
     observation:'offers_only',owners_visible:false,observed_at:Date.now()/1000});
   }
  }
  if(!addresses(config,args.controller))return null;
  const observed={};
  if(name==='biome_invoke'){
   let value=await operatorCall(env,config,args.operation,args.arguments,args.request_id,args.controller,30000,observed);
   if(env.SERVICE_AUTHORITY_DECLARATIONS && (args.operation==='cap.discover' ||
      ['system.discovery','discovery.page'].includes(args.operation)&&['offers','contracts'].includes(value.section)))
    value=await projectLogicalOffers(value, provider=>declaredServiceScope(env,'provider',provider),
      authority=>scopedCall(authority,'cap.discover',{},'catalog-'+crypto.randomUUID()));
   const delegation=['delegation.get','delegation.claim','delegation.complete'].includes(args.operation)
    &&object(value)&&value.id===args.arguments?.id&&value.kind==='delegate';
   if(delegation&&args.operation==='delegation.complete')
    value={...value,next_call:{operation:'delegation.get',arguments:{id:value.id},controller:args.controller??config.authority}};
   const reply=success(value);
   if(delegation||value?.status===202&&value.durability==='durability_pending')reply.structuredContent=value;
   return withFence(reply,observed.fence);
  }
  if(name==='biome_work_list')return withFence(success(await operatorCall(env,config,'work.list',{},
    'runtime-work-'+crypto.randomUUID(),args.controller,30000,observed)),observed.fence);
  if(name==='biome_status')return withFence(success(await statusSnapshot(env,config,args.controller,30000,observed)),observed.fence);
  return null;
 }catch(error){
  if(name==='biome_invoke'){
   error.requestId=args.request_id;
   // This MCP path signs as the operator. Native target-scoped workers keep
   // their own signer and actor checks; never resubmit a rejected mutation.
   if(error.status===403&&error.message==='One enrolled delegation target required'){
    const route=args.controller?{controller:args.controller}:{};
    if(args.operation==='delegation.worker.feed')
     error.nextCall={operation:'delegation.feed',arguments:args.arguments,...route};
    else if(['delegation.worker.claim','delegation.worker.complete','delegation.worker.get'].includes(args.operation)&&
            typeof args.arguments?.id==='string')
     error.nextCall={operation:'delegation.get',arguments:{id:args.arguments.id},...route};
   }
  }
  return withFence(failure(error),error.controllerFence);
 }
}
// selected is a previously recorded dispatch origin, never a rewritten signature.
export async function controllerRuntimeNative(env,raw,selected,req){
 try{
  const config=await controllerRuntimeConfig(env);if(!config)return null;
  const envelope=JSON.parse(raw);
  if(!object(envelope)||envelope.realm!=='site')throw fault('Exact site envelope required',400);
  if(envelope.site!==config.site)throw fault('Wrong controller site',403);
  if(!addresses(config,envelope.controller)||!addresses(config,selected))return null;
  return await forward(config,raw);
 }catch(error){return runtimeFailure(error,req,raw)}
}
export async function controllerRuntimePair(env,phase,raw,selected,req){
 try{
  const config=await controllerRuntimeConfig(env);if(!config||!addresses(config,selected))return null;
  if(!['begin','finish'].includes(phase))throw fault('Unsupported pairing phase',400);
  let body=raw;
  if(phase==='finish'){
   const proof=JSON.parse(raw);
   if(proof.site!==config.site)throw fault('Wrong controller site',403);
   body=JSON.stringify({proof:{key:proof.key,signature:proof.signature}});
  }
  return await forward(config,body,'pair/'+phase);
 }catch(error){return runtimeFailure(error,req,raw)}
}

export async function controllerRuntimeEvent(env,kind,payload){
 const realm=kind==='change'?payload.params?.arguments?.realm:payload.args?.realm;
 if((realm??'site')!=='site')return null;
 try{
  const config=await controllerRuntimeConfig(env);if(!config)return null;
  if(!['change','grok'].includes(kind))throw fault('Unsupported event method',400);
  const controller=payload.controller??config.event_default_controller;
  if(!config.controller_aliases.includes(controller))throw fault('An exact event producer alias is required',400);
  const id=kind==='grok'&&payload.args?.request_id?payload.args.request_id:'runtime-event-'+crypto.randomUUID();
  const observed={};
  const value=await operatorCall(env,config,'gateway.events.'+kind,{...payload,controller},id,controller,30000,observed);
  return kind==='change'?{result:object(value)?withFence(value,observed.fence):value}:
   withFence(success(value),observed.fence);
 }catch(error){
  return kind==='change'?{error:{code:-32015,message:'Controller could not verify the subscription',data:withFence({reason:'controller_unavailable'},error.controllerFence)}}:
   withFence(failure(error),error.controllerFence);
 }
}

function runtimeFailure(error,req,raw){
 if(error.runtimePublic)return Response.json({error:error.message,...failureDetails(error)},{status:error.status});
 if(req){
  let operation='unknown';try{operation=JSON.parse(raw).operation??'unknown'}catch{}
  logProviderFailure(req,{started:performance.now(),stage:'controller_runtime',
    reason:'runtime_configuration_failed',operation,bridge_job:'provider-runtime-'+crypto.randomUUID()},503,error);
 }
 return Response.json({error:'Controller gateway unavailable'},{status:503});
}
