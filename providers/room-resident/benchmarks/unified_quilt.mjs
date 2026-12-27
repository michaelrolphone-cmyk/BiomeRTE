// Run from the candidate Room checkout. Supply another provider directory as
// the second argument to drive its Sheet through the same measurement harness.
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
import {Vector3 as Vector} from 'three';
import {collisionShapes,initialSheet} from '../web/room_fabric.js';
import {makeShell,shellEnergy} from '../web/textile_shell.js';
import {mass} from '../web/textile_mesh.js';
const frames=Number(process.argv[2]??45);
const root=resolve(process.argv[3]??'.'),pull=process.argv[4]==='pull';
if(!Number.isSafeInteger(frames)||frames<=0)throw RangeError('Supply a positive frame count');
const {Sheet,collisionShapes:environment,H}=await import(pathToFileURL(resolve(root,'web/room_fabric.js')));
const catalog=JSON.parse(readFileSync(resolve(root,'web/objects.json')));
const scene=environment(catalog,{}),reference=collisionShapes(catalog,{});
const sheet=new Sheet(),m=sheet.mesh||{id:'reference',p:sheet.p,prev:sheet.prev,
   material:sheet.material,uv:sheet.uv,faces:sheet.faces,referenceP:initialSheet()};
const c=sheet.shell||makeShell(m);
const energy=()=>shellEnergy(c,m.stepSeconds??H);
const initial=energy();
const uv=[.49,.43],start=sheet.at(uv),target=start.clone();
if(pull&&!sheet.grab(uv,start))throw Error('Initial grip failed');
const times=[],seen=new Set();
let positiveJ=0,peakAxialExtension=0,peakBendingJ=0,peakVertexOverlapM=0;
let prior=initial.totalJ,settledAtS=null,origin=initialSheet(),quiet=0,substeps=0,retries=0,unresolvedJ=0;
let maximumPullM=0,maximumGripErrorM=0;
const d=new Vector(),e=new Vector();
function penetration(o,p){
 if(o.distance)return Math.max(0,-o.distance(p));
 const {a,b,r}=o.segment;
 const delta=e.subVectors(b,a),t=Math.max(0,Math.min(1,d.subVectors(p,a).dot(delta)/(delta.lengthSq()||1)));
 return Math.max(0,r+m.material.thickness/2-d.addScaledVector(delta,-t).length());
}
for(let i=0;i<frames;i++){
 if(!quiet)for(let j=0;j<m.p.length;j++)origin[j].copy(m.p[j]);
 const lifting=pull&&i<15;
 if(!lifting)sheet.grip=null;
 target.y=start.y+.012*(i+1);
 const at=performance.now();
 const result=sheet.step(scene,lifting?target:null);
 times.push(performance.now()-at);
 if(result){
   substeps+=result.substeps;retries+=result.retries;
   unresolvedJ+=result.unresolvedJ;
   if(!result.checked)throw Error('Missing adaptive work check');
 }
 const E=energy();
 if(!Number.isFinite(E.totalJ))throw Error('Nonfinite measured state');
 if(!lifting)positiveJ+=Math.max(0,E.totalJ-prior);
 prior=E.totalJ;
 peakBendingJ=Math.max(peakBendingJ,E.bendingJ);
 for(const t of c.tris)peakAxialExtension=Math.max(peakAxialExtension,...t.e.slice(0,2));
 for(const p of m.p)for(const o of reference)if(o.bounds.containsPoint(p))
   peakVertexOverlapM=Math.max(peakVertexOverlapM,penetration(o,p));
 for(const id of Object.keys(sheet.contacts))seen.add(id);
 maximumPullM=Math.max(maximumPullM,sheet.at(uv).distanceTo(start));
 if(lifting)maximumGripErrorM=Math.max(maximumGripErrorM,sheet.at(uv).distanceTo(target));
 quiet=sheet.quiet(origin)?quiet+1:0;
 if(quiet===12)settledAtS??=(i+1)*H;
}
const coldMs=times[0],warm=times.slice(1).sort((a,b)=>a-b);
times.sort((a,b)=>a-b);
console.log(JSON.stringify({coldMs,warmMs:[.5,.95,.99,1].map(q=>warm[Math.ceil(q*warm.length)-1]),p99Ms:times[Math.ceil(.99*frames)-1],model:sheet.mesh?'shared':'legacy',pull,frames,simulatedS:frames*H,
 vertices:m.p.length,triangles:m.faces.length,kg:mass(m),contacts:[...seen],
 placement:sheet.placement??null,initial,final:energy(),peakAxialExtension,peakBendingJ,
 peakVertexOverlapM,positiveJ,unresolvedJ:sheet.mesh?unresolvedJ:null,settledAtS,substeps,retries,
 maximumPullM:pull?maximumPullM:null,maximumGripErrorM:pull?maximumGripErrorM:null,
 wallMs:times.reduce((a,b)=>a+b),medianMs:times[Math.ceil(.5*frames)-1],
 p95Ms:times[Math.ceil(.95*frames)-1],maxMs:times.at(-1)}));
