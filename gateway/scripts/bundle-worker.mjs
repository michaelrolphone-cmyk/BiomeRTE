import {readFile,writeFile} from 'node:fs/promises';
import {execFileSync} from 'node:child_process';
let sourceCommit=null;
try{
 const clean=execFileSync('git',['status','--porcelain','--','.'],{encoding:'utf8',stdio:['ignore','pipe','ignore']}).trim()==='';
 if(clean)sourceCommit=execFileSync('git',['rev-parse','HEAD'],{encoding:'utf8'}).trim();
}catch{} // Source exports can supply CF_GATEWAY_COMMIT in their release environment.
const modules=["lib/checkpoint-archive.mjs","lib/durable-witness.mjs", "lib/controller-event-auth.mjs", "lib/controller-runtime.mjs", "lib/controller-network.mjs", "lib/capability-map.mjs", "lib/leased-stream.mjs", "lib/provider-topology.mjs", "lib/diagnostics.mjs", "lib/journal-retirement.mjs", "lib/coordination-session.mjs", "lib/journal-checkpoint.mjs", "lib/journal-upload.mjs", "lib/journal-storage.mjs", "lib/maintenance.mjs", "lib/access.mjs", "lib/oauth.mjs", "lib/bridge.mjs", "lib/ownership-transfer.mjs", "lib/ha.mjs", "lib/recovery.mjs", "lib/discovery.mjs", "lib/events.mjs", "lib/grok.mjs", "lib/agent-inbox.mjs", "lib/transport.mjs", "lib/decisions.mjs", "lib/service-authorities.mjs", "lib/native-call.mjs", "lib/dashboard-assets.mjs", "lib/dashboard-defaults.mjs", "lib/dashboard-data.mjs", "lib/dashboard.mjs", "lib/provider.mjs", "lib/console-metrics.mjs", "lib/console-read.mjs", "worker/index.js"];
const isolated=new Set(['lib/checkpoint-archive.mjs','lib/durable-witness.mjs','lib/controller-event-auth.mjs','lib/controller-runtime.mjs','lib/controller-network.mjs','lib/service-authorities.mjs','lib/capability-map.mjs','lib/ownership-transfer.mjs','lib/provider-topology.mjs','lib/console-read.mjs','lib/console-metrics.mjs']);
modules.unshift('lib/authority-fence.mjs', 'lib/checkpoint-membership.mjs');
modules.unshift('lib/logical-catalog.mjs');
isolated.add('lib/checkpoint-membership.mjs');
const chunks=[];
for(const file of modules){
 let source=await readFile(file,'utf8');
 if(file==='lib/controller-runtime.mjs')source=source.replace('const bundledCommit=null;', 'const bundledCommit='+JSON.stringify(sourceCommit)+';');
 source=source.replace(/^import .* from .*$/gm,'');
 if(isolated.has(file)){
  const internalMembership=file==='lib/checkpoint-membership.mjs';
  const exportsPattern=internalMembership
   ? /^export (?:const|(?:async )?function) ([A-Za-z_$][\w$]*)/gm
   : /^export (?:async )?function ([A-Za-z_$][\w$]*)/gm;
  const names=[...source.matchAll(exportsPattern)].map(match=>match[1]);
  const expected=internalMembership?7:['lib/durable-witness.mjs','lib/checkpoint-archive.mjs'].includes(file)?1:file==='lib/controller-runtime.mjs'?8:file==='lib/controller-event-auth.mjs'?1:file==='lib/controller-network.mjs'?3:file==='lib/service-authorities.mjs'?2:['lib/console-read.mjs','lib/console-metrics.mjs'].includes(file)?1:file==='lib/capability-map.mjs'?4:file==='lib/provider-topology.mjs'?6:5;
  if(names.length!==expected||new Set(names).size!==names.length)throw new Error('Review ownership exports before bundling');
  source=source.replace(/^export /gm,'');
  if(/^export /m.test(source))throw new Error('Unsupported ownership export');
  source=(internalMembership?'const {':'export const {')+names.join(',')+'}=(()=>{\n'+source+'\nreturn {'+names.join(',')+'};\n})();';
 }
 chunks.push(source);
}
await writeFile('dist/server/index.js',chunks.join('\n'));
