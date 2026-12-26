// Isolated fixed-step benchmark. Neither the live resident nor any remote
// inference provider is started. Raw node timings exclude draw and transport.
import {performance} from 'node:perf_hooks';
import {spawnSync} from 'node:child_process';
import {Workshop} from '../web/textile_shop.js';
import {V} from '../web/textile_mesh.js';
import {collisionShapes} from '../web/room_fabric.js';
import objects from '../web/objects.json' with {type:'json'};
const rows=spawnSync(process.env.PYTHON||'python3',['-c',"import textiles,json;s={};textiles.supply(s,{});print(json.dumps(s['textiles']))"],{encoding:'utf8'});
if(rows.status)throw Error(rows.stderr);
const shop=new Workshop(JSON.parse(rows.stdout)),env=collisionShapes(objects,{});
function bench(label,n=220){
 const times=[];
 for(let i=0;i<n+30;i++){
   const at=performance.now();shop.step({},env,null,0,'');
   if(i>=30)times.push(performance.now()-at);
 }
 times.sort((a,b)=>a-b);
 const bytes=JSON.stringify(shop.snapshot()).length;
 console.log(JSON.stringify({label,n,particles:shop.meshes.reduce((n,m)=>n+m.p.length,0),pieces:shop.meshes.length,bytes,
   p50_ms:times[Math.floor(n*.5)],p95_ms:times[Math.floor(n*.95)],mean_ms:times.reduce((a,b)=>a+b)/times.length}));
}
bench('one panel and worktable');
const p=shop.meshes[0].p[0],at=performance.now();
shop.slice(V(p.x-.05,p.y,p.z+.101),V(p.x+.51,p.y,p.z+.101),.01);
console.log('cut_ms',performance.now()-at);
if(shop.meshes.length!==2)throw Error('Cut missed');
bench('two free pieces');
