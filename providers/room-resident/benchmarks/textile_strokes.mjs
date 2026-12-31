// Temporary World, installed solver, seq 517 immediately before slice.
// Contains only the physical panels, seams, tools and blade path. No
// portrait, rig, personal data, hand control, or live Room state. The
// unsupported-arm control deliberately cannot certify the native task.
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {Workshop,toolShapes} from '../web/textile_shop.js';
import {V,mass,area,panel} from '../web/textile_mesh.js';
import {stepCloth,constraints} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';
import {PRESETS} from '../web/textile_presets.js';
const {state,poses,strokes,last}=JSON.parse(readFileSync(new URL('./fixtures/stitched-cut.json',import.meta.url)));
if(process.argv.includes('--single')){state.pieces.length=1;state.seams=[];}
for(const m of state.pieces)m.material={name:m.material.name,...PRESETS[m.material.name]};
const shop=new Workshop(state),blade=shop.tool('scissors-2');
const scraps=Number(process.env.SCRAPS||0),touching=process.argv.includes('--interact');
if(!Number.isSafeInteger(scraps)||scraps<0||touching&&!scraps)throw Error('Set SCRAPS to the number of added panels');
const roots=new Set(shop.meshes.map(m=>m.root));
const highest=Math.max(...shop.meshes.flatMap(m=>m.p.map(v=>v.y)));
for(let i=0;i<scraps;i++){
 const center=i===0&&touching?[1.62,highest+PRESETS.cotton.thickness,1.52]:[3+i*.16,.009,1.5];
 shop.meshes.push(panel({id:'scrap-'+i,width:.075,length:.145,material:PRESETS.cotton,center}));
}
function totals(){
 const values={areaM2:0,massKg:0,membraneJ:0,bendingJ:0,kineticJ:0,gravityJ:0};
 for(const m of shop.meshes){
   values.areaM2+=m.faces.reduce((a,f)=>a+area(m,f),0);
   values.massKg+=mass(m);
   const energy=shellEnergy(constraints(m),m.stepSeconds);
   for(const k of ['membraneJ','bendingJ','kineticJ','gravityJ'])values[k]+=energy[k];
 }
 return values;
}
const initial=totals(),latencies=[];
let peak=0,substeps=0,retries=0,positive=0;
const until=Number(process.env.LAST||last);
for(let seq=state.seq;seq<=until;seq++){
 shop.seq=seq;
 const prior={p:blade.p,yaw:blade.yaw};
 if(poses[seq])[blade.p,blade.yaw,blade.press]=poses[seq];
 const stroke=strokes.find(s=>s.seq===seq),before=performance.now();
 if(stroke)shop.slice(V(...stroke.start),V(...stroke.end),stroke.depth);
 const topoMs=performance.now()-before,profile={};
 const shapes=shop.tools.flatMap(t=>toolShapes(t,t===blade?prior:t));
 const start=performance.now();
 const report=stepCloth(shop.meshes,shapes,shop.seams,[],{profile});
 latencies.push(performance.now()-start);
 for(const m of shop.meshes)peak=Math.max(peak,m.tension);
 substeps+=report.substeps;retries+=report.retries;positive+=report.unresolvedJ;
 shop.seams=shop.seams.filter(s=>!(s.forceEstimateN>s.strengthN));
 const sample=totals();
 if(Math.abs(sample.massKg-initial.massKg)>1e-12||Math.abs(sample.areaM2-initial.areaM2)>1e-12)
   throw Error('material loss');
 if(process.env.DETAIL)console.log(JSON.stringify({seq,topoMs,profile,report,sample,joinN:shop.seams[0]?.forceEstimateN,
   pieces:shop.meshes.map(m=>[m.id,m.faces.length,m.tension])}));
}
const elapsedMs=latencies.reduce((a,x)=>a+x,0);
const coldMs=latencies[0],warm=latencies.slice(1).sort((a,b)=>a-b);
latencies.sort((a,b)=>a-b);
const digest=createHash('sha256').update(JSON.stringify(shop.meshes.filter(m=>roots.has(m.root)).map(m=>[m.p,m.prev,m.relaxedStrain]))).digest('hex');
console.log(JSON.stringify({coldMs,warmMs:[.5,.95,.99,1].map(q=>warm[Math.ceil(q*warm.length)-1]),layers:state.pieces.length,scraps,touching,frames:latencies.length,simulatedS:latencies.length/45,
 initial,final:totals(),elapsedMs,stepMs:[.5,.95,.99,1].map(q=>latencies[Math.ceil(q*latencies.length)-1]),
 pieces:shop.meshes.map(m=>[m.id,m.faces.length]),joins:shop.seams.length,substeps,retries,positive,peak,digest}));
