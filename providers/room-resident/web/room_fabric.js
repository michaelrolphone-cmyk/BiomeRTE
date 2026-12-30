import {immediate,resultOf,retainedRigReaction} from './textile_async.js';
import {PhysicalIslandSleep,islandBounds,supportedIsland} from './physical_sleep.js';
// Detached cloth in room metres. Material coordinates survive every fold.
// There are no attitude, bed-anchor or rest-position springs.
import * as T from 'three';
import {PRESETS,resolveMaterial} from './textile_presets.js';
import {projectCapsules,softContacts} from './textile_contact.js';
import {mass,pack} from './textile_mesh.js';
import {constraints,stepCloth,sweptBounds} from './textile_physics.js';
import {makeShell,beginShell,solveShell,shellEnergy} from './textile_shell.js';
export const COLS=17, ROWS=19;
const N=COLS*ROWS,H=1/45,SKIN=.009,C=Math.cos,S=Math.sin,P=Math.PI;
const FOREARM_RADIUS=.044,UPPER_ARM_RADIUS=.056;
const bodySegments=[['Pelvis','Spine',.155],['Spine','Neck',.14],['Pelvis','Neck',.14],['Neck','Head',.102],
  ['UpperArmL','UpperArmR',.10],['ThighL','ThighR',.13],['Head','Nose',.11],
  ...['L','R'].flatMap(s=>[['Thigh'+s,'Shin'+s,.084],['Shin'+s,'Foot'+s,.056],
    ['UpperArm'+s,'Forearm'+s,UPPER_ARM_RADIUS],['Forearm'+s,'Hand'+s,FOREARM_RADIUS]])];
