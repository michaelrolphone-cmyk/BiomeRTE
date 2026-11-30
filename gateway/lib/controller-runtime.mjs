import {logProviderFailure} from './diagnostics.mjs';
// One durable site runtime, independent of the two physical gateway links.
// Only owner-authenticated runTool calls may use the dedicated operator signer.
const hash=v=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const object=v=>v!==null&&typeof v==='object'&&!Array.isArray(v);
const fault=(message,status=503,dependency='controller_configuration',reason='unavailable')=>
 Object.assign(Error(message),{status,runtimePublic:true,dependency,reason});
const transportFaults=new Map([
 ['Authority RPC deadline exceeded',['authority_rpc','reply_timeout']],
 ['Authority socket disconnected',['authority_socket','disconnected']],
 ['Authority placement is not admitted',['service_placement','not_admitted']],
 ['Service placement changed during request',['service_placement','changed']],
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
const failureDetails=error=>({error_code:'CONTROLLER_RUNTIME_UNAVAILABLE',status:error.status??503,
 dependency:error.dependency??'controller_configuration',reason:error.reason??'unavailable',...(error.placement?{placement:error.placement}:{}),retry_same_id:true});
const configured=new WeakMap();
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
 const config=await env.DB.prepare('SELECT site FROM controller_config WHERE id=1').first();
 if(!config?.site)throw fault('Controller site is unavailable');
 await env.DB.prepare('CREATE TABLE IF NOT EXISTS controller_runtime_scopes(site TEXT PRIMARY KEY,declaration TEXT NOT NULL)').run();
 let retained=await env.DB.prepare('SELECT declaration FROM controller_runtime_scopes WHERE site=?').bind(config.site).first();
 let declared;
 try{declared=raw?validDeclaration(JSON.parse(raw)):retained?validDeclaration(JSON.parse(retained.declaration)):null}
 catch{throw fault('Invalid controller runtime declaration')}
 if(!declared){if(!raw&&!env.CONTROLLER_RUNTIME_REQUIRED)return null;throw fault('Required controller runtime has no retained declaration');}
 const encoded=JSON.stringify(declared);
 if(retained&&JSON.stringify(validDeclaration(JSON.parse(retained.declaration)))!==encoded)
  throw fault('Controller runtime custody changed; explicit migration is required',409);
 await env.DB.prepare('INSERT INTO controller_runtime_scopes(site,declaration) VALUES(?,?) ON CONFLICT(site) DO NOTHING').bind(config.site,encoded).run();
 retained=await env.DB.prepare('SELECT declaration FROM controller_runtime_scopes WHERE site=?').bind(config.site).first();
 if(!retained||retained.declaration!==encoded)throw fault('Controller runtime declaration changed concurrently',409);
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
  return success({service_id:config.service_id,authority:config.authority,coordinator,service});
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
async function forward(config,raw,path='call'){
 let response,body;
 try{
  response=await fetch(config.origin+'/api/controller-runtimes/'+config.authority+'/'+path,{
   method:'POST',headers:{'Content-Type':'application/json'},body:raw,redirect:'manual',
   signal:AbortSignal.timeout(30000)
  });
  body=await response.text();
 }catch(error){
  const timeout=['TimeoutError','AbortError'].includes(error.name);
  throw fault('Controller runtime reply unavailable',503,'authority_gateway',timeout?'reply_timeout':'connection_failed');
 }
 if(![200,400,401,403,404,409,410,413,429,503].includes(response.status))
  throw fault('Controller runtime reply unavailable',503,'authority_gateway','http_'+response.status);
 // Older transport releases report admission, disconnects and deadlines as plain text.
 // Expose only known messages from a non-JSON upstream.
 if(response.status===503||response.status===429){
  let detail;
  try{detail=JSON.parse(body)}catch{}
  const message=typeof detail?.error==='string'?detail.error:
   transportFaults.has(body.trim())?body.trim():undefined;
  const error=upstreamFault(response.status,message);
  return Response.json({error:error.message,...failureDetails(error)},{status:response.status,
   headers:{'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}});
 }
 return new Response(body,{status:response.status,headers:{
  'Content-Type':'application/json','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}});
}
async function operatorCall(env,config,operation,args,id,controller){
 const envelope={site:config.site,realm:'site',operation,arguments:args,id,
                 controller:controller??config.authority};
 const signed=await signEnvelope(env,config,envelope);
 const response=await forward(config,JSON.stringify(signed));
 let body;
 try{body=await response.json()}catch{
  if(response.status===503)throw fault('The shared controller runtime is temporarily unavailable');
  if(response.status===429)throw fault('The shared controller runtime is busy',429);
  throw fault('Controller runtime reply unavailable');
 }
 if(response.status!==200){
  const error=upstreamFault(response.status,body?.error);
  // The original v1 forwarder collapses a missing link, an expired grant and
  // a reply timeout into the same error. Ask the independent placement service
  // only on that ambiguous failure. Never dispatch the operation a second time.
  if(error.status===503&&error.dependency==='authority_rpc'&&error.reason==='unavailable'&&env.maintenanceActor){
   const report=await controllerRuntimeStatus(env,{arguments:{}},2000);
   if(!report.isError){
    const {service}=JSON.parse(report.content[0].text);
    const state=service?.state??'unconfigured';
    if(typeof state==='string'&&/^[a-z_]{1,64}$/.test(state)){
     error.placement={state,...(hash(service?.owner?.worker_id)?{worker_id:service.owner.worker_id}:{})};
     if(state!=='active'){
      error.dependency='service_placement';error.reason=state;
      error.message='Controller placement: '+state;
     }
    }
   }
  }
  throw error;
 }
 if(!object(body)||!Object.hasOwn(body,'result'))throw fault('Invalid controller runtime result');
 const result=body.result;
 if(object(result)&&result.next_call)result.next_call={...result.next_call,controller:envelope.controller};
 return result;
}
export async function controllerRuntimeTool(env,name,args){
 if((args.realm??'site')!=='site'||name==='biome_invoke'&&/^(maintenance\.|controller\.)/.test(args.operation))return null;
 if(name==='biome_invoke'&&/^gateway\.events\./.test(args.operation))return failure(fault('Use the authenticated event subscription methods',403));
 try{
  const config=await controllerRuntimeConfig(env);
  if(!config||!addresses(config,args.controller))return null;
  if(name==='biome_invoke')return success(await operatorCall(env,config,args.operation,args.arguments,args.request_id,args.controller));
  if(name==='biome_work_list')return success(await operatorCall(env,config,'work.list',{},'runtime-work-'+crypto.randomUUID(),args.controller));
  if(name==='biome_status'){
   const [info,progress,cluster]=await Promise.all(['system.info','system.progress','cluster.status'].map(operation=>
    operatorCall(env,config,operation,{},'runtime-status-'+crypto.randomUUID(),args.controller)));
   return success({node:config.authority,health:{realms:{site:'ready'},consumer_health:progress},
                   controller:info,cluster});
  }
  return null;
 }catch(error){return failure(error)}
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
  const value=await operatorCall(env,config,'gateway.events.'+kind,{...payload,controller},id,controller);
  return kind==='change'?{result:value}:success(value);
 }catch(error){
  return kind==='change'?{error:{code:-32015,message:'Controller could not verify the subscription',data:{reason:'controller_unavailable'}}}:failure(error);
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
