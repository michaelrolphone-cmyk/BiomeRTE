// Compare identical serialized Workshop states. Copy this harness to the
// reference worktree for an A/B. No model, timer or resident dependencies.
import {readFileSync} from 'node:fs';
import {Workshop} from '../web/textile_shop.js';
import {V,panel,pack,mass} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {box,H} from '../web/room_fabric.js';
import {stepCloth} from '../web/textile_physics.js';
import {createHash} from 'node:crypto';

const repeats=Number(process.argv[2]||24),input=process.argv[3];
if(!Number.isSafeInteger(repeats)||repeats<1)throw Error('Expected positive repeat count');
const load=file=>JSON.parse(readFileSync(file,'utf8'));
const material=PRESETS.cotton;
const sheet=(id,x,y,z)=>panel({id,width:.075,length:.145,center:[x,y,z],material});
const bench=box('table',[0,-.01,0],[20,.02,1]);
const summaries=rows=>{
 const a=rows.slice().sort((a,b)=>a-b);
 return [.5,.95,.99,1].map(q=>a[Math.ceil(q*a.length)-1]);
};
const hash=x=>createHash('sha256').update(JSON.stringify(x)).digest('hex');
function setup(){
 const s=new Workshop({pieces:[0,1].map(i=>pack(sheet('cloth-'+(i+1),0,.009+i*material.thickness,0))),
   tools:[],holds:{},events:[],seams:[],epoch:'control',seq:0,serial:6});
 if(!s.stitch({id:'needle-3',thread:1},V(0,.009,.015)))throw Error('missed stitch');
 for(let j=0;j<4;j++){
   s.slice(V(-.040+j*.011,.010,-.009),V(-.029+j*.011,.010,-.009),.007);
   s.step({},[bench],null,0,'');
 }
 return {state:s.snapshot(),start:[.004,.010,-.009],end:[.035,.010,-.009],depth:.007};
}
const fixture=input?load(input):setup();
if(process.env.PRINT_FIXTURE){console.log(JSON.stringify(fixture));process.exit(0);}
for(const scenario of ['alone','distant','interacting','many','gripped']){
 const stats={},rows=[];
 const add=(name,value)=>(stats[name]??=[]).push(value);
 for(let k=0;k<repeats+2;k++){
   const s=new Workshop(structuredClone(fixture.state)),active=s.meshes.map(m=>m.id);
   const count=scenario==='alone'?0:scenario==='many'?32:2;
   for(let i=0;i<count;i++)s.meshes.push(sheet('scrap-'+i,.3+.2*i,.009,0));
   if(scenario==='interacting'){
     const first=s.meshes.at(-1);
     for(const v of [...first.p,...first.prev])v.set(v.x-.5,v.y+2*material.thickness,v.z);
   }
   const startMass=s.meshes.reduce((n,m)=>n+mass(m),0);
   const before=performance.now();
   if(!s.slice(V(...fixture.start),V(...fixture.end),fixture.depth))throw Error('missed blade');
   const after=performance.now(),profile={};
   const handles=scenario==='gripped'?[{id:'scrap-0',side:'right',uv:[.0375,.0725],capacityN:1,goal:V(.3,.011,0)}]:[];
   const shapes=fixture.state.tools.length?[]:[bench];
   if(fixture.state.tools.length){
     const {toolShapes}=await import('../web/textile_shop.js');
     for(const t of s.tools)shapes.push(...toolShapes(t));
   }
   const t=performance.now();
   const r=stepCloth(s.meshes,shapes,s.seams,handles,{profile});
   const elapsed=performance.now()-t;
   const endMass=s.meshes.reduce((n,m)=>n+mass(m),0);
   if(Math.abs(endMass-startMass)>1e-12)throw Error('lost mass');
   if(k<2)continue;
   add('stepMs',elapsed);add('topologyMs',after-before);
   for(const [key,value] of Object.entries(profile))add(key,value);
   rows.push({substeps:r.substeps,retries:r.retries,iterationRetries:r.iterationRetries,residualJ:r.unresolvedJ,
     checked:r.checked,components:r.components,activeHash:hash(s.meshes.filter(m=>active.includes(m.root)).map(m=>[m.p,m.prev,m.relaxedStrain]))});
 }
 if(new Set(rows.map(hash)).size!==1)throw Error('physical outputs are not deterministic');
 console.log(JSON.stringify({scenario,fixture:hash(fixture),repeats,secondsPerTrial:H,order:'median p95 p99 max',
   stats:Object.fromEntries(Object.entries(stats).map(([k,v])=>[k,summaries(v)])),receipt:rows[0]}));
}
