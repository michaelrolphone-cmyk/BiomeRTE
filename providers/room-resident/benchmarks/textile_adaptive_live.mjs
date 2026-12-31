// Physical, neutral, same caller/worker as Room without any resident action.
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {panel,V,pack,unpack} from '../web/textile_mesh.js';
import {exportContactOrder,importContactOrder} from '../web/textile_contact.js';
import {PRESETS} from '../web/textile_presets.js';
import {H} from '../web/room_fabric.js';
import {stepCloth,constraints} from '../web/textile_physics.js';
import {sceneSolver} from '../web/textile_view.js';
import {runScene} from '../web/textile_async.js';
import {RemoteTextileDriver} from '../web/textile_remote_client.js';
const child=spawn('/usr/local/bin/python3',['-B',new URL('./textile_adaptive_bridge.py',import.meta.url).pathname,...process.argv.slice(2)],{env:{...process.env,PYTHONPATH:new URL('..',import.meta.url).pathname},stdio:['pipe','pipe','inherit']});
const pending=new Map();let id=0;
createInterface({input:child.stdout}).on('line',line=>{const r=JSON.parse(line),p=pending.get(r.id);if(p){pending.delete(r.id);r.error?p.reject(Error(r.error)):p.resolve(r.result);}});
child.on('exit',()=>{for(const p of pending.values())p.reject(Error('Fixture bridge exited'));pending.clear();});
let coldAsset,prep=[],receipts=[];
const request=q=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve:r=>{if(q.kind==='prepare')prep.push(r);resolve(r);},reject});if(q.kind==='step'&&q.asset)coldAsset=q.asset;child.stdin.write(JSON.stringify({id:n,q})+'\n');});
const driver=new RemoteTextileDriver(request,r=>receipts.push(r),{adaptive:true});
const material=PRESETS.kes_twill,pitch=1/64;
function idle(){const m=panel({id:'idle',material,width:.15,length:.15,pitch:.05,center:[0,material.thickness/2,0]});m.contactNodes={};return m;}
function folded(){const m=panel({id:'fold',material,width:33*pitch,length:16*pitch,pitch,center:[0,0,0]});for(const [i,[u,v]] of m.uv.entries()){const top=u>=17*pitch;m.p[i].set((top?33*pitch-u:u)-8*pitch,material.thickness/2+(top?pitch:0),v-8*pitch);m.prev[i].copy(m.p[i]);}m.contactNodes={};return m;}
const owner={roomRevision:'fixture',physicalEpoch:'fixture',actionId:'neutral',physicalElapsed:0};
const a=idle(),b=idle(),c=folded(),d=folded();const results=[];
function exactClone(m){
 const raw=pack(m);delete raw.worldStart;delete raw.contactNodes;
 const n=unpack(JSON.parse(JSON.stringify(raw)));
 n.p=m.p.map(v=>v.clone());n.prev=m.prev.map(v=>v.clone());n.uv=m.uv.map(v=>v.slice());
 if(m.referenceP)n.referenceP=m.referenceP.map(v=>v.clone());
 if(m.relaxedStrain)n.relaxedStrain=Array.from(m.relaxedStrain);
 if(m.contactNodes)n.contactNodes=Object.fromEntries(Object.entries(m.contactNodes).map(([k,v])=>[k,new Set(v)]));
 importContactOrder(n,constraints,exportContactOrder(m));return n;
}
async function frame(m,ref,phase,i,held){
 const grips=held?[{id:m.id,uv:[33*pitch,8*pitch],capacityN:1,goal:V(-8*pitch,material.thickness/2+pitch+.003*Math.min(i+1,4),0)}]:[];
 const copy=grips.map(x=>({...x,goal:x.goal.clone()}));
 const exact=exactClone(m),rs=receipts.length,begin=performance.now(),cpu=process.cpuUsage();
 owner.physicalElapsed+=H;
 const report=await runScene(due=>sceneSolver({},due,{driver,owner})([m],[],[],grips,{dt:H}),()=>{});
 const elapsed=performance.now()-begin,used=process.cpuUsage(cpu),refStart=performance.now();
 const expected=stepCloth([ref],[],[],copy,{dt:H}),directMs=performance.now()-refStart;
 const exactReport=stepCloth([exact],[],[],copy.map(g=>({...g,goal:g.goal.clone()})),{dt:H});
 const error=Math.max(...m.p.map((v,i)=>v.distanceTo(ref.p[i]))),boundaryError=Math.max(...m.p.map((v,i)=>v.distanceTo(exact.p[i])));
 const receipt=receipts.slice(rs).at(-1);
 results.push({phase,i,wallMs:elapsed,cpuMs:(used.user+used.system)/1000,directMs,coordinateErrorM:error,boundaryErrorM:boundaryError,acceptedSeconds:H,receipt,events:receipts.slice(rs)});
 if(!report.checked||report.rejected||!expected.checked||expected.rejected||!exactReport.checked||exactReport.rejected||boundaryError>1e-6||receipt?.mode==='local'&&boundaryError!==0)throw Error('Physical acceptance/handover failed '+phase+' '+i+' '+boundaryError);

}
try{
 for(let i=0;i<3;i++)await frame(a,b,'idle-before',i,false);
 let remote=0;
 const heavyStart=performance.now();
 for(let i=0;performance.now()-heavyStart<90000;i++){
   await frame(c,d,'heavy',i,true);
   if(results.at(-1).receipt?.mode==='remote')remote++;
   if(remote>=2||remote&&driver.policy.mode!=='remote')break;
 }
 if(!remote)throw Error('No actual adaptive remote acceptance; '+JSON.stringify({prep,results}));
 const dropped=await request({kind:'bench-drop'});
 await frame(c,d,'evicted-fallback',14,true);
 for(let i=0;i<3;i++)await frame(a,b,'idle-after',i,false);
 const cold=await request({kind:'bench-cold',asset:coldAsset});
 console.log(JSON.stringify({results,prep,cold,dropped}));
}catch(error){console.log(JSON.stringify({results,prep,error:String(error)}));throw error;}finally{driver.invalidate();child.stdin.end();}