// The same swept capsule and box clearances used by the articulated
// reach and the physical barrier, in room metres.
export function supportAtHand(state,hand){
 if(state.grip?.id!=='textiles'||!hand.center)return;
 const [x,y,z]=hand.center;
 let support;
 for(const t of state.textiles?.tools||[]){
   if(t.kind!=='table'||!t.size)continue;
   const dx=x-t.p[0],dz=z-t.p[2],cs=C(t.yaw||0),sn=S(t.yaw||0);
   if(Math.abs(dx*cs-dz*sn)>t.size[0]/2||Math.abs(dx*sn+dz*cs)>t.size[2]/2)continue;
   if(y<t.p[1]-t.size[1])continue;
   if(!support||support.top<t.p[1])support={top:t.p[1],
     wrist:t.p[1]+SKIN+FOREARM_RADIUS+SKIN,elbow:t.p[1]+SKIN+UPPER_ARM_RADIUS+SKIN};
 }
 return support;
}
const V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z);
// Both room consumers use the same maximum fixed-step catch-up interval.
// A path longer than the represented time is unobserved, even if the
// renderer later sees both endpoints. Never compress it into one sweep.
export const CATCH_UP=.18;
export function poseStamp(s,wall,authority){
 const {physicalEpoch,portraitDigest,silk,clock,x,z,yaw,distance,actionId,physicalElapsed}=s;
 const stamp={physicalEpoch,portraitDigest,silk,clock,x,z,yaw,distance,wall,authority,actionId,physicalElapsed};
 if(authority&&Number.isFinite(s.physicalRecoveryStep))stamp.recoveryStep=s.physicalRecoveryStep;
 return stamp;
}
function sameReplay(a,b){
 return a?.recoveryStep!=null&&b.recoveryStep!=null&&a.physicalEpoch===b.physicalEpoch&&a.actionId===b.actionId;
}
// A recovered trajectory starts at a measured boundary and supplies one
// interval per proposal. Replaying an already solved proposal adds no time.
export function recoveryInterval(a,b){
 if(b.recoveryStep==null)return null;
 return sameReplay(a,b)&&a.physicalElapsed===b.physicalElapsed?0:b.recoveryStep;
}
export function sweepBreak(a,b){
 if(!a)return 'initial';
 if(a.authority!==b.authority)return 'authority';
 if(a.physicalEpoch!==b.physicalEpoch)return 'reposition';
 if(a.portraitDigest!==b.portraitDigest||a.silk!==b.silk)return 'model';
 if(a.actionId&&a.actionId===b.actionId&&b.physicalElapsed<a.physicalElapsed)return 'rewind';
 for(const key of ['clock','wall']){
   if(key==='wall'&&sameReplay(a,b))continue;
   const dt=b[key]-a[key];
   if(Number.isFinite(dt)&&(dt<0||dt>CATCH_UP))return 'clock-gap';
 }
 // Paths use cumulative odometry (rounded to micrometres for rigid
 // transport). A shorter path than the root chord means at least one
 // sample belongs to another history. Turning in place is permitted.
 const chord=Math.hypot(b.x-a.x,b.z-a.z),travel=b.distance-a.distance;
 if(Number.isFinite(chord+travel)&&travel+3e-6<chord)return 'odometry';
}
// The two solved pad centres must straddle this material point and both
// surfaces must make contact. Old replay records use the workshop's existing
// 40 mm unloaded pad pair, until native probe dimensions are available.
export function padReading(pair,native=false){
 if(![pair?.thumb,pair?.index].every(p=>p?.length===3&&p.every(Number.isFinite)))return;
 const a=V(...pair.thumb),b=V(...pair.index),gap=a.distanceTo(b);
 const fallback=pair.radiusM??(native?undefined:.020);
 const thumbRadius=pair.thumbRadiusM??fallback,indexRadius=pair.indexRadiusM??fallback;
 if(![thumbRadius,indexRadius].every(v=>Number.isFinite(v)&&v>0))return;
 const radius=(thumbRadius+indexRadius)/2;
 // Midpoint of the opposing *surfaces*, in the same frame used for
 // garment contact. With unequal tips the centre midpoint can be beyond
 // the smaller pad's reach even when the cloth is held between the two.
 const at=a.clone().lerp(b,gap?clamp(.5+(thumbRadius-indexRadius)/(2*gap)):.5);
 return {a,b,gap,radius,thumbRadius,indexRadius,at};
}
export function pinchDepth(pads,point,halfThickness){
 if(!pads||!point||!(pads.gap>0))return 0;
 const {a,b,gap,thumbRadius,indexRadius}=pads;
 const along=V().subVectors(point,a).dot(V().subVectors(b,a));
 if(!(along>0&&along<gap*gap))return 0;
 return Math.max(0,Math.min(thumbRadius+halfThickness-a.distanceTo(point),
                            indexRadius+halfThickness-b.distanceTo(point)));
}
// An intentional opening can unload a thin sheet in less than 2 mm.
// Require a supported prior sample and actual opening at the material
// point. Lateral slip without opening is still contact loss.
export function openedPinch(prior,pads,point,halfThickness,heldGap,savedAt){
 if(!pads||!point)return false;
 const reach=pads.radius+halfThickness;
 if(!(pads.at.distanceTo(point)<reach&&pads.gap>(prior?.gap??heldGap)))return false;
 if(prior){
   if(!pinchDepth(prior,point,halfThickness))return false;
 }else{
   // Restored workshop holds have a measured centre and closed gap, but
   // no previous probe pair. Only compare gaps at the same material point.
   // Never reconstruct fingers or feed this comparison into a sweep.
   if(!(heldGap>0&&heldGap<2*reach&&savedAt&&point.distanceTo(V(...savedAt))<reach))return false;
   if(pads.gap<2*reach&&!pinchDepth(pads,point,halfThickness))return false;
 }
 return pads.gap>heldGap+.002||pads.gap>=2*reach;
}
export function interpolatePose(previous,next,t){
 if(!previous||!next||t>=1)return next;
 if(Array.isArray(next))return next.map((v,i)=>Number.isFinite(previous[i])?previous[i]+(v-previous[i])*t:v);
 if(typeof next!=='object')return next;
 return Object.fromEntries(Object.keys(next).map(k=>[k,interpolatePose(previous[k],next[k],t)]));
}
// Test fastener placement against the part of a solved capsule closest
// to the selected joint. With only the endpoint available, use its cap.
export function fastenerContact(joints,name,point,thickness){
 if(!joints?.[name])return {distanceAtAttemptM:null,reachM:null,contact:false};
 const at=V(...joints[name]),distanceAtAttemptM=point.distanceTo(at);
 let clearanceM=Infinity,reachM=null;
 for(const [a,b,r] of bodySegments){
   if(a!==name&&b!==name)continue;
   const end=joints[a===name?b:a],center=at.clone();
   if(end){
     const line=new T.Line3(at,V(...end));
     if(line.distanceSq()>0)line.at(Math.min(.5,line.closestPointToPointParameter(point,true)),center);
   }
   const clearance=point.distanceTo(center)-r-thickness/2;
   if(clearance<clearanceM){clearanceM=clearance;reachM=at.distanceTo(center)+r+thickness/2;}
 }
 return {distanceAtAttemptM,reachM,clearanceM:Number.isFinite(clearanceM)?clearanceM:null,contact:clearanceM<=.00003};
}
// Rest is evaluated per physics step. These numerical tolerances are tied
// to the millimetre replay quantization, not to the display frame rate.
const REST_STEPS=12,MAX_DRIFT=.00025,PEAK_SPEED=.010,RMS_SPEED=.001;
const clamp=(v,a=0,b=1)=>Math.max(a,Math.min(b,v));
const ri=(i,j)=>j*COLS+i;
// Shared authored material grid, including the fringe and hanging sides.
import pattern from './room_fabric_rest.json' with {type:'json'};
export function initialSheet(){return Array.from({length:N},(_,i)=>V(...pattern.xyz.slice(3*i,3*i+3)));}
const rest=initialSheet();
function weights(uv){
  const x=clamp(uv[0])*(COLS-1),y=clamp(uv[1])*(ROWS-1);
  const i=Math.min(COLS-2,Math.floor(x)),j=Math.min(ROWS-2,Math.floor(y)),a=x-i,b=y-j;
  return [[ri(i,j),(1-a)*(1-b)],[ri(i+1,j),a*(1-b)],[ri(i,j+1),(1-a)*b],[ri(i+1,j+1),a*b]];
}
const blend=(p,w)=>w.reduce((v,[i,k])=>v.addScaledVector(p[i],k),V());
// Reuse the exact diagonal used to bind visible trim to the grid. The
// authoring file contains a draped surface and no flat cutting pattern.
// Estimate each material interval from its median arc across grid lines.
function intervals(cols,rows,at){
 const line=[0];
 for(let i=1;i<cols;i++){
   const arcs=Array.from({length:rows},(_,j)=>rest[at(i,j)].distanceTo(rest[at(i-1,j)])).sort((a,b)=>a-b);
   line.push(line[i-1]+arcs[rows>>1]);
 }
 return line;
}
const warp=intervals(COLS,ROWS,ri),weft=intervals(ROWS,COLS,(i,j)=>ri(j,i));
const sheetUV=rest.map((_,i)=>[warp[i%COLS],weft[i/COLS|0]]),sheetFaces=[];
for(let j=0;j<ROWS-1;j++)for(let i=0;i<COLS-1;i++){
 const x=ri(i,j);sheetFaces.push([x,x+1,x+COLS],[x+COLS+1,x+COLS,x+1]);
}
// The public sheet keeps the original normalized chart, controls and render
// bindings. The actual article lives in the same solver as any cut panel.
// The median arcs address material points only. Original local XYZ triangles
// supply the metric, mass and signed rest angles on the non-flat authored grid.
export class Sheet {
 constructor(points=initialSheet(),prior,material=PRESETS.quilt,patternUV=null,history=null){
   this.material=resolveMaterial(material);this.faces=sheetFaces;this.uv=patternUV??sheetUV;this.id='quilt';
   this.p=points;this.prev=prior||points.map(x=>x.clone());this.grip=null;this.viewerGrip=null;
   this.contacts={};this.contactNodes=new Set();
   const [width,length]=this.uv.at(-1);
   this.mesh={id:this.id,root:this.id,parent:null,form:'bedding',width,length,
     revision:0,material:this.material,uv:this.uv,faces:this.faces,
     p:this.p,prev:this.prev,stepSeconds:H,contactNodes:{},
     ...(!patternUV&&{referenceP:initialSheet()})};
   if(history)restoreDynamics(this.mesh,history);
   this.shell=constraints(this.mesh);
   this.needsPlacement=!history;
 }
 get tension(){return this.mesh.tension;}
 get relaxedStrain(){return this.mesh.relaxedStrain;}
 // Prepare a detached Workshop record. No change of live owner, grip or
 // draw binding. Callers must resolve conflicting supports before handing
 // over a save. A four-node legacy hold cannot silently become a three-node
 // Workshop hold. Occupancy is a preflight, not a rollout qualification.
 workshopCandidate(id,shapes){
   if(!/^cloth-[0-9]+$/.test(id)||!Array.isArray(shapes))throw TypeError('Supply a cloth ID and the collision environment');
   const issues=[],overlaps={};
   if(this.grip||this.viewerGrip)issues.push('active-grip');
   const [width,length]=this.uv.at(-1);
   const m={id,root:id,parent:null,form:'bedding',revision:0,width,length,
     material:this.material,uv:this.uv,faces:this.faces,stepSeconds:this.mesh.stepSeconds,
     p:this.p.map(p=>p.clone()),prev:this.prev.map(p=>p.clone())};
   if(this.mesh.referenceP)m.referenceP=initialSheet();
   if(this.relaxedStrain)m.relaxedStrain=this.relaxedStrain.slice();
   if(![...m.p,...m.prev].every(p=>Number.isFinite(p.x+p.y+p.z)))
     throw RangeError('Nonfinite saved quilt');
   const shell=makeShell(m),energy=shellEnergy(shell,m.stepSeconds);
   if(!Number.isFinite(energy.totalJ))issues.push('nonfinite-energy');
   const q=V(),record=(id,d)=>{
     if(!(d>0))return;
     const o=overlaps[id]??={nodes:0,maximumM:0};
     o.nodes++;o.maximumM=Math.max(o.maximumM,d);
   };
   for(const p of m.p){
     record('floor',m.material.thickness*.5-p.y);
     for(const shape of shapes){
       if(shape.segment||shape.bounds&&!shape.bounds.containsPoint(p))continue;
       if(shape.project(q.copy(p),p))record(shape.id,q.distanceTo(p));
     }
   }
   // Capsule witnesses include edge and face interiors. Test on the copy
   // with no simulated motion, then discard every trial displacement.
   if(shapes.some(o=>o.segment)){
     const probe={...m,p:m.p.map(p=>p.clone()),prev:m.p};
     const hit=projectCapsules(probe,shapes,shell.inv,H);
     if(hit.uncertain)issues.push('unresolved-capsule');
     probe.p.forEach((p,i)=>record('capsules',p.distanceTo(m.p[i])));
   }
   if(Object.keys(overlaps).length)issues.push('support-overlap');
   const massKg=mass(m);
   return {issues,overlaps,energy,massKg,piece:issues.length?null:structuredClone({...pack(m),mass:massKg})};
 }
 at(uv){return blend(this.p,weights(uv));}
 grab(uv,actualHand,pads){
   const w=weights(uv),at=blend(this.p,w);
   // Exact point loads are also used by mechanical test fixtures.
   // A resident pinch always supplies the measured pair.
   if(pads?!(pinchDepth(pads,at,this.material.thickness/2)>0):!at.equals(actualHand))return false;
   this.grip={uv:[...uv],w,at:actualHand.clone(),gap:pads?.gap,offset:at.sub(actualHand)};return true;
 }
 // Static feasibility at import only. The original bed and pillow bounds
 // intersected the authored surface. A dynamic 1/h² impulse at import
 // produces energy unrelated to the incoming state. Distribute the correction
 // with the common block solver and apply the same offset to both samples.
 place(colliders){
   const {mesh:m,shell}=this,env=colliders.filter(c=>!c.segment&&c.distance);
   const rails=colliders.filter(c=>c.supportEdge);
   const q=V(),source=m.p.map(p=>p.clone()),delta=m.prev.map((p,i)=>p.clone().sub(source[i]));
   let overlap=0;
   for(const p of m.p)for(const o of env)if(!o.bounds||o.bounds.containsPoint(p)){
     if(o.project(q.copy(p),p))overlap=Math.max(overlap,q.distanceTo(p));
   }
   if(rails.length){
     const probe={...m,p:source.map(p=>p.clone()),prev:source,contactNodes:null};
     projectCapsules(probe,rails,shell.inv,H);
     for(let i=0;i<N;i++)overlap=Math.max(overlap,probe.p[i].distanceTo(source[i]));
   }
   if(!overlap)return;
   const input=shellEnergy(shell,m.stepSeconds);
   for(let i=0;i<N;i++)m.prev[i].copy(m.p[i]);
   beginShell(shell,H);
   let best=Infinity;
   const feasible=source.map(p=>p.clone());
   for(let pass=0;pass<48;pass++){
     solveShell(shell,H);
     if(pass%3===2)softContacts([m],constraints,H);
     if(rails.length)projectCapsules(m,rails,shell.inv,H);
     for(const p of m.p)for(const o of env)if(!o.bounds||o.bounds.containsPoint(p))o.project(p,p);
     if(pass%3===2){
       const e=shellEnergy(shell,H),residual=e.membraneJ+e.bendingJ;
       if(residual<best){best=residual;for(let i=0;i<N;i++)feasible[i].copy(m.p[i]);}
     }
   }
   for(let i=0;i<N;i++){
     m.p[i].copy(feasible[i]);
     m.prev[i].copy(m.p[i]).add(delta[i]);
   }
   const placed=shellEnergy(shell,m.stepSeconds);
   this.placement={overlapM:overlap,maximumCorrectionM:Math.max(...m.p.map((p,i)=>p.distanceTo(source[i]))),
     energyChangeJ:placed.totalJ-input.totalJ};
 }
 prepare(colliders,hand){
   if(this.needsPlacement){this.place(colliders);this.needsPlacement=false;}
   const handles=[];
   // Exact four-node interpolation. Replacing this with a triangle lookup
   // moves an off-grid grip when loading a folded save.
   const bind=(grip,goal,capacityN)=>{
     const {w}=grip;
     handles.push({id:this.id,owner:grip,origin:grip.lastGoal??blend(this.p,w),
       binding:{f:w.map(a=>a[0]),w:w.map(a=>a[1])},goal,capacityN});
   };
   if(this.grip&&hand)bind(this.grip,hand.clone().add(this.grip.offset),this.grip.capacityN);
   if(this.viewerGrip)bind(this.viewerGrip,this.viewerGrip.goal);
   this.handles=handles;
   return {mesh:this.mesh,handles};
 }
 finish(report){
   const m=this.mesh;
   if(!report||typeof report.then==='function')throw TypeError('Expected a completed quilt integration');
   this.retainedSleep=null;this.rigReaction=retainedRigReaction(report.rigContact);
   this.integration=report.accepted===false?report:report.components?.find(c=>c.ids.includes(m.id))??report;
   this.contacts={};this.contactNodes.clear();
   if(this.integration.accepted===false){this.capsuleContact=null;return;}
   for(const h of this.handles??[])h.owner.lastGoal=h.goal.clone();
   for(const [id,indices] of Object.entries(m.contactNodes)){
     // Retain the native aggregate alongside article-specific contacts.
     for(const i of indices){
       this.touch(i,id);
       if(id.startsWith('wardrobe/'))this.touch(i,'clothing');
     }
   }
   this.capsuleContact=m.contactEstimate;
 }
 step(...args){return immediate(this.stepSteps(...args));}
 *stepSteps(colliders,hand,advance=stepCloth,options={}){
   const {mesh,handles}=this.prepare(colliders,hand);
   const result=yield* resultOf(advance([mesh],colliders,[],handles,options));
   this.finish(result);
   return result;
 }
 touch(i,id){this.contactNodes.add(i);(this.contacts[id]??=new Set()).add(i);}
 quiet(origin){
   if(!this.contactNodes.size||this.grip||this.viewerGrip||
      this.selfReport?.uncertain||this.capsuleContact?.uncertain)return false;
   let sum=0;
   for(let i=0;i<N;i++){
     const d2=this.p[i].distanceToSquared(this.prev[i])*(H/this.mesh.stepSeconds)**2;
     if(d2>(PEAK_SPEED*H)**2||this.p[i].distanceToSquared(origin[i])>MAX_DRIFT**2)return false;
     sum+=d2;
   }
   return sum<=N*(RMS_SPEED*H)**2;
 }
 selfContact(){
   this.selfReport=softContacts([this.mesh],constraints,H);
 }
}
// The transported form is an exact snapshot of a known collider closure.
// Unknown or changed projection functions are intentionally not serializable.
// JSON numbers round-trip finite doubles; preserve signed zero explicitly.
const colliderContract=new WeakMap();
const wireNumber=n=>{
 if(!Number.isFinite(n))throw TypeError('Nonfinite collider coordinate');
 return Object.is(n,-0)?'-0':n;
};
const readNumber=n=>{
 if(n==='-0')return -0;
 if(!Number.isFinite(n))throw TypeError('Invalid collider coordinate');
 return n;
};
const wireVec=(v,n=3)=>{
 const values=Array.from(v);
 if(values.length!==n)throw TypeError('Invalid collider vector length');
 return values.map(wireNumber);
};
const readVec=(v,n=3)=>{
 if(!Array.isArray(v)||v.length!==n)throw TypeError('Invalid collider vector length');
 return v.map(readNumber);
};
const sameVec=(a,b)=>a.length===b.length&&a.every((v,i)=>Object.is(v,b[i]));
const vectorWire=v=>wireVec(v.toArray());
function wireBounds(b){
 if(!b?.isBox3)throw TypeError('Invalid collider bounds');
 if(b.min.x===Infinity&&b.min.y===Infinity&&b.min.z===Infinity&&
    b.max.x===-Infinity&&b.max.y===-Infinity&&b.max.z===-Infinity)return null;
 return [vectorWire(b.min),vectorWire(b.max)];
}
function readBounds(v){
 if(v===null)return new T.Box3();
 if(!Array.isArray(v)||v.length!==2)throw TypeError('Invalid collider bounds');
 return new T.Box3(V(...readVec(v[0])),V(...readVec(v[1])));
}
function knownCollider(shape,describe){
 // Do not make array snapshots of every ephemeral swept capsule in the
 // hot path. Only the known projection closures and segment reference
 // are retained; their numerical descriptor is evaluated at handover.
 colliderContract.set(shape,{describe,project:shape.project,distance:shape.distance,
   blocks:shape.blocks,refresh:shape.refresh,segment:shape.segment});
 return shape;
}
export function describeCollider(shape){
 const known=colliderContract.get(shape);
 if(!known||known.project!==shape.project||known.distance!==shape.distance||
    known.blocks!==shape.blocks||known.refresh!==shape.refresh||known.segment!==shape.segment)return null;
 try{
   const value=known.describe(shape);
   if(!value)return null;
   if(Object.hasOwn(shape,'id')&&typeof shape.id!=='string')return null;
   if(Object.hasOwn(shape,'supportEdge')&&typeof shape.supportEdge!=='boolean')return null;
   return {version:1,...value,bounds:wireBounds(shape.bounds),
     ...(Object.hasOwn(shape,'id')?{id:shape.id}:{}),
     ...(Object.hasOwn(shape,'supportEdge')?{supportEdge:shape.supportEdge}:{})};
 }catch{return null;}
}
// Only an unchanged, authored closure can enter the static box kernel.
// Bounds and padding come from the physical collider, not a visual mesh.
export function deviceBox(shape){
 const d=describeCollider(shape);
 if(d?.type!=='box'||!d.bounds||typeof d.id!=='string'||shape.projectTrial)return null;
 const yaw=readNumber(d.yaw),half=readVec(d.size).map(x=>x*.5+SKIN);
 if(!half.every(x=>x>0))return null;
 return {id:d.id,row:[...readVec(d.center),...half,...readVec(d.bounds[0]),...readVec(d.bounds[1]),C(yaw),S(yaw)]};
}
// Only the original native swept capsule is serializable. Custom segment
// projectors still use the existing CPU path.
export function deviceCapsule(shape){
 const desc=describeCollider(shape);
 if(desc?.type!=='capsule'||!shape.segment||!shape.bounds||!shape.id)return null;
 const {a,b,oldA,oldB,r}=shape.segment;
 const row=[...a.toArray(),...b.toArray(),...oldA.toArray(),...oldB.toArray(),r,...shape.bounds.min.toArray(),...shape.bounds.max.toArray()];
 return row.every(Number.isFinite)?{id:shape.id,row}:null;
}
// Exact authored rigid descriptor for native intervals. Child order,
 // full affine transform/inverse, sampled cell identity and broad
 // bounds remain the values used by the original closure.
