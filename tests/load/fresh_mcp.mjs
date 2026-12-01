// Run the supported Worker MCP tool against the real loopback authority fixture.
import {readFileSync} from 'node:fs';
import {DatabaseSync} from 'node:sqlite';
import {createHash,createPrivateKey,randomBytes} from 'node:crypto';
import gateway from '../../gateway/worker/index.js';
import {sqliteD1} from '../../gateway/tests/sqlite-d1.mjs';

const config=JSON.parse(readFileSync(0,'utf8'));
const sql=new DatabaseSync(':memory:');
for(const migration of ['0000_biome_gateway.sql','0001_controller_ha.sql']){
 sql.exec(readFileSync(new URL('../../gateway/drizzle/'+migration,import.meta.url),'utf8'));
}
const origin='https://fixture.test', token=randomBytes(32).toString('base64url');
sql.prepare('INSERT INTO controller_config(id,site) VALUES(1,?)').run(config.site);
sql.prepare("INSERT INTO biome_owner VALUES(1,'owner')").run();
sql.prepare("INSERT INTO biome_oauth_tokens VALUES(?,'access','grant','client','owner',?,?)")
 .run(createHash('sha256').update(token).digest('base64url'),origin+'/api/mcp',Date.now()/1000+60);
const env={DB:sqliteD1(sql), BIOME_OAUTH_ORIGIN:origin,
 CONTROLLER_RUNTIME_AUTHORITY:JSON.stringify(config.declaration),SERVICE_AUTHORITY_ORIGIN:config.origin,
 CONTROLLER_RUNTIME_SIGNING_KEY:createPrivateKey(readFileSync(config.ephemeralKey)).export({type:'pkcs8',format:'pem'})};
async function rpc(method,params){
 const request=new Request(origin+'/api/mcp',{method:'POST',headers:{authorization:'Bearer '+token,
  'content-type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:crypto.randomUUID(),method,params})});
 const response=await gateway.fetch(request,env);
 if(!response.ok)throw Error('MCP '+response.status+': '+await response.text());
 return (await response.json()).result;
}
const discovery=await rpc('tools/list',{});
if(!discovery.tools.find(t=>t.name==='biome_sensor_read'))throw Error('MCP tool undiscoverable');
function sample(args){return rpc('tools/call',{name:'biome_sensor_read',arguments:args})}
async function wave(count){
 const time=Date.now(),start=performance.now();
 const answers=await Promise.all(Array.from({length:count},(_,i)=>{
  const lease=config.leases[i%config.leases.length];
  return sample({controller:config.declaration.authority,lease:lease.id,
   generation:lease.generation,not_before_ms:time});
 }));
 for(const [i,answer] of answers.entries()){
  if(answer.isError)throw Error(JSON.stringify(answer));
  const sample=JSON.parse(answer.content[0].text).sample,lease=config.leases[i%config.leases.length];
  if(!sample?.auth?.signature||sample.auth.actor!==config.machineActors[lease.provider]||sample.arguments.lease!==lease.id||
   sample.arguments.generation!==lease.generation||sample.arguments.observed_at_ms<time)
   throw Error('MCP delivered an unbound or stale observation');
 }
 return Math.round((performance.now()-start)*1000)/1000;
}
const runs=[];
for(let i=0;i<3;i++){
 const solo=await wave(1),fleet=await wave(20);
 runs.push({solo_ms:solo,fleet_ms:fleet,ratio:Math.round(fleet/solo*1000)/1000});
}
const legacy={controller:config.declaration.authority,lease:config.legacy.id,
 generation:config.legacy.generation,not_before_ms:Date.now()};
const absent=await sample(legacy);
if(!absent.isError)throw Error('Incompatible offer unexpectedly returned a fresh sample');
const audited=await sample({...legacy,fallback_operation:'fixture-audited-sample'});
if(audited.isError)throw Error(JSON.stringify(audited));
const action=JSON.parse(audited.content[0].text);
if(action.id!=='fixture-audited-sample'||action.state!=='queued'||action.require_read_only!==true)
 throw Error('Fallback did not return the normal scoped queued action');
process.stdout.write(JSON.stringify(runs));
