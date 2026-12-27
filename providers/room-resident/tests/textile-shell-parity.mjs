// node tests/textile-shell-parity.mjs /path/to/reference/providers/room-resident
// Isolate material arithmetic in one runtime with identical inputs. These are
// kernel checks. Full persisted-state and collision replays are separate.
import assert from 'node:assert/strict';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {H,Sheet} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {panel} from '../web/textile_mesh.js';
import * as candidate from '../web/textile_shell.js';

if(!process.argv[2])throw Error('Supply a separate reference Room directory');
const reference=await import(pathToFileURL(resolve(process.argv[2],'web/textile_shell.js')));
assert.notEqual(reference.makeShell,candidate.makeShell);

function specimen(lib,material,mode){
 const m=mode==='bedding'?new Sheet().mesh:panel({id:'cloth',material,
   width:mode==='timing'?.9:.15,length:mode==='timing'?.8:.1,pitch:.05,center:[0,.05,0]});
 if(mode==='coupled-implicit'||mode==='projected-native')m.integration={shell:mode};
 const s=lib.makeShell(m);
 for(const [i,p] of m.p.entries()){
   p.y+=.01*Math.sin(i*.7);p.x+=.006*Math.cos(i*.3);
 }
 if(s.projected){
   s.receipts=[];
   s.beginTrial=()=>s.receipts.push('begin');
   s.projectTrial=(p,from,i)=>{
     p.y=Math.max(.043,p.y);
     s.receipts.push([i,...from.toArray(),...p.toArray()]);
   };
   s.acceptTrial=()=>s.receipts.push('accepted');
 }
 return s;
}

const dense=structuredClone(PRESETS.quilt);
dense.response.membrane=[[3800,300,-7],[300,3300,19],[-7,19,90]];
let comparisons=0;
for(const material of [...Object.values(PRESETS),dense]){
 for(const mode of ['sequential','projected-native','coupled-implicit']){
   const pair=[reference,candidate].map(lib=>[lib,specimen(lib,material,mode)]);
   for(const dt of [H,H/128,H/2]){
     for(const [lib,s] of pair){
       s.m.p[4].y+=.001;
       lib.beginShell(s,dt);
     }
     for(let pass=0;pass<2;pass++){
       const outcomes=pair.map(([lib,s])=>{
         lib.solveShell(s,dt);
         const energy=lib.shellEnergy(s,dt);
         assert.ok(Number.isFinite(energy.totalJ));
         return {p:s.m.p,energy,receipts:s.receipts,
           multipliers:s.tris.map(t=>t.lambda),hinges:s.bends.map(h=>h.lambda),
           metric:lib.implicitContactMetric(s,dt,{gradient:s.coupled}),
           objective:s.coupled?lib.implicitMaterialObjective(s,dt):null};
       });
       assert.deepEqual(...outcomes);
       comparisons++;
     }
     for(const [lib,s] of pair){
       lib.endShell(s,dt);
       s.m.prev.forEach((p,i)=>p.copy(s.m.p[i]));
       if(s.receipts)s.receipts.length=0;
     }
     assert.deepEqual(pair[0][1].m,pair[1][1].m);
   }
 }
}

// Measure only material update and energy. Compare the terminal state and
// every interval's energies outside the clock. Alternate execution order.
function run(lib,material,mode){
 const s=specimen(lib,material,mode),{m}=s;
 return intervals=>{
   const energies=[],profile={membraneMs:0,bendingMs:0};
   const start=performance.now();
   for(let i=0;i<intervals;i++){
     const dt=H/2**(i%8);
     m.p[i%m.p.length].y+=.005;
     lib.beginShell(s,dt);
     for(let pass=0;pass<6;pass++)lib.solveShell(s,dt,profile);
     lib.endShell(s,dt);energies.push(lib.shellEnergy(s,dt));
     for(let j=0;j<m.p.length;j++)m.prev[j].copy(m.p[j]);
   }
   const elapsedMs=performance.now()-start;
   assert.ok(energies.every(e=>Number.isFinite(e.totalJ)));
   return {times:{elapsedMs,...profile},state:{m,energies,
     multipliers:s.tris.map(t=>t.lambda),hinges:s.bends.map(h=>h.lambda)}};
 };
}
const median=a=>a.sort((x,y)=>x-y)[a.length>>1];
for(const [name,mode] of [['quilt','bedding'],['kes_twill','timing']]){
 const [a,b]=[reference,candidate].map(lib=>run(lib,PRESETS[name],mode));
 const rows=[];
 for(let i=0;i<=7;i++){
   const results=(i%2?[a,b]:[b,a]).map(fn=>fn(i?60:48));
   if(!(i%2))results.reverse();
   assert.deepEqual(results[0].state,results[1].state);
   if(i)rows.push(results.map(r=>r.times));
 }
 const medians={};
 for(const key of Object.keys(rows[0][0])){
   medians[key]={reference:median(rows.map(r=>r[0][key])),candidate:median(rows.map(r=>r[1][key])),
     pairedRatio:median(rows.map(r=>r[1][key]/r[0][key]))};
 }
 console.log(JSON.stringify({node:process.version,name,comparisons,intervalsPerRound:60,medians,rows}));
}

// Isolate construction of the current finite-strain tangent for the
// coupled path. The returned matrix rows must outlive the next assembly.
function assemble(lib){
 const m=panel({id:'metric',material:PRESETS.jersey,width:.75,length:.6,
   pitch:.05,center:[0,.05,0]});
 m.integration={shell:'coupled-implicit'};
 for(const [i,p] of m.p.entries()){
   p.y+=.01*Math.sin(i*.7);p.x+=.006*Math.cos(i*.3);
 }
 const s=lib.makeShell(m);
 lib.beginShell(s,H);
 return ()=>{
   const start=performance.now();
   let first,last;
   for(let i=0;i<60;i++){
     last=lib.implicitContactMetric(s,H/2**(i%8),{gradient:true});
     first??=last;
   }
   return {ms:performance.now()-start,first,last};
 };
}
const [a,b]=[reference,candidate].map(assemble),rows=[];
for(let i=0;i<=9;i++){
 const results=(i%2?[a,b]:[b,a]).map(fn=>fn());
 if(!(i%2))results.reverse();
 for(const k of ['first','last'])assert.deepEqual(results[0][k],results[1][k]);
 if(i)rows.push(results.map(r=>r.ms));
}
console.log(JSON.stringify({node:process.version,name:'coupled metric',assembliesPerRound:60,
 reference:median(rows.map(r=>r[0])),candidate:median(rows.map(r=>r[1])),
 pairedRatio:median(rows.map(([x,y])=>y/x)),rows}));