export function deviceRigid(shape){
 if(shape.projectTrial)return null;
 const d=describeCollider(shape);if(!d?.bounds||typeof d.id!=='string')return null;
 function node(desc){
   const bounds=desc.bounds?.flatMap(v=>readVec(v));if(!bounds)return null;
   if(desc.type==='box'){
     const yaw=readNumber(desc.yaw),half=readVec(desc.size).map(x=>x*.5+SKIN);
     if(!half.every(x=>x>0))return null;
     return {type:'box',bounds,row:[...readVec(desc.center),...half,...bounds,C(yaw),S(yaw)]};
   }
   if(desc.type==='disk')return {type:'disk',bounds,planes:desc.planes.map(([n,k])=>[...readVec(n),readNumber(k)])};
   if(desc.type==='surface')return {type:'surface',bounds,cells:desc.cells.map(([k,v])=>[k,...readVec(v)]).sort((a,b)=>a[0]-b[0])};
   if(desc.type==='compound'){
     const components=desc.components.map(node);if(components.some(x=>!x))return null;
     const matrix=readVec(desc.matrix,16),inverse=new T.Matrix4().fromArray(matrix).invert().toArray();
     return {type:'compound',bounds,matrix,inverse,components};
   }
   return null;
 }
 try{const row=node(d);return row?{...row,id:d.id}:null;}catch{return null;}
}
export function restoreCollider(desc){
 if(!desc||desc.version!==1||Object.hasOwn(desc,'id')&&typeof desc.id!=='string'||
    Object.hasOwn(desc,'supportEdge')&&typeof desc.supportEdge!=='boolean')throw TypeError('Invalid collider descriptor');
 const broad=readBounds(desc.bounds);
 let shape;
 switch(desc.type){
   case 'capsule':
     shape=capsule(desc.id,V(...readVec(desc.a)),V(...readVec(desc.b)),readNumber(desc.r),
       V(...readVec(desc.oldA)),V(...readVec(desc.oldB)));
     break;
   case 'box':
     shape=box(desc.id,readVec(desc.center),readVec(desc.size),readNumber(desc.yaw));
     break;
   case 'disk':{
     if(!Array.isArray(desc.planes)||desc.planes.length<5)throw TypeError('Invalid disk planes');
     const planes=desc.planes.map(row=>{
       if(!Array.isArray(row)||row.length!==2)throw TypeError('Invalid disk plane');
       return {n:V(...readVec(row[0])),k:readNumber(row[1])};
     });
     shape=diskPlanes(V(...readVec(desc.center)),V(...readVec(desc.normal)),planes,broad);
     break;
   }
   case 'compound':{
     if(!Array.isArray(desc.components)||!desc.components.length)throw TypeError('Invalid collider components');
     const components=desc.components.map(restoreCollider);
     if(components.some(c=>!c.blocks||!c.distance))throw TypeError('Invalid compound component');
     const union=new T.Box3();
     for(const c of components)union.union(c.bounds);
     shape=compoundCollider(desc.id,components,union,null,new T.Matrix4().fromArray(readVec(desc.matrix,16)));
     break;
   }
   case 'surface':{
     if(!Number.isSafeInteger(desc.samples)||desc.samples<0||!Array.isArray(desc.cells))throw TypeError('Invalid surface cells');
     const cells=new Map();
     for(const row of desc.cells){
       if(!Array.isArray(row)||row.length!==2||!Number.isSafeInteger(row[0])||cells.has(row[0]))throw TypeError('Invalid surface cell');
       cells.set(row[0],readVec(row[1]));
     }
     if(cells.size>desc.samples)throw TypeError('Invalid surface samples');
     shape=surfaceCells(desc.id,cells,desc.samples,broad);
     break;
   }
   default:throw TypeError('Unsupported collider descriptor');
 }
 // Preserve the actual broad phase including any conservative expansion;
 // the local projection function remains the exact original implementation.
 shape.bounds.copy(broad);
 if(Object.hasOwn(desc,'id'))shape.id=desc.id;else delete shape.id;
 if(Object.hasOwn(desc,'supportEdge'))shape.supportEdge=desc.supportEdge;
 return shape;
}
export function capsule(id,a,b,r,oldA=a,oldB=b){
 const axis=b.clone().sub(a),len=axis.lengthSq(),q=V(),delta=V(),R=r+SKIN,vel=V(),probe=V();
 const near=(p)=>{q.copy(axis).multiplyScalar(len?clamp(delta.subVectors(p,a).dot(axis)/len):0).add(a);return delta.subVectors(p,q).length();};
 const bounds=new T.Box3().setFromPoints([a,b,oldA,oldB]).expandByScalar(R+.00003);
 const segment={a,b,r,oldA,oldB};
 const shape={id,bounds,segment,project(p,prev){
   const length=vel.subVectors(p,prev).length(),oldDist=near(prev);
   // Start-side is authoritative even if a fast pull ends *inside* the
   // opposite half rather than entirely beyond it.
   if(length>R*.50&&oldDist>=R-.00001){
     vel.multiplyScalar(1/length);let l=0;
     for(let n=0;n<32&&l<=length;n++){
       probe.copy(prev).addScaledVector(vel,l);const clearance=near(probe)-R;
       if(clearance<.00002){
         const normal=delta.normalize(),inward=normal.dot(p.clone().sub(probe));
         if(inward<0){p.addScaledVector(normal,-inward+.00002);return true;}
         break;
       }
       l+=clearance;
     }
   }
   const d=near(p);if(d>=R)return false;
   if(d<1e-7){delta.subVectors(prev,q);if(!delta.lengthSq())delta.set(0,1,0);}
   p.copy(q).addScaledVector(delta.normalize(),R);return true;
 }};
 return knownCollider(shape,current=>{
   if(current.segment!==segment||segment.a!==a||segment.b!==b||segment.oldA!==oldA||segment.oldB!==oldB||
      !Object.is(segment.r,r)||!sameVec(b.clone().sub(a).toArray(),axis.toArray()))return null;
   return {type:'capsule',a:vectorWire(a),b:vectorWire(b),oldA:vectorWire(oldA),oldB:vectorWire(oldB),r:wireNumber(r)};
 });
}
// Clip the solved arm against the actual unpadded solid, not the
// surrounding cloth clearance. Touching a face is allowed.
function penetrates(planes,a,b){
 let lo=0,hi=1;
 for(const {n,k} of planes){
   const start=n.dot(a)-k,end=n.dot(b)-k;
   if(start>=0&&end>=0)return false;
   if(start<0&&end<0)continue;
   const t=start/(start-end);
   if(start>=0)lo=Math.max(lo,t);else hi=Math.min(hi,t);
   if(lo>=hi)return false;
 }
 return true;
}
export function armBarrier(joints,side,point,shapes){
 if(!joints||!point)return;
 const suffix=side==='left'?'L':'R';
 const chain=['UpperArm','Forearm','Hand'].map(k=>joints[k+suffix]&&V(...joints[k+suffix]));
 chain.push(point);
 for(let i=1;i<chain.length;i++){
   const a=chain[i-1],b=chain[i];if(!a||!b)continue;
   for(const o of shapes)if(o.blocks&&intersectsSegmentBox(o.bounds,a,b)&&o.blocks(a,b))return o.id;
 }
}
export function box(id,center,size,yaw=0){
 const cs=C(yaw),sn=S(yaw),half=size.map(n=>n*.5+SKIN);
 const hw=half[0]*Math.abs(cs)+half[2]*Math.abs(sn),hd=half[2]*Math.abs(cs)+half[0]*Math.abs(sn);
 const bounds=new T.Box3(V(center[0]-hw,center[1]-half[1],center[2]-hd),V(center[0]+hw,center[1]+half[1],center[2]+hd));
 function distance(p){
   const x=p.x-center[0],z=p.z-center[2],q=[Math.abs(x*cs-z*sn)-half[0],Math.abs(p.y-center[1])-half[1],Math.abs(x*sn+z*cs)-half[2]];
   return Math.hypot(...q.map(v=>Math.max(0,v)))+Math.min(0,Math.max(...q));
 }
 let planes;
 function blocks(a,b){
   planes??=[V(cs,0,-sn),V(0,1,0),V(sn,0,cs)].flatMap((axis,i)=>[1,-1].map(sign=>{
     const n=axis.clone().multiplyScalar(sign);
     return {n,k:n.dot(V(...center))+size[i]/2};
   }));
   return penetrates(planes,a,b);
 }
 const shape={id,bounds,distance,blocks,project(p,prev){
   const x=p.x-center[0],z=p.z-center[2],q=[x*cs-z*sn,p.y-center[1],x*sn+z*cs];
   const depth=half.map((v,k)=>v-Math.abs(q[k]));
   const dx=prev.x-center[0],dz=prev.z-center[2],old=[dx*cs-dz*sn,prev.y-center[1],dx*sn+dz*cs];
   let k=depth.indexOf(Math.min(...depth));
   if(old.some((v,j)=>Math.abs(v)>=half[j])){
     // Use the actual first face hit, not the first axis outside the old AABB.
     let enter=-Infinity,exit=Infinity,hit=-1;
     for(let j=0;j<3;j++){
       const v=q[j]-old[j];if(Math.abs(v)<1e-9){if(Math.abs(old[j])>half[j])return false;continue;}
       const t0=(-half[j]-old[j])/v,t1=(half[j]-old[j])/v,first=Math.min(t0,t1);
       if(first>=enter){enter=first;hit=j;}exit=Math.min(exit,Math.max(t0,t1));
       if(enter>exit)return false;
     }
     if(hit<0||enter<-.000001||enter>=1||exit<=0)return false;k=hit;
   }else if(depth.some(v=>v<=0))return false;
   q[k]=half[k]*Math.sign(old[k]||q[k]||1);p.set(center[0]+q[0]*cs+q[2]*sn,center[1]+q[1],center[2]+q[2]*cs-q[0]*sn);return true;
 }};
 const originalCenter=Array.from(center).slice(0,3),originalSize=Array.from(size).slice(0,3);
 return knownCollider(shape,()=>size.length===3&&sameVec(originalCenter,Array.from(center).slice(0,3))&&
   sameVec(originalSize,Array.from(size).slice(0,3))?
   {type:'box',center:wireVec(originalCenter),size:wireVec(originalSize),yaw:wireNumber(yaw)}:null);
}
// Actual visible Silk garment particles, in room coordinates. Their upper
// envelope supplements (not replaces) the continuous skeleton barriers.
// Only a patch approaching from above is supported: a resident can still
// slide above a quilt already lying under her.
export function garmentSurface(take){
 const pitch=.035,cells=new Map(),bounds=new T.Box3(),v=V(),key=(i,j)=>i*32768+j;let samples=0;
 take((x,y,z)=>{if(!Number.isFinite(x+y+z))return;bounds.expandByPoint(v.set(x,y,z));const i=Math.floor(x/pitch),j=Math.floor(z/pitch),k=key(i,j),p=cells.get(k);
   if(!p||p[1]<y)cells.set(k,[x,y,z]);samples++;});
 return surfaceCells('clothing',cells,samples,bounds.expandByScalar(pitch));
}
function surfaceCells(id,cells,samples,bounds){
 const pitch=.035,key=(i,j)=>i*32768+j;
 const shape={id,samples,bounds,project(p,prev){
   const i=Math.floor(p.x/pitch),j=Math.floor(p.z/pitch);let best=-Infinity;
   // An invalid trial can cross the bounds with a cell index so large
   // that i + 1 === i. Iterate bounded offsets, never world indices.
   // Leave invalid coordinates untouched for the integration retry.
   if(!Number.isSafeInteger(i)||!Number.isSafeInteger(j))return false;
   for(let a=-1;a<=1;a++)for(let b=-1;b<=1;b++){const s=cells.get(key(i+a,j+b));if(!s)continue;
     const d=(s[0]-p.x)**2+(s[2]-p.z)**2;if(d>pitch*pitch*.67)continue;
     const top=s[1]+.007-d/pitch*.12;
     if(top>p.y&&top<=prev.y+.020&&top>best)best=top;}
   if(best===-Infinity)return false;p.y=best;return true;
 }};
 return knownCollider(shape,current=>{
   if(current.samples!==samples||!Number.isSafeInteger(samples)||Array.from(cells.keys()).some(k=>!Number.isSafeInteger(k)))return null;
   return {type:'surface',samples,cells:Array.from(cells,([k,v])=>[k,wireVec(v)])};
 });
}
function intersectsSegmentBox(b,p,q){
   return Math.max(p.x,q.x)>=b.min.x&&Math.min(p.x,q.x)<=b.max.x&&Math.max(p.y,q.y)>=b.min.y&&Math.min(p.y,q.y)<=b.max.y&&Math.max(p.z,q.z)>=b.min.z&&Math.min(p.z,q.z)<=b.max.z;
}
// A scaled or rotated disk is a flat convex polygon. A box provides
// conservative bounds, but its empty corners cannot support cloth.
// Clip the swept vertex against the rendered rim and both face planes.
function diskCollider(g,m,bounds){
 const pos=g.getAttribute('position'),count=pos.count-2;
 if(count<3||g.parameters?.thetaLength!==2*Math.PI)return;
 const point=i=>V().fromBufferAttribute(pos,i).applyMatrix4(m);
 const center=point(0),rim=Array.from({length:count},(_,i)=>point(i+1));
 const normal=V().crossVectors(rim[0].clone().sub(center),rim[1].clone().sub(center)).normalize();
 if(!normal.lengthSq())return;
 const planes=[];
 function add(n,p){planes.push({n,k:n.dot(p)+SKIN});}
 add(normal,center);add(normal.clone().negate(),center);
 for(let i=0;i<count;i++){
   const a=rim[i],b=rim[(i+1)%count],n=V().subVectors(b,a).cross(normal).normalize();
   if(!n.lengthSq()||n.dot(center)>=n.dot(a))return;
   add(n,a);
 }
 // Rim padding along two tilted axes can exceed the axis-aligned margin.
 const broad=bounds.clone();
 for(let i=0;i<count;i++){
   const a=planes[2+(i+count-1)%count].n,b=planes[2+i].n,d=1+a.dot(b);
   if(d<=1e-12)return;
   const corner=rim[i].clone().addScaledVector(a,SKIN/d).addScaledVector(b,SKIN/d);
   broad.expandByPoint(corner.clone().addScaledVector(normal,SKIN));
   broad.expandByPoint(corner.addScaledVector(normal,-SKIN));
 }
 return diskPlanes(center,normal,planes,broad);
}
function diskPlanes(center,normal,planes,broad){
 const shape={bounds:broad,blocks(a,b){
   const from=normal.dot(V().subVectors(a,center)),to=normal.dot(V().subVectors(b,center));
   if(from*to>=0)return false;
   const at=a.clone().lerp(b,from/(from-to));
   return planes.slice(2).every(({n,k})=>n.dot(at)<k-SKIN);
 },distance(p){
   let d=-Infinity;
   for(const {n,k} of planes)d=Math.max(d,n.dot(p)-k);
   return d;
 },project(p,old){
   let start=-Infinity,end=Infinity,nearest=-Infinity,hit,side,inside=true;
   for(const plane of planes){
     const {n,k}=plane,from=n.dot(old)-k,to=n.dot(p)-k;
     if(from>=0)inside=false;
     if(to>nearest){nearest=to;side=plane;}
     if(from>=0&&to>=0)return false;
     if(from<0&&to<0)continue;
     const t=from/(from-to);
     if(from>=0){
       // Both incident edges can be reached at the same instant.
       // Their bisector avoids an arbitrary sideways kick at the vertex.
       if(hit&&Math.abs(t-start)<1e-12){
         const sum=hit.n.clone().add(n),length=sum.length();
         if(length>1e-12)hit={n:sum.divideScalar(length),k:(hit.k+k)/length};
       }else if(t>start){hit=plane;start=t;}
     }
     else end=Math.min(end,t);
     if(start>=end)return false;
   }
   if(inside){if(nearest>=0)return false;hit=side;}
   if(!hit)return false;
   p.addScaledVector(hit.n,hit.k-hit.n.dot(p));
   return true;
 }};
 return knownCollider(shape,()=>({type:'disk',center:vectorWire(center),normal:vectorWire(normal),
   planes:planes.map(({n,k})=>[vectorWire(n),wireNumber(k)])}));
}

