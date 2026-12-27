// Event-loop service only. No enrolled model, WebGL, network or FPS claim.
// Drive the same joined scene in either Room tree. Independent timer, no
// callback after an update counts as service during that update.
import {Scene} from 'three';
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
import assert from 'node:assert/strict';
const root=resolve(process.argv[2]??'.'),n=Number(process.argv[3]??16);
assert(Number.isSafeInteger(n)&&n>1);
const web=file=>import(pathToFileURL(resolve(root,'web',file+'.js')));
const {Sheet,saveDynamics,H}=await web('room_fabric');
const {buildBedroom}=await web('bedroom');
const ctx=new Proxy({},{get:()=>()=>({addColorStop(){}})});
globalThis.document={createElement:()=>({getContext:()=>ctx})};
const room=buildBedroom(new Scene(),{domElement:{dataset:{}},shadowMap:{}});
const sheet=new Sheet(),xyz=sheet.p.flatMap(v=>v.toArray().map(n=>Math.round(n*1000)));
sheet.mesh.refinement=2;sheet.mesh.refinementPhase=1;
const state={quiltSurface:{seq:22,positions:xyz,previous:xyz,dynamics:saveDynamics(sheet.mesh)},
 textiles:{epoch:1,seq:2,serial:1,tools:[],pieces:[],holds:{},seams:[],events:[]},
 silk:true,roomRevision:10,objects:{},outfit:'Pink',clock:40};
const drawing=createHash('sha256');
const trajectory=createHash('sha256'),times=[],gaps=[],cold=[];
let ticks=0,coldTicks=0,reports=0;
const finish=Sheet.prototype.finish;
let accepted=0,rejected=0;
Sheet.prototype.finish=function(r){
 finish.call(this,r);
 if(this.integration.accepted===false)rejected++;
 else{assert(this.integration.checked);accepted++;}
 trajectory.update(JSON.stringify([saveDynamics(this.mesh),this.integration,this.mesh.contactEstimate]));
};
for(let i=0;i<n;i++){
 await new Promise(done=>setImmediate(done));
 const wall=i*(H+1e-10),s={...state,clock:state.clock+wall};
 const samples=i?gaps:cold;
 const start=performance.now();
 let last=start;
 const service=()=>{const now=performance.now();samples.push(now-last);last=now};
 const pulse=setInterval(()=>{if(i)ticks++;else coldTicks++;service()},8);
 try{
   if(room.updateAsync)await room.updateAsync(s,{wall},()=>({}),true);
   else room.update(s,{wall},()=>({}),true);
 }finally{clearInterval(pulse);service()}
 times.push(last-start);
 room.object('quilt').traverse(m=>{
   if(!m.isMesh)return;
   const g=m.geometry;
   for(const a of [g.userData.roomMaterialUV,g.attributes.position.array,g.attributes.normal.array]){
     drawing.update(new Uint8Array(a.buffer,a.byteOffset,a.byteLength));
   }
 });
 const packet=room.quiltPhysics.pending();
 if(packet){reports++;room.quiltPhysics.acknowledge(packet.seq)}
}
const wallMs=times.reduce((a,b)=>a+b);
function ranks(values){
 const sorted=[...values].sort((a,b)=>a-b);
 return [.5,.95,.99,1].map(q=>sorted[Math.ceil(q*sorted.length)-1]);
}
console.log(JSON.stringify({test:'joined-scene timer, authored fixture only',n,async:!!room.updateAsync,
 accepted,rejected,reports,wallMs,simulatedS:accepted*H,rate:accepted*H*1000/wallMs,
 coldTicks,coldUpdateMs:times[0],coldMaxGapMs:Math.max(...cold),warmTicks:ticks,
 warmUpdateMs:ranks(times.slice(1)),warmServiceGapMs:ranks(gaps),drawing:drawing.digest('hex'),trajectory:trajectory.digest('hex')}));
room.dispose();
