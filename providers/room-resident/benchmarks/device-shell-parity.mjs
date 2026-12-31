import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints} from '../web/textile_physics.js';
import {beginShell,solveShell,endShell,shellEnergy} from '../web/textile_shell.js';
import {devicePacket,encodeVariationalShell,stepCommand,command,readDeviceReply} from '../web/textile_device_solver.js';
const n=Number(process.argv[3]??20),dt=1/240,gravity=9.81,passes=6;
const panel=(id,offset)=>{
 const p=[],uv=[],faces=[];
 for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){
   const u=x*.005,v=y*.005,z=.002*Math.sin(50*(offset+u))*Math.cos(40*v);
   p.push([offset+u+.0005*Math.sin(4*y/n),.5+v*1.03,z]);uv.push([u,v]);
 }
 for(let y=0;y<n;y++)for(let x=0;x<n;x++){const a=y*(n+1)+x,b=a+1,c=a+n+1,d=c+1;faces.push([a,b,d],[a,d,c]);}
 return {id,p,uv,faces,material:id==='a'?'cotton':'wardrobe'};
};
const a=panel('a',0),b=panel('b',n*.005);
for(let i=0;i<=n;i++)b.p[(n+1)*i]=a.p[(n+1)*i+n].slice();
const draft={panels:[a,b],seams:[{name:'join',a:['a',Array.from({length:n+1},(_,i)=>i*(n+1)+n)],b:['b',Array.from({length:n+1},(_,i)=>i*(n+1))]}]};
const m=assemblePattern(draft,'neutral',PRESETS.cotton),s=constraints(m);
for(let i=0;i<m.p.length;i++)m.prev[i].copy(m.p[i]).add(new Vector3(1e-5,0,-2e-5));
m.stepSeconds=dt;
const request=devicePacket([encodeVariationalShell(m,dt),stepCommand(m,dt,passes,gravity),command(4),stepCommand(m,dt,passes,gravity),command(3),stepCommand(m,dt,passes,gravity),command(3),command(5)]);
const child=spawnSync(process.argv[2]??'/tmp/room-variational-device-portable',[],{input:request,maxBuffer:64<<20});
if(child.status!==0)throw Error(child.stderr.toString());
let {end}=readDeviceReply(child.stdout,0,{state:false});
const snapshots=[];
for(let i=0;i<3;i++){const r=readDeviceReply(child.stdout,end);snapshots.push(r.result);end=r.end;}
assert.equal(end,child.stdout.length);
for(const key of ['p','prev','history'])assert.deepEqual(snapshots[0][key],snapshots[1][key],'Rejected candidate must be bitwise replayable');
const difference=(a,b)=>Math.max(...a.map((v,i)=>Math.abs(v-b[i])));
function reference(){
 const drag=Math.exp(-s.r.drag*dt);
 for(let i=0;i<m.p.length;i++){
   const p=m.p[i],old=m.prev[i],delta=p.clone().sub(old).multiplyScalar(drag*dt/m.stepSeconds);old.copy(p);p.add(delta);p.y-=gravity*dt*dt;
 }
 m.stepSeconds=dt;beginShell(s,dt);for(let i=0;i<passes;i++)solveShell(s,dt);endShell(s,dt);
}
const records=[];
for(const [i,r] of snapshots.slice(1).entries()){
 const start=performance.now();reference();const cpuMs=performance.now()-start,e=shellEnergy(s,dt);
 const p=m.p.flatMap(v=>v.toArray()),prev=m.prev.flatMap(v=>v.toArray()),history=m.relaxedStrain;
 const error={positionM:difference(p,r.p),previousM:difference(prev,r.prev),history:difference(history,r.history),energyJ:Math.abs(e.totalJ-r.energy),tension:Math.abs(m.tension-r.tension)};
 assert.ok(error.positionM<1e-12,JSON.stringify(error));assert.ok(error.previousM<1e-12);assert.ok(error.history<1e-12);assert.ok(error.energyJ<1e-10);
 records.push({interval:i,device:r.device,nodes:r.n,faces:r.f,lineAccepted:r.accepted,lineEvaluations:r.tries,cpuMs,deviceMs:r.deviceMs,wallMs:r.wallMs,error});
}
console.log(JSON.stringify({scope:'Variational shell only, no contact or complete interval qualification',records}));