// Capture bounds of actual authored components before material batching. An
// empty space between table legs must stay empty. Boxes are in pivot space;
// the moving root inverse includes pitch/yaw/roll and inherited placement.
export function authoredCollider(id,pivot,parts){
 pivot.updateWorldMatrix(true,true);const toRoot=pivot.matrixWorld.clone().invert(),components=[],union=new T.Box3(),m=new T.Matrix4();
 parts.traverse(o=>{if(!o.isMesh||o.isReflector||!o.visible)return;
   const g=o.geometry;if(!g.boundingBox)g.computeBoundingBox();
   if(!g.boundingBox||g.boundingBox.isEmpty())return;
   const b=g.boundingBox.clone().applyMatrix4(m.multiplyMatrices(toRoot,o.matrixWorld));
   const proxy=box(id,b.getCenter(V()).toArray(),b.getSize(V()).toArray());
   const component=g.type==='CircleGeometry'?(diskCollider(g,m,proxy.bounds)??proxy):proxy;
   components.push(component);union.union(component.bounds);
 });
 if(!components.length)return null;
 return compoundCollider(id,components,union,pivot);
}
function compoundCollider(id,components,union,pivot,snapshot){
 const aa=V(),bb=V(),inverse=new T.Matrix4(),last=new T.Matrix4(),bounds=new T.Box3();
 let cold=true;
 const shape={id,bounds,refresh(){
    if(pivot){
      pivot.updateWorldMatrix(true,false);
      if(cold||!last.equals(pivot.matrixWorld)){
        last.copy(pivot.matrixWorld);inverse.copy(last).invert();bounds.copy(union).applyMatrix4(last);cold=false;
      }
    }else if(cold){
      last.copy(snapshot);inverse.copy(last).invert();bounds.copy(union).applyMatrix4(last);cold=false;
    }
    return this;
 },blocks(a,b){
    aa.copy(a).applyMatrix4(inverse);bb.copy(b).applyMatrix4(inverse);
    return components.some(o=>intersectsSegmentBox(o.bounds,aa,bb)&&o.blocks(aa,bb));
 },distance(p){
    aa.copy(p).applyMatrix4(inverse);let nearest=Infinity;
    for(const shape of components){
      if(shape.bounds.distanceToPoint(aa)>Math.max(0,nearest))continue;
      nearest=Math.min(nearest,shape.distance(aa));
    }
    return nearest;
 },project(p,prev){
    aa.copy(p).applyMatrix4(inverse);bb.copy(prev).applyMatrix4(inverse);let hit=false;
    for(const shape of components){
      if(intersectsSegmentBox(shape.bounds,aa,bb)&&shape.project(aa,bb))hit=true;
    }
    if(hit)p.copy(aa).applyMatrix4(last);return hit;
 }}.refresh();
 return knownCollider(shape,()=>{
   const descriptions=components.map(describeCollider);
   if(descriptions.some(d=>!d))return null;
   return {type:'compound',matrix:wireVec(last.toArray(),16),components:descriptions};
 });
}
const softBed=k=>k==='bed'||k==='mattress'||k==='pillow'||k.startsWith('pillow_');
// A renderer can deliver multiple physics steps at once. Sweep each bone
// across only its own subinterval, never replay the same impulse per step.
export function interpolateCapsules(shapes,from,to){
 if(from===0&&to===1)return shapes;
 return shapes.map(shape=>{
   if(!shape.segment)return shape;
   const {a,b,oldA,oldB,r}=shape.segment;
   if(a.equals(oldA)&&b.equals(oldB))return shape;
   return capsule(shape.id,oldA.clone().lerp(a,to),oldB.clone().lerp(b,to),r,
     oldA.clone().lerp(a,from),oldB.clone().lerp(b,from));
 });
}
// Sweep the measured pad centres even without a workroom inventory.
export function fingerCapsules(pads,previous){
 const shapes=[];
 for(const [side,pad] of Object.entries(pads||{}))for(const key of ['thumb','index']){
   if(!pad?.[key])continue;
   const v=V(...pad[key]),old=V(...(previous?.[side]?.[key]??pad[key]));
   shapes.push(capsule('finger',v,v,.001,old,old));
 }
 return shapes;
}
export function collisionShapes(catalog,poses,joints={},items=null,previousJoints=null){
 const prior=name=>previousJoints?.[name]?V(...previousJoints[name]):undefined;
 const list=[];
 for(const [key,def] of Object.entries(catalog)){
   if(key==='quilt')continue;
   if(items){
     const item=items.get(key);if(!item||!item.pivot.visible)continue;
     if(!softBed(key)&&item.fabricCollider){list.push(item.fabricCollider.refresh());continue;}
     if(!item.fabricCollider&&!softBed(key))continue; // no registered source geometry
   }
   const pos=poses[key]||def.center;let size=def.size,center=pos;
   if(key==='bed'){
     // The catalogue extent includes the headboard. Use the actual deck
     // dimensions and pivot offsets from bedroom.js instead of extruding
     // the wider headboard through both hanging sides.
     const yaw=pos[3]||0,at=(dy,dz)=>[pos[0]+S(yaw)*dz,pos[1]+dy,pos[2]+C(yaw)*dz];
     list.push(box(key,at(-.038,-1.085),[1.78,1.23,.12],yaw));
     for(const x of [-.74,.74])for(const z of [-.955,1.015]){
       const foot=at(-.559,z);
       foot[0]+=C(yaw)*x;foot[2]-=S(yaw)*x;
       list.push(box(key,foot,[.112,.238,.112],yaw));
     }
     size=[1.72,.218,2.24];center=at(-.430,.025);
   }else if(def.support==='mattress'&&catalog.mattress){
     // The rigid cushion proxies extend below the support they sit on,
     // leaving no possible gap for a textile. Approximate local underside
     // compression only for cushions still resting on their support.
     const bed=catalog.mattress,at=poses.mattress||bed.center;
     const x=pos[0]-at[0],z=pos[2]-at[2],yaw=at[3]||0;
     const height=at[1]+bed.size[1]/2,base=pos[1]-size[1]/2;
     if(size[1]/2>2*SKIN+PRESETS.quilt.thickness&&Math.abs(x*C(yaw)-z*S(yaw))<=bed.size[0]/2&&Math.abs(x*S(yaw)+z*C(yaw))<=bed.size[2]/2&&
       pos[1]>height&&base<height+2*SKIN){
       const compressed=height+2*SKIN+PRESETS.quilt.thickness-base;
       size=[size[0],size[1]-compressed,size[2]];
       center=[pos[0],pos[1]+compressed/2,pos[2]];
     }
   }
   const yaw=pos[3]||0;
   list.push(box(key,center,size,yaw));
   // A rounded furniture edge can enter the interior of a triangle while
   // all its vertices pass either side of the corner. Use the radii from
   // bedroom.js as continuous capsule supports at the perimeter as well.
   // Position the fillet on the padded collision boundary. Capsule
   // contact adds the fabric half-thickness separately.
   const radius=key==='mattress'?.092:key==='bed'?.055:0,corner=radius-SKIN;
   if(corner>0){
     const x=size[0]/2-corner,z=size[2]/2-corner,y=center[1]+size[1]/2-corner;
     const point=(u,v)=>V(center[0]+C(yaw)*u+S(yaw)*v,y,center[2]+C(yaw)*v-S(yaw)*u);
     for(const side of [-1,1])for(const [a,b] of [[point(x*side,-z),point(x*side,z)],[point(-x,z*side),point(x,z*side)]]){
       const edge=capsule(key,a,b,corner);edge.supportEdge=true;list.push(edge);
     }
   }
 }
 for(const [a,b,r] of bodySegments){
   if(joints[a]&&joints[b])list.push(capsule('resident',V(...joints[a]),V(...joints[b]),r,prior(a),prior(b)));
 }
 if(joints.Head&&!joints.Nose)list.push(capsule('resident',V(...joints.Head),V(...joints.Head),.11,prior('Head'),prior('Head')));
 return list;
}
// These triangles belong only to the immutable authoring chart. Build
// once for all trim and bedding meshes. Consecutive batches preserve
// strict first-face tie resolution on shared material edges. A padded
// box supplies a lower distance bound, never a replacement projection.
let chart;
function bindingChart(){
 if(chart)return chart;
 const groups=[];
 for(let start=0;start<sheetFaces.length;start+=8){
   const box=new T.Box3(),faces=[];
   for(const ids of sheetFaces.slice(start,start+8)){
     const corners=ids.map(i=>rest[i]);
     for(const p of corners)box.expandByPoint(p);
     faces.push({ids,t:new T.Triangle(...corners)});
   }
   groups.push({box:box.expandByScalar(1e-10),faces});
 }
 return chart=groups;
}
// Binding after geometry packing preserves the actual authored stripes, piping,
// fringe, vertex colour controls and normals in both live and capture renderers.
export function bindFabric(mesh,pivot,base){
 const geo=mesh.geometry,a=geo.attributes.position,original=a.array.slice(),inv=new T.Matrix4(),tmp=V(),p=V(),tri=new T.Triangle(),bindings=[];
 mesh.updateWorldMatrix(true,false);
 const authored=new T.Matrix4().makeTranslation(...base).multiply(pivot.matrixWorld.clone().invert()).multiply(mesh.matrixWorld);
 const projection=bindingChart();
 const cache=new Map();
 for(let i=0;i<a.count;i++){
   p.fromBufferAttribute(a,i).applyMatrix4(authored);const key=p.x+','+p.y+','+p.z;
   if(cache.has(key)){bindings.push(cache.get(key));continue;}
   let best=Infinity,winner,nearest=V();
   for(const {box,faces} of projection){
     if(box.clampPoint(p,tmp).distanceToSquared(p)>best)continue;
     for(const {ids,t} of faces){
       t.closestPointToPoint(p,tmp);const d=tmp.distanceToSquared(p);
       if(d<best){best=d;winner=ids;nearest.copy(tmp);}
     }
   }
   const [A,B,D]=winner.map(n=>rest[n]);tri.set(A,B,D);const bary=tri.getBarycoord(nearest,V())||V(1,0,0);
   const right=B.clone().sub(A).normalize(),normal=tri.getNormal(V()),up=normal.clone().cross(right),off=p.clone().sub(nearest);
   const bind=[...winner,bary,off.dot(right),off.dot(up),off.dot(normal)];cache.set(key,bind);bindings.push(bind);
 }
 // Authoring-space UV per actual triangle vertex. This survives folds,
 // camera movement and the tessellated trim rather than choosing a nearby
 // node in world space (which could be on a different layer).
 const uv=new Float32Array(bindings.length*2);
 for(let i=0;i<bindings.length;i++){
   const [a,b,c,w]=bindings[i],ids=[a,b,c];
   uv[2*i]=ids.reduce((n,id,k)=>n+(id%COLS)/(COLS-1)*w.getComponent(k),0);
   uv[2*i+1]=ids.reduce((n,id,k)=>n+Math.floor(id/COLS)/(ROWS-1)*w.getComponent(k),0);
 }
 geo.userData.roomMaterialUV=uv;
 let last=null;
 return (points)=>{
   if(!points){if(last){a.array.set(original);a.needsUpdate=true;geo.computeVertexNormals();geo.computeBoundingSphere();last=null;}return;}
   mesh.updateWorldMatrix(true,false);inv.copy(mesh.matrixWorld).invert();
   const right=V(),normal=V(),up=V();
   for(let i=0;i<bindings.length;i++){
     const [ai,bi,ci,w,dx,dy,dz]=bindings[i],A=points[ai],B=points[bi],D=points[ci];
     right.subVectors(B,A).normalize();normal.crossVectors(right,tmp.subVectors(D,A)).normalize();up.crossVectors(normal,right);
     p.copy(A).multiplyScalar(w.x).addScaledVector(B,w.y).addScaledVector(D,w.z).addScaledVector(right,dx).addScaledVector(up,dy).addScaledVector(normal,dz).applyMatrix4(inv);
     a.setXYZ(i,p.x,p.y,p.z);
   }
   a.needsUpdate=true;geo.computeVertexNormals();geo.computeBoundingSphere();geo.computeBoundingBox();last=points;
 };
}
const quant=p=>p.flatMap(v=>v.toArray().map(n=>Math.round(1000*n)));
const vectors=a=>Array.from({length:N},(_,i)=>V(...a.slice(3*i,3*i+3)).multiplyScalar(.001));
export {H,quant,vectors};

