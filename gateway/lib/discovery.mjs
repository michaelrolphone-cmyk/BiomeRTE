import {controllerRuntimeConfig,catalogRuntimeHealth} from './controller-runtime.mjs';
import {runTool,toolError,routedControllerCall,DEFAULT_DISCOVERY_LIMIT} from './bridge.mjs';
import {masterDiscovery} from './capability-map.mjs';
import {controllerNetworkSchema,controllerNetworkRegistration} from './controller-network.mjs';
import {declaredServiceScope} from './service-authorities.mjs';
import {logicalCatalogPage} from './logical-catalog.mjs';

import {defaultController} from './ha.mjs';

const sections=['operations','contracts','offers','guide','controllers','robots'];

export async function controllerCatalog(env){
 if(env.CONTROLLER_COORDINATION_MODE!=='local')throw Error('Controller catalog requires local coordination mode');
 let mapping;try{mapping=JSON.parse(env.CONTROLLER_NODE_MAP??'{}')}catch{throw Error('Invalid controller routing configuration')}
 if(!mapping||typeof mapping!=='object'||Array.isArray(mapping)||Object.keys(mapping).length>256)throw Error('Invalid controller routing configuration');
 const entries=Object.entries(mapping),owners=new Set();
 for(const [id,owner] of entries){
  if(!/^[a-f0-9]{64}$/.test(id)||typeof owner!=='string'||! /^[a-zA-Z0-9_.-]{1,128}$/.test(owner)||owners.has(owner))throw Error('Ambiguous or invalid controller routing configuration');
  owners.add(owner);
 }
 await controllerNetworkSchema(env.DB);
 const config=await env.DB.prepare('SELECT enabled,heartbeat_seconds FROM controller_config WHERE id=1').first();
 const nodes=(await env.DB.prepare('SELECT id,enabled,seen,ready,network FROM controller_nodes WHERE enabled=1').all()).results;
 const now=Date.now()/1000;
 const {primary,default_reason}=defaultController(config,nodes,env.LOCAL_CONTROLLER_ID??'mac',now);
 return entries.sort(([a],[b])=>a.localeCompare(b)).flatMap(([controller,label])=>{
  const node=nodes.find(n=>n.id===label);if(!node)return [];
  return [{controller,label,default:label===primary,default_reason,ready:!!(config?.enabled&&node.ready&&Number.isFinite(config.heartbeat_seconds)&&node.seen>now-config.heartbeat_seconds),
   last_seen:node.seen,network:controllerNetworkRegistration(env,node,config?.heartbeat_seconds,now,!!config?.enabled),
   next_call:routedControllerCall(controller,{operation:'system.discovery',arguments:{section:'offers'},request_id:'discovery-'+crypto.randomUUID()})}];
 });
}

// The controller owns discovery pagination. Its default response is already a
// page, not the former full snapshot; never decode it as snapshot.capabilities.
export async function discoverPage(env,args={},realm='site'){
 if(!args || typeof args!=='object' || Array.isArray(args) ||
    Object.keys(args).some(k=>!['cursor','section','controller','limit','requirements','goal'].includes(k)) ||
    (args.section!==undefined && !sections.includes(args.section)) ||
    (args.cursor!==undefined && typeof args.cursor!=='string') ||
    !['site','local'].includes(realm))return toolError('Invalid discovery arguments.');
 if((args.requirements!==undefined||args.goal!==undefined)&&args.section!=='robots'&&!(args.cursor&&!args.section))return toolError('Robot filters require section robots.');
 if(args.limit!==undefined&&(!Number.isSafeInteger(args.limit)||args.limit<1))return toolError('Discovery limit must be a positive integer.');
 if(args.cursor?.startsWith('discovery-'))return toolError('Legacy discovery snapshot expired. Start again without cursor.');
 if(args.section==='controllers'||args.cursor?.startsWith('controllers1.')){
  try{
   if(args.controller!==undefined||args.section&&args.section!=='controllers')throw Error('Invalid controller catalog selection.');
   let after='',limit=DEFAULT_DISCOVERY_LIMIT;
   if(args.cursor!==undefined){
    if(!args.cursor.startsWith('controllers1.'))throw Error('Invalid controller catalog cursor.');
    const saved=JSON.parse(atob(args.cursor.slice('controllers1.'.length)));
    if(!/^[a-f0-9]{64}$/.test(saved.after)||!Number.isSafeInteger(saved.limit)||saved.limit<1)throw Error('Invalid controller catalog cursor.');
    after=saved.after;limit=saved.limit;
   }
   limit=args.limit??limit;
   const [catalog,site_runtime]=await Promise.all([controllerCatalog(env),catalogRuntimeHealth(env)]);
   const remaining=catalog.filter(row=>row.controller>after);
   const controllers=remaining.slice(0,limit),complete=controllers.length===remaining.length;
   const page={section:'controllers',controllers,site_runtime,complete};
   if(!complete){
    page.next_cursor='controllers1.'+btoa(JSON.stringify({after:controllers[controllers.length-1].controller,limit}));
    page.next_call={operation:'discovery.page',arguments:{cursor:page.next_cursor},realm,request_id:'discovery-'+crypto.randomUUID()};
   }
   return {content:[{type:'text',text:JSON.stringify(page)}]};
  }
  catch(error){return toolError(error.message)}
 }
 let managed;try{managed=realm==='site'?await controllerRuntimeConfig(env):null}catch(error){return toolError(error.message)}
 if(!managed&&args.controller===undefined&&env.CONTROLLER_COORDINATION_MODE==='local'&&(['contracts','offers'].includes(args.section)||args.cursor?.startsWith('master1.')))return masterDiscovery(env,args,realm);
 const {controller,...inputs}=args;
 if (managed && controller !== undefined) {
  try {
   if (declaredServiceScope(env,'authority',controller)) {
    if (inputs.requirements !== undefined || inputs.goal !== undefined)
     throw Error('Logical authority discovery accepts capability sections only.');
    const response = await runTool(env,'biome_invoke',{operation:'cap.discover',
     arguments:{},realm,controller,request_id:'discovery-'+crypto.randomUUID()});
    if (response.isError) return response;
    const catalog = JSON.parse(response.content[0].text);
    const page = logicalCatalogPage(catalog,controller,inputs,DEFAULT_DISCOVERY_LIMIT);
    return {...response,content:[{type:'text',text:JSON.stringify(page)}]};
   }
  } catch (error) { return toolError(error.message); }
 }
 let identity=controller;
 if(!identity&&env.CONTROLLER_COORDINATION_MODE==='local'){
  if(managed)identity=managed.authority;
  else{
   try{identity=(await controllerCatalog(env)).find(row=>row.default)?.controller}
   catch(error){return toolError(error.message)}
  }
 }
 const result=await runTool(env,'biome_invoke',{
  operation:'system.discovery',arguments:inputs,realm,...(identity===undefined?{}:{controller:identity}),
  request_id:'discovery-'+crypto.randomUUID()
 });
 if(identity&&!result.isError&&result.content?.[0]?.type==='text'){
  try{const page=JSON.parse(result.content[0].text);page.controller=identity;if(env.CONTROLLER_COORDINATION_MODE==='local')page.controller_catalog={tool:'biome_discover',arguments:{section:'controllers'}};if(page.next_call)page.next_call.controller=identity;result.content[0]={...result.content[0],text:JSON.stringify(page)};}catch{}
 }
 return result;
}
