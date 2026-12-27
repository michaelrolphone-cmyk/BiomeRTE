// The same fixtures run on a deployed checkout and on the migration candidate.
// Import the caller's working tree for a matched source comparison.
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
import {readFileSync} from 'node:fs';
const moduleAt=name=>import(pathToFileURL(resolve('web',name+'.js')).href);
const {Sheet,initialSheet,collisionShapes,H,capsule}=await moduleAt('room_fabric');
const {stepCloth,constraints}=await moduleAt('textile_physics');
const {shellEnergy}=await moduleAt('textile_shell');
const {softContacts}=await moduleAt('textile_contact');
const {V}=await moduleAt('textile_mesh');
const catalog=JSON.parse(readFileSync('web/objects.json'));
const bed=collisionShapes(catalog,{});
function sample(){
 const s=new Sheet();
 return {id:'cloth-1',root:'cloth-1',material:s.material,uv:s.uv,faces:s.faces,
   p:s.p,prev:s.prev,referenceP:initialSheet(),stepSeconds:H,revision:0};
}
const emit=row=>console.log(JSON.stringify(row));
const s=new Sheet(),check=s.workshopCandidate?.('cloth-1',bed);
if(check)emit({case:'bed preflight',...check});
{
 const m=sample(),c=constraints(m),initial=shellEnergy(c,H);
 const minAltitudeM=Math.min(...c.tris.map(t=>2*t.A/Math.max(...t.face.map((v,i,f)=>
   m.p[v].distanceTo(m.p[f[(i+1)%3]])))));
 const report=softContacts([m],constraints,H);
 emit({case:'self',initial,minAltitudeM,report,after:shellEnergy(c,H)});
}
function run(name,steps,environment){
 const m=sample(),c=constraints(m),initial=shellEnergy(c,H),start=performance.now();
 let retries=0,substeps=0,unresolvedJ=0,peakJ=initial.totalJ,contactSteps=0,workBoundJ=0,peakSubsteps=0;
 for(let i=0;i<steps;i++){
   const shapes=environment(m,i);
   const result=stepCloth([m],shapes,[],[]);
   retries+=result.retries;
   substeps+=result.substeps;
   peakSubsteps=Math.max(peakSubsteps,result.substeps);
   workBoundJ+=result.workBoundJ;
   unresolvedJ+=result.unresolvedJ;
   peakJ=Math.max(peakJ,shellEnergy(c,m.stepSeconds).totalJ);
   if(Object.keys(m.contacts).length)contactSteps++;
 }
 emit({case:name,steps,simulatedS:H*steps,wallMs:performance.now()-start,contactSteps,
   substeps,peakSubsteps,retries,initialJ:initial.totalJ,peakJ,unresolvedJ,workBoundJ,final:shellEnergy(c,m.stepSeconds)});
}
run('bed overlap diagnostic',1,()=>bed);
run('free fall',7,()=>[]);
const steps=Number(process.argv[2]??0);
if(steps){
 run('floor',steps,()=>[]);
 const a=V(-2.2,.5,-.8),b=V(-1.55,.5,-.8);
 run('rounded rail and release',steps,(_,i)=>i<steps/2?[capsule('rail',a,b,.04)]:[]);
}