// Keep the old millimetre grids for replay and target selection. Quantizing a
// previous sample made at 1/5760 s can change velocity by metres per second.
// Preserve both exact samples, constitutive memory and accepted substep in a
// compact little-endian checkpoint inside the existing 64 KiB receipt.
export function saveDynamics(m){
 const strain=m.relaxedStrain??[],bytes=new Uint8Array(8*(6*N+strain.length));
 const view=new DataView(bytes.buffer);
 let k=0;
 const write=v=>{view.setFloat64(k,v,true);k+=8;};
 for(const row of [m.p,m.prev])for(const p of row){write(p.x);write(p.y);write(p.z);}
 for(const v of strain)write(v);
 return {format:'f64le-v1',data:btoa(String.fromCharCode(...bytes)),stepSeconds:m.stepSeconds,
   refinement:m.refinement??0,refinementPhase:m.refinementPhase??0,...(m.interactiveRest?{interactiveRest:Array.from(m.interactiveRest)}:{})};
}
function restoreDynamics(m,d){
 const {relaxationFraction,tensileSoftening}=m.material.response;
 const n=relaxationFraction||tensileSoftening?m.faces.length*3:0;
 const raw=atob(d.data);
 if(d.format!=='f64le-v1'||raw.length!==8*(6*N+n))throw RangeError('Invalid quilt checkpoint');
 const view=new DataView(Uint8Array.from(raw,c=>c.charCodeAt(0)).buffer);
 let k=0;
 const read=()=>{const value=view.getFloat64(k,true);k+=8;return value;};
 for(const row of [m.p,m.prev])for(const p of row)p.set(read(),read(),read());
 if(n)m.relaxedStrain=Array.from({length:n},read);
 m.stepSeconds=d.stepSeconds;m.refinement=d.refinement;m.refinementPhase=d.refinementPhase;
 if(d.interactiveRest!==undefined){if(!Array.isArray(d.interactiveRest)||d.interactiveRest.length!==constraints(m).edges.size||!d.interactiveRest.every(v=>Number.isFinite(v)&&v>=0))throw RangeError('Invalid quilt interactive rest');m.interactiveRest=Float64Array.from(d.interactiveRest);}
}
function response(cloth){
 const m=cloth.mesh,i=cloth.integration;
 const resident=cloth.grip&&i?.accepted!==false?cloth.handles?.find(h=>h.owner===cloth.grip):null;
 return {material:m.material.name,thicknessM:m.material.thickness,densityKgM2:m.material.density,
   massKg:mass(m),peakAxialExtension:m.tension??0,estimatedSupportN:i?.accepted===false?0:m.contactEstimate?.forceN??0,
   handForceEstimateN:resident?.forceEstimateN??0,
   handSlipM:resident?.slipM??0,
   ...(i?.quality==='interactive-position'?m.interactiveEnergy:shellEnergy(cloth.shell,m.stepSeconds)),checked:!!i?.checked,
   ...(i?.quality==='interactive-position'?{quality:i.quality,fullWorkChecked:false}:{}),
   accepted:!!i&&i.accepted!==false,
   importWorkJ:cloth.placement?.energyChangeJ??0,importCorrectionM:cloth.placement?.maximumCorrectionM??0,
   unresolvedJ:i?.unresolvedJ??i?.gain??0,workBoundJ:i?.workBoundJ??0,
   netWorkResidualJ:i?.netWorkResidualJ??i?.gain??0,workToleranceJ:i?.workToleranceJ??0,
   substeps:i?.substeps??0,retries:i?.retries??0};
}

