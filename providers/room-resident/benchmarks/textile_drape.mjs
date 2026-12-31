// Dynamic swatches, analytical support clearances and a hanging control.
// No target silhouettes. Output is evidence for comparison with bench scans.
import {V,area,panel,locate} from '../web/textile_mesh.js';
import {box,capsule} from '../web/room_fabric.js';
import {constraints,stepCloth} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';
import {shellEnergy} from '../web/textile_shell.js';

const [key='jersey',spacing='0.04',rate='45',duration='1',only='']=process.argv.slice(2);
const pitch=Number(spacing),hz=Number(rate),dt=1/hz,steps=Math.round(hz*Number(duration));
if(!Object.hasOwn(PRESETS,key)||!(pitch>0&&dt>0&&Number.isSafeInteger(steps)&&steps>0))
 throw Error('Expected material, pitch in metres, Hz, seconds, optional scene');
const xz=(x,z)=>V(x,.04,z);
function experiment(scene){
 const material=PRESETS[key],m=panel({material,width:.24,length:.16,pitch,id:'swatch',center:[0,.095,0]});
 const handles=[],shapes=[],r=material.thickness/2;
 function rail(x){
   const s=capsule('rail'+x,xz(x,-.12),xz(x,.12),.03);
   s.distance=p=>Math.hypot(p.x-x,p.y-.04,Math.max(0,Math.abs(p.z)-.12))-.03-r;
   shapes.push(s);
 }
 if(scene==='hanging'){
   for(let i=0;i<m.p.length;i++){
     const [u,v]=m.uv[i];
     m.p[i].set(u-.12,.27-v,0);m.prev[i].copy(m.p[i]);
     if(v===0)handles.push({id:m.id,uv:m.uv[i],goal:m.p[i].clone(),stiffnessNPerM:10000});
   }
 }else if(scene==='edge'){
   // Box.distance includes the legacy 9 mm room collision skin.
   shapes.push(box('table',[-.155,.025,0],[.36,.05,.40]));
 }else if(scene==='cylinder')rail(0);
 else if(scene==='recess'){rail(-.055);rail(.055);}
 else if(scene==='slide'){
   for(let i=0;i<m.p.length;i++){
     m.p[i].y=r;m.prev[i].copy(m.p[i]);m.prev[i].x-=.35*dt;
   }
 }
 const s=constraints(m);
 const energy=()=>shellEnergy(s,m.stepSeconds??dt);
 const start=energy(),before=performance.now();
 let errorJ=0,peakJ=start.totalJ,peakStrain=0,substeps=0,peakDepth=0;
 const middle=()=>locate(m,[.12,.08]).p;
 const separation=p=>shapes.reduce((d,shape)=>Math.min(d,shape.distance(p)),p.y-r);
 for(let step=0;step<steps;step++){
   const report=stepCloth([m],shapes,[],handles,{dt});
   substeps+=report.substeps;errorJ+=report.unresolvedJ;
   peakJ=Math.max(peakJ,energy().totalJ);peakStrain=Math.max(peakStrain,m.tension);
   for(const p of m.p)peakDepth=Math.max(peakDepth,-separation(p));
 }
 const elapsedMs=performance.now()-before;
 // Three-point triangle quadrature of supported reference area. This is
 // a 1 mm proximity proxy. No pressure or load inferred from proximity.
 let proximityAreaM2=0;
 const probe=V();
 for(const f of m.faces)for(let j=0;j<3;j++){
   probe.set(0,0,0);
   for(let i=0;i<3;i++)probe.addScaledVector(m.p[f[i]],i===j?2/3:1/6);
   if(separation(probe)<=.001)proximityAreaM2+=area(m,f)/3;
 }
 const bounds=axis=>Math.max(...m.p.map(p=>p[axis]))-Math.min(...m.p.map(p=>p[axis]));
 const rms=Math.sqrt(m.p.reduce((a,p,i)=>a+p.distanceToSquared(m.prev[i]),0)/m.p.length)/m.stepSeconds;
 const middleP=middle();
 console.log(JSON.stringify({scene,key,pitch,hz,steps,vertices:m.p.length,substeps,elapsedMs,
   peakStrain,peakVertexDepthM:peakDepth,initialJ:start.totalJ,peakJ,finalJ:energy().totalJ,
   positiveSubstepDriftJ:errorJ,rmsSpeedMPerS:rms,proximityAreaM2,
   centerGapM:separation(middleP),center:middleP.toArray(),heightM:bounds('y'),widthM:bounds('x'),
   clampReactionN:handles.length?handles.reduce((a,h)=>a+h.forceEstimateN,0):null}));
}
for(const name of ['hanging','slide','recess','cylinder','edge'])if(!only||only===name)experiment(name);
