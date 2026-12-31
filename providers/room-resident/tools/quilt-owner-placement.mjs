
import {readFileSync} from 'node:fs';
import {Vector3 as V,Box3} from 'three';
import {initialSheet,collisionShapes,box,vectors,Sheet,quant,saveDynamics,COLS,ROWS,H} from '../web/room_fabric.js';
import {shellEnergy} from '../web/textile_shell.js';
import {mass} from '../web/textile_mesh.js';
import catalog from '../web/objects.json' with {type:'json'};
const state=JSON.parse(readFileSync(0,'utf8'));
if(state.posture!=='standing'||state.activity||state.fabricHold||state.quiltSurface.grip)
 throw Error('Require idle standing native boundary and unheld quilt');
const origin=initialSheet(),current=vectors(state.quiltSurface.positions);
const centroid=p=>p.reduce((v,x)=>v.add(x),new V()).multiplyScalar(1/p.length);
const before=centroid(current),rest=centroid(origin),minY=Math.min(...origin.map(p=>p.y));
const shapes=collisionShapes(catalog,state.objects??{});
for(const t of state.textiles?.tools??[])if(t.size)shapes.push(box(t.id,t.p,t.size,t.yaw||0));
if(state.textiles?.holds&&Object.keys(state.textiles.holds).length)throw Error('Active workshop hold');
if(state.textiles?.pieces?.length)throw Error('Require native workshop collider qualification');
const bodyRadius=.60;
const actor=new V(state.x,0,state.z);
const arms=state.quiltSurface.armGeometry??{};
for(const arm of Object.values(arms))for(const p of Object.values(arm)){
 if(Math.hypot(p[0]-state.x,p[2]-state.z)>.60)throw Error('Extended body requires native collider qualification');
}
const template=new Sheet(),faces=template.faces,clearance=template.material.thickness/2+.001;
const actorDistance=p=>Math.hypot(p.x-actor.x,p.z-actor.z)-bodyRadius;
const distance=(shape,p)=>{
 if(shape.distance)return shape.distance(p);
 if(shape.segment){
  const {a,b,r}=shape.segment,d=b.clone().sub(a);
  const t=Math.max(0,Math.min(1,p.clone().sub(a).dot(d)/(d.lengthSq()||1)));
  return p.distanceTo(a.clone().addScaledVector(d,t))-r-.009;
 }throw Error('Unknown collider');
};
// Signed distance is 1-Lipschitz. A triangle is proved clear if the
// clearance of its centroid exceeds the greatest centroid-to-vertex
// distance. Otherwise subdivide, treating any unresolved triangle as unsafe.
function prove(a,b,c,dist,depth=0){
 const m=a.clone().add(b).add(c).multiplyScalar(1/3),d=dist(m);
 if(d<=clearance)return false;
 if(d-clearance>=Math.max(m.distanceTo(a),m.distanceTo(b),m.distanceTo(c)))return true;
 if(depth>=10)return false;
 const ab=a.clone().lerp(b,.5),bc=b.clone().lerp(c,.5),ca=c.clone().lerp(a,.5);
 return prove(a,ab,ca,dist,depth+1)&&prove(ab,b,bc,dist,depth+1)&&prove(ca,bc,c,dist,depth+1)&&prove(ab,bc,ca,dist,depth+1);
}
const candidates=[];
for(let X=-1.8;X<=1.8+1e-9;X+=.15)for(let Z=-1.8;Z<=1.8+1e-9;Z+=.15)
 for(let yaw=0;yaw<2*Math.PI-1e-9;yaw+=Math.PI/4)candidates.push({X,Z,yaw,score:Math.hypot(X-before.x,Z-before.z)});
candidates.sort((a,b)=>a.score-b.score);
let best;
for(const candidate of candidates){
 const {X,Z,yaw}=candidate,c=Math.cos(yaw),s=Math.sin(yaw);
 const points=origin.map(p=>{const x=p.x-rest.x,z=p.z-rest.z;return new V(X+x*c+z*s,p.y-minY+.035,Z+z*c-x*s)});
 if(points.some(p=>Math.abs(p.x)>2.70||Math.abs(p.z)>2.30||actorDistance(p)<=clearance))continue;
 const bounds=new Box3().setFromPoints(points).expandByScalar(clearance);
 const relevant=shapes.filter(o=>!o.bounds||o.bounds.intersectsBox(bounds));
 if(points.some(p=>relevant.some(o=>distance(o,p)<=clearance)))continue;
 const checks=[actorDistance,...relevant.map(o=>p=>distance(o,p))];
 if(!faces.every(f=>checks.every(d=>prove(...f.map(i=>points[i]),d))))continue;
 best={...candidate,points,relevant:relevant.map(o=>o.id)};break;
}
if(!best)throw Error('No clear floor placement');
const sheet=new Sheet(best.points),e=shellEnergy(sheet.shell,sheet.mesh.stepSeconds);
if(e.membraneJ>1e-8||e.bendingJ>1e-8||e.kineticJ!==0)throw Error('Nonzero placement strain');
const q=state.quiltSurface,positions=quant(sheet.p),previous=quant(sheet.prev);
const placement={cols:COLS,rows:ROWS,positions,previous,dynamics:saveDynamics(sheet.mesh),
 contacts:{},grip:null,revision:state.roomRevision,operationId:'',seq:q.seq,physicalEpoch:state.physicalEpoch,
 materialClock:q.materialClock,settled:false,
 center:[0,1,2].map(i=> (Math.min(...positions.filter((_,j)=>j%3===i))+Math.max(...positions.filter((_,j)=>j%3===i)))*.0005),
 mechanics:{material:sheet.material.name,thicknessM:sheet.material.thickness,densityKgM2:sheet.material.density,massKg:mass(sheet.mesh),
 peakAxialExtension:0,estimatedSupportN:0,handForceEstimateN:0,handSlipM:0,...e,checked:false,accepted:false,
 importWorkJ:0,importCorrectionM:0,unresolvedJ:0,workBoundJ:0,netWorkResidualJ:0,workToleranceJ:0,substeps:0,retries:0}};
console.log(JSON.stringify({placement,proof:{x:best.X,z:best.Z,yaw:best.yaw,distanceM:best.score,clearanceM:clearance,bodyRadiusM:bodyRadius,
 colliders:best.relevant,triangles:faces.length,minY:Math.min(...sheet.p.map(p=>p.y)),maxY:Math.max(...sheet.p.map(p=>p.y)),energy:e}}));