// No second solver in the viewer or an offline capture: replay the frame that
// the authoritative source renderer actually measured.
// Both clothing and detached sheets use the existing owner gesture path;
// an actual foreground quilt wins a centre-ray pick, a visible garment
// otherwise receives its usual small-hem search, then sheet edge tolerance.
export function ownerFabricInput(body,free,command,camera,scene){
 if(command.phase==='start'){
   if(free.input(command,camera,scene,0))return true;
   if(body.fabric(command,camera,scene.children.filter(obj=>obj!==body.root)))return true;
   return free.input(command,camera,scene);
 }
 return free.viewerHeld()?free.input(command,camera,scene):body.fabric(command,camera,scene.children.filter(obj=>obj!==body.root));
}
function visiblePick(command,camera,scene,radius,pivot){
 const meshes=[];
 scene.traverseVisible(o=>{
   if(!o.isMesh||!o.material||o.material.visible===false||o.material.transparent&&o.material.opacity<.05)return;
   if(o.isSkinnedMesh)o.boundingSphere=null;
   meshes.push(o);
 });
 const ray=new T.Raycaster();ray.near=camera.near;ray.far=camera.far;
 const px=2/Math.max(200,command.width||512),py=2/Math.max(200,command.height||512);
 const r=radius??(command.observer||command.pointerType==='touch'?4:2.5),pairs=[[0,0]];
 if(r)pairs.push([0,r],[r,0],[-r,0],[0,-r],[-r,r],[r,r],[-r,-r],[r,-r]);
 for(const [dx,dy] of pairs){
   ray.setFromCamera({x:command.x+dx*px,y:command.y+dy*py},camera);
   const hit=ray.intersectObjects(meshes,false)[0];if(!hit)continue;
   const o=hit.object,uvs=o.geometry.userData.roomMaterialUV,face=hit.face;
   if(!uvs||!face)continue;
   let ancestor=o;while(ancestor&&ancestor!==pivot)ancestor=ancestor.parent;
   if(!ancestor)continue;
   const pos=o.geometry.attributes.position,ids=[face.a,face.b,face.c];
   const points=ids.map(id=>V().fromBufferAttribute(pos,id).applyMatrix4(o.matrixWorld));
   const w=new T.Triangle(...points).getBarycoord(hit.point,V());if(!w)continue;
   const uv=[0,1].map(i=>clamp(ids.reduce((n,id,k)=>n+uvs[id*2+i]*w.getComponent(k),0)));
   return {uv,point:hit.point.clone()};
 }
}
export function quiltController(pivot,catalog,items,sleepConfig={}){
 const island=new PhysicalIslandSleep(sleepConfig);let restoreSleep=null;
 pivot.userData.roomFabric=true;
 let previousJoints,previousPads,restOrigin=initialSheet(),current=null,viewerOnly=false,viewer=null,reportedAwake=false;
 let previousStamp;
 let contactDiagnostic=null;
 // One count per completed outer H interval. Retries, speculative
 // subdivisions, presentation and receipt delivery have separate clocks.
 const emptyClock=()=>({attemptedSteps:0,acceptedSteps:0,acceptedAt:null});
 let materialClock=emptyClock();
 let reached=false,cloth=null,bindings=null,lastClock=null,carry=0,seq=0,lastPacket=null,lastReportAt=-Infinity,lastCmd='',attempt=false,outcome='',gripHand=null,resting=0,signature='',lastMarker='',changed=false;
 const material=uv=>[clamp(uv[0]),clamp(uv[1])];
 function bind(){if(!bindings){bindings=[];pivot.traverse(m=>{if(m.isMesh)bindings.push(bindFabric(m,pivot,catalog.quilt.center));});}}
 function apply(points){bind();for(const update of bindings)update(points);}
 function initialize(state){
   if(cloth)return;
   const saved=state.quiltSurface,held=state.fabricHold;
   materialClock={...emptyClock(),...saved?.materialClock};
   if(saved){cloth=new Sheet(vectors(saved.positions),vectors(saved.previous),PRESETS.quilt,null,saved.dynamics);seq=saved.seq||0;
     // A pristine authored sheet can be serialized before its first
     // static placement. Do not turn its initial bed overlap into an
     // impulse or reposition a previously accepted or moving sheet.
     if(saved.dynamics&&!saved.mechanics?.accepted&&materialClock.acceptedSteps===0&&!saved.grip&&!held&&
         !cloth.mesh.relaxedStrain?.some(x=>x!==0)&&
         cloth.mesh.referenceP.every((p,i)=>p.equals(cloth.p[i])&&p.equals(cloth.prev[i])))
       cloth.needsPlacement=true;
     restoreSleep=saved.settled&&saved.mechanics?.accepted&&saved.mechanics?.checked&&!saved.grip&&saved.dynamics&&
       saved.sleepState?.checkpoint?.seq===saved.seq&&saved.sleepState?.checkpoint?.acceptedSteps===materialClock.acceptedSteps?saved.sleepState:null;
     if(restoreSleep)cloth.retainedSleep={contacts:saved.contacts,mechanics:saved.mechanics};

   }
   else {
     const authored=initialSheet(),at=items.get('quilt').pivot,base=catalog.quilt.center;
     cloth=new Sheet(authored.map(v=>v.sub(V(...base)).applyQuaternion(at.quaternion).add(at.position)));
   }
   // A saved grip is only a candidate. Its material point must be in
   // opposing contact again before any constraint can exert force.
   if(saved?.grip&&held&&saved.grip.hand===held.hand&&saved.grip.uv.every((v,k)=>v===held.uv[k]))
     gripHand=held.hand;
 }
 function packet(id,revision,hand,{joints,physicalFrame,pads}){
   const arms={};for(const [side,suffix] of [['left','L'],['right','R']]){
     const shoulder=joints?.['UpperArm'+suffix],elbow=joints?.['Forearm'+suffix],wrist=joints?.['Hand'+suffix];
     if(shoulder&&elbow&&wrist)arms[side]={shoulder,elbow,wrist};
   }
   const row={cols:COLS,rows:ROWS,positions:quant(cloth.p),previous:quant(cloth.prev),grip:cloth.grip?{uv:cloth.grip.uv,hand:gripHand}:null,
     dynamics:saveDynamics(cloth.mesh),mechanics:response(cloth),materialClock:{...materialClock},
     ...(cloth.grip&&{gripOffset:cloth.grip.offset.toArray(),
       support:{...pads?.[gripHand],point:cloth.at(cloth.grip.uv).toArray()}}),
     contacts:Object.fromEntries(Object.entries(cloth.contacts).map(([k,ns])=>[k,ns.size])),
     operationId:id||'',revision,seq:++seq,hand:hand?.toArray()||null,
     outcome:cloth.integration?.accepted===false&&(cloth.grip||current.state.fabricOperation)?'integration-rejected':outcome,
     physicalEpoch:current.state.physicalEpoch,physicalFrame,
     viewerHolding:!!viewer,settled:!viewer&&!cloth.grip&&island.sleeping,
     ...(island.certificate()?{sleepState:{...island.certificate(),checkpoint:{seq,acceptedSteps:materialClock.acceptedSteps}}}:{}),
     ...(contactDiagnostic?{contactDiagnostic}: {}),armGeometry:arms};
   if(row.sleepState&&new TextEncoder().encode(JSON.stringify(row)).length>=65536)delete row.sleepState;
   return row;
 }
 return {
 get sheet(){return cloth;},
 // Draw a verified private result through the same authored quilt binding.
 // This never publishes a physical interval, increments seq, or ages a grip.
 drawCapture(points){apply(points);},
 // Offline diagnostic only. Load persisted Float64 endpoints without
 // integrating a new interval or taking over an incomplete live grip.
 initCapture(state){
   if(cloth||!state.quiltSurface?.dynamics||state.quiltSurface.grip||state.quiltSurface.viewerHolding)
     throw RangeError('Requires a private, unheld durable quilt');
   initialize(state);apply(cloth.p);
 },
 checkpoint(mesh){
   // The ordinary owner receipt is intentionally smaller. Migration also
   // needs the sub-interval accumulator, exact contact sweep, rest detector
   // and grip provenance, including a pending, unacknowledged receipt.
   const sheet=cloth&&{mesh:mesh(cloth.mesh),grip:cloth.grip,viewerGrip:cloth.viewerGrip,
     contacts:cloth.contacts,contactNodes:cloth.contactNodes,needsPlacement:cloth.needsPlacement,
     integration:cloth.integration,capsuleContact:cloth.capsuleContact,selfReport:cloth.selfReport,retainedSleep:cloth.retainedSleep,
     placement:cloth.placement,handles:cloth.handles?.map(({owner,...h})=>({...h,owner:owner===cloth.grip?'grip':'viewerGrip'}))};
   return {sheet,previousJoints,previousPads,restOrigin,viewerOnly,viewer,reportedAwake,previousStamp,
     contactDiagnostic,materialClock,reached,lastClock,carry,seq,lastPacket,
     lastReportAt:Number.isFinite(lastReportAt)?lastReportAt:null,lastCmd,attempt,outcome,gripHand,
     resting,signature,lastMarker,changed,authority:current?.authority,sleepState:island.checkpoint()};
 },
 restoreCheckpoint(row,state,installMesh,shift){
   if(!row.sheet){
     // The non-native preview draws the persisted display sample only.
     // Never create an authoritative sheet or a physical receipt for it.
     this.invalidate();current={state,authority:false};lastMarker=row.lastMarker;
     if(state.quiltSurface)apply(vectors(state.quiltSurface.positions));
     return;
   }
   const {mesh,...history}=row.sheet,next=new Sheet();
   installMesh(next.mesh,mesh);
   Object.assign(next,history);
   for(const h of next.handles??[])h.owner=next[h.owner];
   if(!Number.isSafeInteger(row.seq)||row.materialClock.acceptedSteps>row.materialClock.attemptedSteps||
     row.restOrigin.length!==N||!row.restOrigin.every(p=>p?.isVector3))throw RangeError('Invalid quilt history');
   ({previousJoints,previousPads,restOrigin,viewerOnly,viewer,reportedAwake,previousStamp,
     contactDiagnostic,materialClock,reached,lastClock,carry,seq,lastPacket,lastCmd,attempt,outcome,
     gripHand,resting,signature,lastMarker,changed}=row);
   lastReportAt=row.lastReportAt===null?-Infinity:row.lastReportAt+shift;
   if(previousStamp)previousStamp.wall+=shift;
   if(lastClock!=null)lastClock+=shift;
   current={state,authority:row.authority};
   cloth=next;island.invalidate();if(row.sleepState)island.restoreCheckpoint(row.sleepState);apply(cloth.p);
 },
 get materialClock(){return {...materialClock};},
 get sequence(){return seq;},
 presentation(){return cloth&&current?{revision:current.state.roomRevision,seq,operationId:current.state.actionId||'',positions:quant(cloth.p),materialClock:{...materialClock}}:null;},
 invalidate(){
   // Never carry a journal, grip, or unsent receipt across a superseded world.
   cloth=viewer=gripHand=previousStamp=previousJoints=previousPads=current=lastPacket=null;
   contactDiagnostic=lastClock=null;lastMarker=lastCmd=signature=outcome='';
   viewerOnly=attempt=reached=changed=reportedAwake=false;
   seq=carry=resting=0;island.invalidate();restoreSleep=null;lastReportAt=-Infinity;materialClock=emptyClock();
 },
 viewerHeld(){return !!viewer;},
 viewerActive(){return viewerOnly&&(!!viewer||!island.sleeping);},
 input(command,camera,scene,radius){
   const {id,phase,x,y}=command||{};
   if(id==null||viewer&&viewer.id!==id)return false;
   if(phase==='end'||phase==='cancel'){
     if(!viewer)return false;
     viewer=null;cloth.viewerGrip=null;island.reset('released viewer grip');resting=0;return true;
   }
   if(!current||!camera||!Number.isFinite(x)||!Number.isFinite(y))return false;
   if(phase==='start'){
     if(viewer)return false;
     bind();const hit=visiblePick(command,camera,scene,radius,pivot);if(!hit)return false;
     initialize(current.state);
     const ray=new T.Raycaster();ray.setFromCamera({x,y},camera);
     const plane=new T.Plane().setFromNormalAndCoplanarPoint(camera.getWorldDirection(V()),hit.point);
     const origin=ray.ray.intersectPlane(plane,V());if(!origin)return false;
     const w=weights(hit.uv),spot=blend(cloth.p,w);
     viewer={id,plane,origin,spot};
     cloth.viewerGrip={uv:hit.uv,w,goal:spot.clone()};
     viewerOnly=!current.authority;island.reset('viewer grip');resting=0;return true;
   }
   if(phase!=='move'||!viewer)return false;
   const ray=new T.Raycaster();ray.setFromCamera({x,y},camera);
   const target=ray.ray.intersectPlane(viewer.plane,V());if(!target)return false;
   cloth.viewerGrip.goal.copy(viewer.spot).add(target.sub(viewer.origin));island.reset('moving viewer grip');resting=0;
   return true;
 },
 update(...args){return immediate(this.updateSteps(...args));},
 *updateSteps(state,rig,authority,wall=performance.now()/1000,advance=stepCloth,presentBoundary){
   current={state,authority};
   const saved=state.quiltSurface,cmd=state.fabricOperation,held=state.fabricHold;
   if(!authority&&!this.viewerActive()){
     previousStamp=previousJoints=previousPads=null;lastClock=null;carry=0;changed=false;
     const mark=saved&&[saved.revision,saved.seq,saved.operationId,saved.materialClock?.acceptedSteps].join(':');
     if((mark||lastMarker)&&mark!==lastMarker){lastMarker=mark;cloth=null;previousJoints=previousPads=null;island.invalidate();restoreSleep=null;resting=0;viewerOnly=false;apply(saved?vectors(saved.positions):null);}
     return;
   }
   if(cloth&&saved?.seq>seq){
     // Another source accepted a newer checkpoint. Its two position
     // samples and material memory supersede the entire local trial.
     cloth=viewer=gripHand=previousStamp=null;
     viewerOnly=attempt=reached=changed=false;contactDiagnostic=null;outcome='';
     lastClock=null;carry=0;island.invalidate();restoreSleep=null;lastReportAt=-Infinity;
     initialize(state);apply(cloth.p);
   }
   if(lastPacket&&(lastPacket.revision!==state.roomRevision||
       lastPacket.physicalEpoch!==state.physicalEpoch||lastPacket.operationId!==(state.actionId||'')))changed=false;
   if(!cloth){
     initialize(state);
     apply(cloth.p);
   }
   const stamp=poseStamp(state,wall,authority),reset=sweepBreak(previousStamp,stamp);
   if(reset){
     previousJoints=previousPads=null;
     if(reset!=='clock-gap'){island.reset(reset);resting=0;}
     if(cloth.grip)delete cloth.grip.lastGoal;
   }
   const id=state.actionId||'',progress=state.progress||0,action=cmd?.action,point=cmd?.uv||held?.uv;
   if(lastCmd!==id){attempt=false;reached=false;outcome='';contactDiagnostic=null;lastCmd=id;}
   const pose=rig?.()||{},side=cmd?.hand||held?.hand||gripHand||'right';
   const suppliedT=cmd?.approachSeconds?clamp((progress*cmd.duration-cmd.approachSeconds)/(cmd.duration-cmd.approachSeconds)):progress;
   const read=pair=>padReading(pair,!!(pose.physicalFrame||state.silk));
   const fingers=read(pose.pads?.[side]),measured=pose.hands?.[side],hand=fingers?.at??(measured?V(...measured):null);
   const half=cloth.material.thickness/2;
   const lose=()=>{
     outcome='lost-contact';attempt=true;cloth.grip=null;gripHand=null;
   };
   if(gripHand&&!cloth.grip){
     if(!held||!fingers||!cloth.grab(held.uv,hand,fingers))lose();
   }
   if(cloth.grip&&(side!==gripHand||!fingers||reset&&!pinchDepth(fingers,cloth.at(cloth.grip.uv),half)))lose();
   const contact=(uv)=>{
     const m=cloth.at(uv), planned=cmd?.start?V(...cmd.start):null;
     const mm=(a,b)=>Math.round(a.distanceTo(b)*10000)/10;
     const row={uv:[...uv],hand:side,progress:suppliedT,target:m.toArray(),
       ...(planned?{plannedTarget:planned.toArray(),targetDriftMm:mm(m,planned)}:{}),
       padMeasurement:!!fingers};
     if(hand){row.actualHand=hand.toArray();row.handToClothMm=mm(hand,m);}
     const suffix=side==='left'?'L':'R',j=pose.joints||{};
     const shoulder=j['UpperArm'+suffix],elbow=j['Forearm'+suffix],wrist=j['Hand'+suffix];
     if(shoulder&&elbow&&wrist){
       const a=V(...shoulder),b=V(...elbow),c=V(...wrist);
       row.shoulder=shoulder;row.elbow=elbow;row.wrist=wrist;
       row.shoulderToClothMm=mm(a,m);
       if(hand)row.measuredArmPathMm=mm(a,b)+mm(b,c)+mm(c,hand);
     }
     let reason='no-hand-measurement',ok=false;
     if(hand){
       if(fingers){
         const t=fingers.a,i=fingers.b,ray=new T.Line3(t,i);
         const separation=t.distanceTo(i),gap=ray.closestPointToPoint(m,true,V()).distanceTo(m);
         row.thumb=t.toArray();row.index=i.toArray();
         row.thumbRadiusMm=fingers.thumbRadius*1000;row.indexRadiusMm=fingers.indexRadius*1000;
         row.padSeparationMm=Math.round(separation*10000)/10;
         row.padToClothMm=Math.round(gap*10000)/10;
         if(!(separation>0&&separation<2*(fingers.radius+half)))reason='pads-not-opposed';
         else if(!pinchDepth(fingers,m,half))reason='cloth-outside-opposing-pads';
         else if(armBarrier(j,side,m,shapes))reason='arm-obstructed';
         else {ok=cloth.grab(material(uv),hand,fingers);reason=ok?'contact-established':'hand-outside-cloth-grip';}
       }
     }
     row.contactTest=reason;
     const score=r=>r.padToClothMm??r.handToClothMm??Infinity,earlier=contactDiagnostic?.closest;
     contactDiagnostic={attempts:(contactDiagnostic?.attempts||0)+1,last:row,closest:!earlier||score(row)<score(earlier)?row:earlier};
     return ok;
   };
   // Wake against the actual body and pad sweep, including limbs on a
   // seated, extended or differently scaled rig. A pelvis radius would
   // miss contact outside it and misses between distant endpoints.
   const body=collisionShapes({}, {},pose.joints,null,previousJoints);
   body.push(...fingerCapsules(pose.pads,previousPads));
   const bounds=islandBounds([cloth.mesh]);
   const clothing=!pose.textileSurfaces&&pose.garmentSurface?garmentSurface(pose.garmentSurface):null;
   const nearby=body.some(shape=>shape.bounds.intersectsBox(bounds))||!!clothing?.bounds.intersectsBox(bounds);
   const poses={};for(const [k,item] of items){if(!softBed(k))continue;
     const p=item.pivot;poses[k]=[...p.position.toArray(),p.rotation.y];}
   const shapes=collisionShapes(catalog,poses,{},items).concat(body);
   if(clothing?.samples)shapes.push(clothing);
   const worn=pose.textileSurfaces?.();
   const coupling=!!worn?.meshes?.some(m=>sweptBounds(m).intersectsBox(bounds));
   island.environment(bounds,shapes,describeCollider,[cloth.mesh.revision,cloth.material.name]);
   const active=!!(cmd||held||cloth.grip||viewer||cloth.viewerGrip||
     nearby&&(state.fitMotion||state.fabric)||coupling||advance.wake?.(cloth.mesh));
   if(active){island.reset('active physical dependency');restoreSleep=null;}
   if(restoreSleep){if(active||!island.restore(restoreSleep))cloth.retainedSleep=null;restoreSleep=null;}
   const needs=active||!island.sleeping;
   const replay=recoveryInterval(previousStamp,stamp);
   if(replay!==null)carry=replay;
   else if(lastClock!==null)carry+=clamp(wall-lastClock,0,CATCH_UP);
   else if(state.textiles)carry=H;
   lastClock=wall;
   if(!needs){
     // No material motion, but the next observed movement still starts
     // here rather than at the pose from the last awake frame.
     previousStamp=stamp;previousJoints=pose.joints&&structuredClone(pose.joints);
     previousPads=pose.pads&&structuredClone(pose.pads);
     carry=0;return;
   }
   if(!action&&cloth.grip&&!held){
     cloth.grip=null;gripHand=null;outcome='';
   }
   const count=Math.floor(carry/H),simulated=count>0;
   let prior=read(previousPads?.[side])??fingers,batch=null;
   // Only predeclare intervals whose complete contact inputs are already
   // known. Grips, commands, placement and viewer inputs can depend on
   // the previous solve. The workshop may further shorten this interval.
   if(authority&&count>1&&!cmd&&!held&&!cloth.grip&&!cloth.viewerGrip&&!viewer&&!cloth.needsPlacement&&advance.batch){
     const plan=Array.from({length:count},(_,i)=>({shapes:interpolateCapsules(shapes,i/count,(i+1)/count),handles:[],options:{dt:H,sweepBreak:reset}}));
     batch=yield* resultOf(advance.batch([cloth.mesh],plan,[],{...materialClock}));
   }
   let checkpointSafe=true;
   for(let step=0;step<count;step++){
     // Each grip advances on the same interval as its fingers. Never
     // pull an entire render frame on the first fixed substep.
     const final=step+1===count;
     const before=cloth.grip&&{...cloth.grip},beforeSide=gripHand;
     const priorAttempt=attempt,priorOutcome=outcome;
     const pads=final?fingers:read(interpolatePose(previousPads?.[side],pose.pads?.[side],(step+1)/count));
     if(cloth.grip){
       const at=cloth.at(cloth.grip.uv);
       const depth=pinchDepth(prior,at,half);
       const opening=action==='release_fabric'||action==='carry_fabric'&&suppliedT>=.85;
       if(opening&&openedPinch(prior,pads,at,half,cloth.grip.gap)){
         cloth.grip=null;gripHand=null;attempt=true;
         outcome=action==='release_fabric'?'released':reached?'carried':'out-of-reach';
       }else if(!depth||!pads||pads.gap>=2*(pads.radius+half)||armBarrier(pose.joints,side,pads.at,shapes))lose();
       else{
         const indent=Math.min(2*depth,2*(pads.radius+half)-pads.gap);
         cloth.grip.capacityN=2*cloth.material.response.staticFriction*180*indent;
       }
     }
     const sampleBefore=island.before([cloth.mesh]);
     try{
       if(batch&&(viewer||cloth.grip||cloth.viewerGrip)){batch.reject();batch=null;}
       if(batch){
         const report=batch.apply(step,{meshes:[cloth.mesh],shapes:interpolateCapsules(shapes,step/count,(step+1)/count),seams:[],handles:[],options:{dt:H,sweepBreak:reset}});
         if(report){cloth.handles=[];cloth.finish(report);}
         else{if(batch.finalize)yield {kind:'textile-session',promise:batch.finalize({...materialClock})};batch=null;yield* cloth.stepSteps(interpolateCapsules(shapes,step/count,(step+1)/count),pads?.at,advance,{sweepBreak:reset});}
       }else yield* cloth.stepSteps(interpolateCapsules(shapes,step/count,(step+1)/count),pads?.at,advance,{sweepBreak:reset});
     }catch(error){
       // The integration transaction has restored geometry, velocity
       // and strain. Keep the renderer live and report the failure.
       if(!(error instanceof RangeError&&error.detail))throw error;
       cloth.finish({accepted:false,...error.detail});
     }
     materialClock.attemptedSteps++;
     if(cloth.integration?.accepted===false){
       advance.quiltBoundary?.(materialClock);
       previousStamp=previousJoints=previousPads=null;
       // This substep did not establish, release or slip any grip. Restore
       // the last accepted constraint, then remeasure before the next solve.
       cloth.grip=before;gripHand=beforeSide;
       // Publish this failure without consuming a future grasp attempt.
       // A later accepted interval must establish its own contact.
       attempt=priorAttempt;outcome=priorOutcome;
       island.reset('integration rejected');resting=0;break;
     }
     materialClock.acceptedSteps++;
     // Renderer and receiver run on the same host. Retain the completion
     // time through batching, retries, restarts and rejected trials.
     materialClock.acceptedAt=Date.now()/1000;
     advance.quiltBoundary?.(materialClock);
     if(cloth.grip&&!pinchDepth(pads,cloth.at(cloth.grip.uv),half))lose();
     prior=pads;
     // Evaluate capture against the accepted *current* geometry. A
     // target which moved during the approach cannot be grabbed in air.
     if(final&&outcome!=='lost-contact'){
       if(action==='carry_fabric'){
         if(!attempt&&!cloth.grip&&suppliedT>.16&&suppliedT<.8&&contact(point)){gripHand=side;attempt=true;}
         if(cloth.grip&&hand&&hand.distanceTo(V(...cmd.goal))<.07&&cloth.at(point).distanceTo(V(...cmd.goal))<.09)reached=true;
         if(suppliedT>=.88&&!cloth.grip&&!attempt){outcome='missed';attempt=true;}
       }else if(action==='grasp_fabric'&&suppliedT>=.65&&!attempt){
         if(contact(point)){gripHand=side;outcome='held';attempt=true;}
         else if(progress>=.99){outcome='missed';attempt=true;}
       }else if(action==='move_fabric'&&progress>=.99){
         outcome=cloth.grip&&hand&&hand.distanceTo(V(...cmd.goal))<.07&&cloth.at(point).distanceTo(V(...cmd.goal))<.09?'moved':'out-of-reach';
         attempt=true;
       }
     }
     const reading=response(cloth);
     island.observe(sampleBefore,[cloth.mesh],{dt:H,active:active||!!cloth.grip,
       supported:cloth.contactNodes.size>0&&supportedIsland([cloth.mesh],[],[],()=>Object.keys(cloth.contacts))&&!cloth.selfReport?.uncertain&&!cloth.capsuleContact?.uncertain,
       report:cloth.integration,kineticSpeed:Math.sqrt(2*reading.kineticJ/reading.massKg),
       energy:{storedJ:reading.membraneJ+reading.bendingJ+reading.gravityJ,massKg:reading.massKg}});
     resting=island.sleeping?REST_STEPS:0;
     if(cloth.rigReaction){checkpointSafe=false;island.reset('coupled reaction');resting=0;}
     if(presentBoundary&&!final){
       apply(cloth.p);
       // Persist the complete accepted contacting room set, not an
       // uncommitted trial or only one side of a wardrobe reaction.
       const joined=advance.checkpoint?.();if(joined?.safe===false)checkpointSafe=false;
       const checkpoint=authority&&checkpointSafe?{quilt:packet(id,state.roomRevision,hand,pose),...joined?.workshop?{workshop:joined.workshop}:{}}:null;
       yield {kind:'accepted-material',checkpoint,quilt:{revision:state.roomRevision,seq,operationId:id,positions:quant(cloth.p),materialClock:{...materialClock}}};
     }
   }
   if(batch?.finalize)yield {kind:'textile-session',promise:batch.finalize({...materialClock})};
   carry-=count*H;
   if(simulated&&cloth.integration?.accepted!==false){
     previousStamp=stamp;
     previousJoints=pose.joints&&structuredClone(pose.joints);
     previousPads=pose.pads&&structuredClone(pose.pads);
   }
   if(simulated){
     apply(cloth.p);
     const awake=!!viewer||!!cloth.grip||!island.sleeping;
     const verdictChanged=lastPacket?.mechanics.accepted!==(cloth.integration.accepted!==false);
     if(authority&&(replay!==null||wall-lastReportAt>=.18||verdictChanged||attempt&&outcome!==lastPacket?.outcome||!!viewer!==!!lastPacket?.viewerHolding||awake!==reportedAwake)){
       lastPacket=packet(id,state.roomRevision,hand,pose);lastReportAt=wall;changed=true;reportedAwake=awake;
     }
   }
 },
 pending(){return changed?lastPacket:null;},
 acknowledge(seq){if(seq===lastPacket?.seq)changed=false;},
 read(){if(!changed||!lastPacket)return null;changed=false;return lastPacket;},
 awake(){return !cloth||!!cloth.grip||!!viewer||!island.sleeping;},
 sleepStatus(){return {sleeping:island.sleeping,quietSeconds:island.elapsed,reason:island.reason,measurement:island.measurement??null};},
 state(){return cloth;}
 };
}

export function observerCutaway(roomRoot,body,camera,paint){
  // This affects the owner lens alone. Never change the resident's pose,
  // collision world, mirror configuration, or camera/eye capture. Only
  // directly obstructing geometry between this camera and the resident
  // is suppressed, and all visibility flags are restored immediately.
  roomRoot.updateWorldMatrix(true,true);body.root.updateWorldMatrix(true,true);
  camera.updateWorldMatrix(true,false);
  const head=body.eyes.getWorldPosition(new T.Vector3()),base=body.root.getWorldPosition(new T.Vector3());
  const points=[head,head.clone().lerp(base,.35),head.clone().lerp(base,.65)];
  const origin=camera.getWorldPosition(new T.Vector3()),meshes=[];
  roomRoot.traverseVisible(o=>{
    if(!o.isMesh)return;
    const mats=Array.isArray(o.material)?o.material:[o.material];
    if(mats.every(m=>!m||m.visible===false||m.transparent&&m.opacity<.3))return;
    meshes.push(o);
  });
  const hidden=new Set(),ray=new T.Raycaster();
  function assembly(mesh){
    for(let p=mesh;p&&p!==roomRoot;p=p.parent)
      if(p.userData.observerStructure||p.userData.roomObject)return p;
    return mesh;
  }
  for(const p of points){
    const clip=p.clone().project(camera);
    if(Math.abs(clip.x)>1.1||Math.abs(clip.y)>1.1||clip.z< -1||clip.z>1)continue;
    const direction=p.clone().sub(origin),distance=direction.length();
    if(distance<=camera.near+.04)continue;
    ray.set(origin,direction.normalize());
    ray.near=camera.near;ray.far=distance-.035;
    for(const hit of ray.intersectObjects(meshes,false)){
      const o=assembly(hit.object);
      // Clothing/bedding is the physical content the owner is manipulating.
      if(!o.userData.roomFabric)hidden.add(o);
    }
  }
  // Do not restore originally hidden parts or change shared materials.
  const changed=[...hidden].filter(o=>o.visible);
  for(const o of changed)o.visible=false;
  try{return paint()}finally{for(const o of changed)o.visible=true}
}
