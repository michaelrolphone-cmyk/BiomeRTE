// Physical still and keyframe refinement. This module belongs to the private
// studio, after restorePhysical readback. No live driver, clock or commit.
import {Box3,Vector3} from 'three';
import {constraints,stepCloth,binding,placementSeams} from './textile_physics.js';
import {shellEnergy,beginShell,solveShell,implicitContactMetric} from './textile_shell.js';
import {materialAttachmentPoint} from './textile_attachment_geometry.js';
import {PRESETS,resolveMaterial} from './textile_presets.js';
import {posedBodySurface,kinematicSurfaceProjector} from './textile_kinematic_surface.js';
import {softContacts,kinematicSurfaceContacts,kinematicTriangleQuery,projectCapsules,exportContactOrder,importContactOrder} from './textile_contact.js';
import {handContact,comparisonHandles,worldSurfaces} from './wardrobe_textiles.js';
import {capsule,H,padReading,pinchDepth} from './room_fabric.js';
import {toolShapes} from './textile_shop.js';
import {surfaceTriangles} from './pattern-sections.js';
import {auditOutfit} from './outfit-audit.js';
import {trialDense} from './adaptive_garment.js';
export {bindCaptureRig} from './garments.js';

const requireCapture=(ok,message)=>{if(!ok)throw RangeError(message);};
const vector=(...a)=>new Vector3(...a);
const finitePoint=p=>p?.isVector3&&Number.isFinite(p.x+p.y+p.z);
const copy=points=>points.map(v=>v.clone());

// Refit the full external skin, including areas outside the current cloth
// bounds. The existing builder checks the visible primitive owners, offsets,
// counts and index identities before reusing its topology. Never reuse pose.
const skins=new WeakMap();
function skinAt(sim,matrix){
  const previous=skins.get(sim);
  // A BufferAttribute can be edited in place. Object identity alone
  // cannot certify that the previous tree still has the same leaves.
  const intact=previous?.local.skinTopology.every(({ix},i)=>
    ix.length===previous.indices[i].length&&ix.every((v,j)=>v===previous.indices[i][j]));
  const local=posedBodySurface(sim,[],PRESETS.wardrobe,null,intact?previous.local:null);
  requireCapture(local.faces.length&&local.p.every(finitePoint),'Missing posed skin');
  const reuse=local===previous?.local;
  const world=reuse?previous.world:{id:local.id,material:local.material,kinematicSurface:true,
    fixedSweptGeometry:true,faces:local.faces,p:copy(local.p)};
  for(let i=0;i<world.p.length;i++)world.p[i].copy(local.p[i]).applyMatrix4(matrix);
  // Collision is against the captured articulation, not a second traversal
  // of the resident's already accepted movement.
  world.prev=world.p;world.sweepRevision={};
  const indices=reuse?previous.indices:local.skinTopology.map(({ix})=>ix.slice());
  skins.set(sim,{local,world,indices});
  return {local,world,reuse};
}

function authored(a){
  const m=a.dense??a.m;
  if(a.binding){
    // The drawing binding's workspace and committed fine history are
    // different objects. Verify both kinematic endpoints, then take the
    // fine article's own q field, rest charts, creases and welded seams.
    const trial=trialDense(a);
    requireCapture(m!==a.m&&trial.p.length===m.p.length&&m.stepSeconds===a.m.stepSeconds&&
      trial.p.every((v,i)=>v.equals(m.p[i])&&trial.prev[i].equals(m.prev[i])),
      'Adaptive material endpoints disagree');
    if(trial.relaxedStrain||a.m.relaxedStrain)
      requireCapture(m.relaxedStrain?.length===3*m.faces.length,'Missing authored strain history');
  }else requireCapture(m===a.m,'Missing fine material mapping');
  return m;
}

function privateShell(source,matrix){
  requireCapture(!source.rejection&&source.faces.length&&source.p.length===source.prev.length&&
    source.p.every(finitePoint)&&source.prev.every(finitePoint),'Invalid accepted shell '+source.id);
  requireCapture(source.stepSeconds===undefined?source.p.every((p,i)=>p.equals(source.prev[i])):
    Number.isFinite(source.stepSeconds)&&source.stepSeconds>0,'Unknown material interval '+source.id);
  const native=constraints(source);
  const q=source.relaxedStrain;
  requireCapture(!q||q.length===source.faces.length*3&&q.every(Number.isFinite),'Invalid fine history '+source.id);
  const detached={...source,relaxedStrain:q?.slice(),contactNodes:structuredClone(source.contactNodes??{}),
    contacts:structuredClone(source.contacts??{}),contactEstimate:structuredClone(source.contactEstimate)};
  // worldSurfaces supplies exactly the native rest metric, chart scaling
  // and mass convention, using a temporary article with no owner callback.
  const m=matrix?worldSurfaces([{m:detached,inv:native.inv}],matrix,0,()=>false,true).meshes[0]:
    {...detached,p:copy(source.p),prev:copy(source.prev)};
  if(!matrix)constraints(m).inv=native.inv.slice();
  importContactOrder(m,constraints,exportContactOrder(source));
  return m;
}

// Convert the actual material-point descriptor, including a bound trim's
// normal detail in metres. Tangent coefficients are dimensionless.
function scaledPoint(p,scale){
  if(!p.binding?.samples)return p;
  return {...p,binding:{...p.binding,samples:p.binding.samples.map(r=>({
    ...r,detail:[r.detail[0],r.detail[1],r.detail[2]*scale]}))}};
}
function garmentLoads(sim,articles,matrix,shapes,seams,handles){
  const scale=matrix.getMaxScaleOnAxis(),groups=[...new Set(articles.map(a=>a.group))];
  const local=[],probes=[],c=sim.contact15;
  if(c){
    const holds={...c.holds};
    handContact({...c,holds},groups,probes,local,true);
    for(const hit of [c.pointer?.hit,...Object.values(c.holds??{})]){
      if(!hit)continue;
      const group=groups.find(g=>g.id===hit.id);
      requireCapture(group&&hit.patch.some(p=>p.weight>0)&&
        hit.patch.every(p=>!p.weight||group.lookup[p.i/3]),'Missing material grip');
    }
    requireCapture(!c.pointer?.hit||finitePoint(c.pointer.cursor),'Missing pointer target');
    for(const [side,hit] of Object.entries(c.holds??{}))if(hit){
      const hand=c.hands?.[side];
      requireCapture(holds[side]&&finitePoint(hand?.probes?.[hit.probe]?.p??hand?.pinch),'Unsupported pinch');
    }
  }
  for(const a of articles)if(a.m.anchored&&a.support){
    // The live physical pass temporarily sets the actor transform to
    // identity. The restored rig already has world-space joint matrices.
    const key=a.slot==='top'?'Chest':'Pelvis',joint=sim.joints?.[key];
    requireCapture(joint?.matrixWorld,'Missing capture support joint');
    const matrixWorld=matrix.clone().invert().multiply(joint.matrixWorld);
    comparisonHandles({...a},{[key]:{matrixWorld}},local);
  }
  // Native fingertip spheres alias both segment endpoints.
  for(const {id,segment:{a,b,r}} of probes)
    shapes.push(capsule(id,a.clone().applyMatrix4(matrix),b.clone().applyMatrix4(matrix),r*scale));
  for(const h of local)handles.push({...scaledPoint(h,scale),goal:h.goal.clone().applyMatrix4(matrix),slack:(h.slack??0)*scale});
  const links=new Set();
  for(const a of articles){
    for(const link of (a.dense??a.m).links??a.links??a.group?.links??[])links.add(link);
    for(const link of a.group?.acceptedClosure?.links??a.group?.fasteners??[])links.add(link);
  }
  for(const h of links)seams.push({...h,a:scaledPoint(h.a,scale),b:scaledPoint(h.b,scale),slack:(h.slack??0)*scale});
}

function roomLoads(sheet,shop,shapes,seams,handles){
  // A four-node bedding grip cannot be replaced with a UV triangle. Keep
  // its final target fixed, without replaying the previous hand stroke.
  for(const grip of [sheet?.grip,sheet?.viewerGrip])if(grip){
    const h=sheet.handles?.find(h=>h.owner===grip);
    const goal=h?.goal??grip.lastGoal??grip.goal;
    requireCapture(goal&&grip.w?.length,'Missing accepted quilt attachment');
    handles.push({id:sheet.mesh.id,goal,binding:{f:grip.w.map(x=>x[0]),w:grip.w.map(x=>x[1])},
      capacityN:h?.capacityN??grip.capacityN});
  }
  if(!shop)return;
  for(const t of shop.tools)shapes.push(...toolShapes(t));
  for(const seam of shop.seams)seams.push({...seam});
  if(shop.viewer&&!shop.tool(shop.viewer.id))handles.push({...shop.viewer,origin:undefined});
  for(const m of shop.meshes)if(m.anchor&&m.fit?.anchoring!==false){
    handles.push({id:m.id,uv:m.anchor.uv,goal:shop.anchorGoals?.get(m.anchor)});
  }
  for(const [side,hold] of Object.entries(shop.holds)){
    if(shop.tool(hold.id))continue;
    const material=resolveMaterial(shop.piece(hold.id).material);
    const pads=padReading(shop.lastPads?.[side],true),radius=material.thickness/2;
    const depth=pinchDepth(pads,shop.point(hold),radius);
    requireCapture(depth>0,'Missing workshop pinch');
    const indent=Math.min(2*depth,2*(pads.radius+radius)-pads.gap);
    handles.push({...hold,goal:pads.at.clone().add(vector(...hold.offset)),
      capacityN:2*material.response.staticFriction*180*indent});
  }
}

function readings(meshes,seams,dt){
  const totals={membraneJ:0,bendingJ:0,kineticJ:0,gravityJ:0,seamJ:placementSeams(meshes,seams).energy()};
  let peakStrain=0,normalForceN=0;
  for(const m of meshes){
    const s=constraints(m),energy=shellEnergy(s,m.stepSeconds??dt);
    normalForceN+=m.contactEstimate?.forceN??0;
    for(const k of ['membraneJ','bendingJ','kineticJ','gravityJ'])totals[k]+=energy[k];
    for(const t of s.tris)peakStrain=Math.max(peakStrain,...t.e.map(Math.abs));
  }
  const totalJ=Object.values(totals).reduce((a,b)=>a+b,0);
  requireCapture(Number.isFinite(totalJ+peakStrain+normalForceN),'Nonfinite capture energy');
  return {...totals,totalJ,peakStrain,normalForceN};
}

// A witness belongs to its exact private static endpoint. It may supply
// the next projection's active pairs or a repeated read only while every
// retained particle endpoint, topology and contact configuration matches.
// A new geometry/history or a changed object identity simply re-audits.
// This is private still reconstruction; no state crosses shutters.
const staticAuditCustody=new WeakMap();
function vectorSnapshot(points){
  const out=new Float64Array(points.length*3);
  for(let i=0;i<points.length;i++){const v=points[i];out[3*i]=v.x;out[3*i+1]=v.y;out[3*i+2]=v.z;}
  return out;
}
function sameVectors(points,values){
  return points.length*3===values.length&&points.every((v,i)=>v.x===values[3*i]&&v.y===values[3*i+1]&&v.z===values[3*i+2]);
}
function faceSnapshot(faces){
  const out=new Uint32Array(faces.length*3);
  for(let i=0;i<faces.length;i++)out.set(faces[i],3*i);
  return out;
}
function sameFaces(faces,values){
  return faces.length*3===values.length&&faces.every((f,i)=>f[0]===values[3*i]&&f[1]===values[3*i+1]&&f[2]===values[3*i+2]);
}
const materialKey=m=>JSON.stringify([m.material,m.fit??null,m.stepSeconds??null,m.revision??null]);
// Static projection changes only p/prev and contact bookkeeping; authored
// charts, seams, fixed skin and rigid shapes are private immutable inputs.
// Retain identity even for these unchanged reference objects, so custody
// cannot accidentally be used for a different topology or camera.
export function captureAuditBoundary(meshes,skin,shapes,seams,dt){
  return {skin,skinRevision:skin.sweepRevision,shapes,seams,dt,rows:meshes.map(m=>({
    m,faces:m.faces,faceIndices:faceSnapshot(m.faces),uv:m.uv,charts:m.faceCharts,
    chartCount:m.faceCharts?.size,root:m.root,key:materialKey(m),
    p:vectorSnapshot(m.p),prev:vectorSnapshot(m.prev)
  }))};
}
export function captureAuditBoundaryMatches(boundary,meshes,skin,shapes,seams,dt){
  return !!boundary&&boundary.skin===skin&&boundary.skinRevision===skin.sweepRevision&&boundary.shapes===shapes&&
    boundary.seams===seams&&boundary.dt===dt&&boundary.rows.length===meshes.length&&boundary.rows.every((r,i)=>{
      const m=meshes[i];
      return r.m===m&&r.faces===m.faces&&sameFaces(m.faces,r.faceIndices)&&r.uv===m.uv&&r.charts===m.faceCharts&&
        r.chartCount===m.faceCharts?.size&&r.root===m.root&&r.key===materialKey(m)&&sameVectors(m.p,r.p)&&sameVectors(m.prev,r.prev);
    });
}
function auditPairReuse(q,meshes,skin,shapes,seams,dt){
  const cached=staticAuditCustody.get(q);
  return cached&&captureAuditBoundaryMatches(cached.boundary,meshes,skin,shapes,seams,dt)?cached:null;
}

// Keep the exact raw crossing test independent of the thickness test.
// The posed body's existing hierarchy supplies a conservative candidate
// list for each article. A crossing requires overlapping closed boxes.
// Rebuild on escape and on every new shutter, including a changed pose
// with the same skin topology. No cloth bound clips the actual CCD query.
function shutterTriangles(skin,stats){
  let covers,triangles;
  return meshes=>{
    const bounds=meshes.map(m=>new Box3().setFromPoints(m.p));
    if(covers&&bounds.every((box,i)=>covers[i].containsBox(box))){
      stats.skinRangesReused=(stats.skinRangesReused??0)+1;
      return triangles;
    }
    const query=kinematicTriangleQuery(skin),faces=new Set();
    covers=bounds.map((box,i)=>box.expandByScalar(meshes[i].material.thickness));
    for(const box of covers)query(box,face=>faces.add(face));
    triangles=surfaceTriangles({p:skin.p,faces:[...faces]});
    stats.skinCandidateFaces=triangles.length;
    return triangles;
  };
}

// Diagnostic mode only. A final bad witness invalidates the whole result.
// Never push vertices around after a checked material solve.
function audit(meshes,skin,triangles,shapes,seams,dt,stats){
  const began=performance.now();if(stats)stats.audits++;
  const {body,self,between}=auditOutfit(meshes,seams,typeof triangles==='function'?triangles(meshes):triangles);
  let maximumM=0,violations=0,uncertain=0,excessSquaredM2=0;
  const check=depth=>{
    requireCapture(Number.isFinite(depth),'Nonfinite contact depth');
    maximumM=Math.max(maximumM,depth);
    if(depth>1e-8){
      violations++; // same geometric tolerance as textile_contact
      excessSquaredM2+=(depth-1e-8)**2;
    }
  };
  function collect(report){
    uncertain+=report.uncertain;
    for(const w of report.witnesses)check(w.depth);
  }
  // Use the proposed geometry at both endpoints for a static gap query.
  // Keep the actual incoming velocity in the material solve and readings.
  const old=meshes.map(m=>m.prev),skinActive=new Set(),capsuleActive=new Set();
  let softPairs;
  try{
    for(const m of meshes)m.prev=m.p;
    const trial={seamAdjacency:placementSeams(meshes,seams).adjacency};
    const soft=softContacts(meshes,constraints,dt,null,trial,null,true);
    collect(soft);
    // No point locations or witness weights leave this private cache.
    softPairs=soft.witnesses.filter(w=>w.depth>1e-8).map(w=>[w.a,w.b]);
    const posed=kinematicSurfaceContacts(meshes,constraints,skin,dt,{collectOnly:true});
    collect(posed);
    for(const w of posed.witnesses)if(w.depth>1e-8)skinActive.add(w.a===skin?w.b:w.a);
    const probe=vector();
    for(const m of meshes){
      const rigid=projectCapsules(m,shapes,constraints(m).inv,dt,null,true);
      collect(rigid);
      if(rigid.witnesses.some(w=>w.depth>1e-8))capsuleActive.add(m);
      for(const p of m.p){
        check(m.material.thickness/2-p.y);
        for(const s of shapes)if(!s.segment&&(!s.bounds||s.bounds.containsPoint(p))&&s.project(probe.copy(p),p))
          check(probe.distanceTo(p));
      }
    }
  }finally{meshes.forEach((m,i)=>{m.prev=old[i];});}
  const result={body,self,between,violations,maximumM,uncertain,excessSquaredM2};
  staticAuditCustody.set(result,{boundary:captureAuditBoundary(meshes,skin,shapes,seams,dt),
    softPairs,skinActive,capsuleActive});
  if(stats)stats.auditMs+=performance.now()-began;
  return result;
}

// The frozen body cannot supply work by moving. A nominal thickness
// residual is a placement inconsistency, not a 1/dt contact impulse.
// Move the two stored velocity endpoints together in this PRIVATE scene,
// without integrating time, committing strain history or claiming force.
export function reconstructCaptureClearance(meshes,skin,triangles,shapes,seams,handles,dt,initial,stats=null,candidate=null){
  const original=meshes.map(m=>({p:copy(m.p),prev:copy(m.prev),contacts:structuredClone(m.contacts),contactNodes:structuredClone(m.contactNodes),estimate:structuredClone(m.contactEstimate)}));
  const joins=placementSeams(meshes,seams),shells=meshes.map(constraints);
  const links=seams.map(h=>({h,a:binding(meshes,h.a),b:binding(meshes,h.b)}));
  requireCapture(links.every(r=>r.a&&r.b),'Missing static seam binding');
  const held=handles.map(h=>({h,a:binding(meshes,h)}));
  const anchorPoints=held.map(({a})=>materialAttachmentPoint(a).clone());
  const index=new Map(meshes.map((m,i)=>[m,i])),parent=meshes.map((_,i)=>i);
  const root=i=>parent[i]===i?i:(parent[i]=root(parent[i]));
  const join=(a,b)=>{if(index.has(a)&&index.has(b))parent[root(index.get(b))]=root(index.get(a));};
  for(const l of links)join(l.a.m,l.b.m);
  const linkEnergy=({a,b,h})=>{
    const x=Math.max(0,materialAttachmentPoint(a).distanceTo(b?materialAttachmentPoint(b):h.goal)-(h.slack??0)),k=h.stiffnessNPerM??(b?850:3000);
    const elastic=Math.min(x,(h.capacityN??Infinity)/k);return k*elastic*(x-.5*elastic);
  };
  const energies=()=>meshes.map((m,i)=>{
    const e=shellEnergy(shells[i],m.stepSeconds??dt);
    return {...e,linkJ:0};
  });
  function completeEnergy(){
    const e=energies();
    for(const l of [...links,...held])e[index.get(l.a.m)].linkJ+=linkEnergy(l);
    return e;
  }
  const baseline=completeEnergy(),history=meshes.map((m,i)=>m.p.map((v,j)=>v.clone().sub(m.prev[j])));
  const restoreVelocity=()=>{for(const [i,m] of meshes.entries())m.prev=m.p.map((p,j)=>p.equals(original[i].p[j])?original[i].prev[j].clone():p.clone().sub(history[i][j]));};
  const restore=()=>{for(const [i,m] of meshes.entries()){
    const o=original[i];m.p.forEach((p,j)=>p.copy(o.p[j]));m.prev=copy(o.prev);
    m.contacts=o.contacts;m.contactNodes=o.contactNodes;m.contactEstimate=o.estimate;
  }};
  const clear=q=>!q.body&&!q.self&&!q.between&&!q.violations&&!q.uncertain;
  const rawClear=q=>!q.body&&!q.self&&!q.between&&!q.uncertain;
  // Several particles can share the largest depth. Accept a reduction
  // of the other excess gaps at an unchanged peak and witness count.
  const better=(a,b)=>a.maximumM<b.maximumM||a.maximumM===b.maximumM&&
    (a.violations<b.violations||a.violations===b.violations&&a.excessSquaredM2<b.excessSquaredM2);
  const totals=e=>e.reduce((v,r)=>v+r.totalJ+r.linkJ,0);
  function balances(e){
    const components=new Map();
    for(const [i,x] of e.entries()){
      const key=root(i),r=components.get(key)??{articles:[],beforeJ:0,afterJ:0,kineticBeforeJ:0,kineticAfterJ:0};
      r.articles.push(meshes[i].id);r.beforeJ+=baseline[i].totalJ+baseline[i].linkJ;r.afterJ+=x.totalJ+x.linkJ;
      r.kineticBeforeJ+=baseline[i].kineticJ;r.kineticAfterJ+=x.kineticJ;components.set(key,r);
    }
    return [...components.values()].map(r=>({...r,deltaJ:r.afterJ-r.beforeJ,
      toleranceJ:Math.max(1e-8,Math.sqrt(Number.EPSILON)*(Math.abs(r.beforeJ)+Math.abs(r.afterJ)))}));
  }
  function ledger(e,q,iterations){
    let displacementM=0,velocityErrorMps=0;
    for(const [i,m] of meshes.entries())for(const [j,v] of m.p.entries()){
      displacementM=Math.max(displacementM,v.distanceTo(original[i].p[j]));
      velocityErrorMps=Math.max(velocityErrorMps,v.clone().sub(m.prev[j]).distanceTo(history[i][j])/(m.stepSeconds??dt));
    }
    const components=balances(e);
    const attachmentDisplacementM=held.reduce((max,{a},i)=>Math.max(max,materialAttachmentPoint(a).distanceTo(anchorPoints[i])),0);
    const seamForces=links.map(({a,b,h})=>{
      const gap=Math.max(0,materialAttachmentPoint(a).distanceTo(materialAttachmentPoint(b))-(h.slack??0));
      return {forceN:Math.min((h.stiffnessNPerM??850)*gap,h.capacityN??Infinity),strengthN:h.strengthN??Infinity};
    });
    const failedSeams=seamForces.filter(r=>!Number.isFinite(r.forceN)||r.forceN>r.strengthN).length;
    const maxSeamForceN=Math.max(0,...seamForces.map(r=>r.forceN));
    return {status:clear(q)&&components.every(r=>r.deltaJ<=r.toleranceJ)?'resolved':'unresolved',
      staticAttachments:{checked:attachmentDisplacementM<=1e-8&&!failedSeams,attachmentDisplacementM,failedSeams,maxSeamForceN},
      physicalSeconds:0,iterations,displacementM,velocityErrorMps,beforeJ:totals(baseline),afterJ:totals(e),
      staticDeltaJ:totals(e)-totals(baseline),components,contact:q};
  }
  // An in-between is a single candidate at the recorded pose. Give it the
  // same independent energy, seam, attachment and collision tests as a
  // zero-time reconstruction, but no search, integration or extra work.
  if(candidate){
    candidate();
    restoreVelocity();
    const q=audit(meshes,skin,triangles,shapes,seams,dt,stats);
    const result=ledger(completeEnergy(),q,0);
    if(result.status!=='resolved'||!result.staticAttachments.checked)restore();
    return result;
  }
  // Only existing geometric witnesses and the existing contact projection
  // kernels determine placement. No synthetic pins or virtual body motion.
  function project(q){
    const cached=auditPairReuse(q,meshes,skin,shapes,seams,dt);
    // Zero-time corrections do not create dynamic force/contact records.
    // In particular a losing line-search direction must leave none behind.
    const saved=meshes.map(m=>[m.contacts,m.contactNodes]);
    for(const m of meshes){m.prev=m.p;m.contacts=undefined;m.contactNodes=undefined;}
    try{projectGeometry(cached);}
    finally{
      meshes.forEach((m,i)=>{[m.contacts,m.contactNodes]=saved[i];});
      restoreVelocity();
    }
  }
  function projectGeometry(cached){
    const trial={seamAdjacency:joins.adjacency},active=new Set();
    const pairs=cached?cached.softPairs:softContacts(meshes,constraints,dt,null,trial,null,true).witnesses
      .filter(w=>w.depth>1e-8).map(w=>[w.a,w.b]);
    if(cached&&stats)stats.softAuditsReused++;
    for(const [a,b] of pairs){join(a,b);if(index.has(a))active.add(a);if(index.has(b))active.add(b);}
    // Do not keep changing a different article after its true endpoint
    // already satisfies the existing physical gap criterion.
    if(active.size)softContacts(meshes.filter(m=>active.has(m)),constraints,dt,null,trial);
    for(const [i,m] of meshes.entries()){
      // The independent audit already determined which surfaces violate
      // clearance. Re-query only owners possibly moved by an earlier
      // projection. Always execute the actual projection kernel afresh.
      const unchanged=cached&&!active.has(m);
      const body=unchanged?cached.skinActive.has(m):
        kinematicSurfaceContacts([m],constraints,skin,dt,{collectOnly:true}).witnesses.some(w=>w.depth>1e-8);
      if(unchanged&&stats)stats.skinAuditsReused=(stats.skinAuditsReused??0)+1;
      if(body)kinematicSurfaceContacts([m],constraints,skin,dt);
      const rigid=unchanged&&!body?cached.capsuleActive.has(m):
        projectCapsules(m,shapes,shells[i].inv,dt,null,true).witnesses.some(w=>w.depth>1e-8);
      if(unchanged&&!body&&stats)stats.capsuleAuditsReused=(stats.capsuleAuditsReused??0)+1;
      if(rigid)projectCapsules(m,shapes,shells[i].inv,dt);
      for(const [j,p] of m.p.entries())if(shells[i].inv[j]){
        if(m.material.thickness/2-p.y>1e-8)p.y=m.material.thickness/2;
        for(const shape of shapes)if(!shape.segment&&(!shape.bounds||shape.bounds.containsPoint(p))){
          const q=p.clone();if(shape.project(q,p)&&q.distanceTo(p)>1e-8)p.copy(q);
        }
      }
    }
  }
  function relax(selected,horizon,method){
    // The horizon is the existing numerical material metric only; no
    // time or constitutive memory is advanced. Other independent
    // components are not disturbed to subsidize this one's energy.
    for(const m of meshes)m.prev=copy(m.p);
    const ids=new Set(meshes.filter((_,i)=>selected.has(i)).map(m=>m.id));
    const own=placementSeams(meshes,seams.filter(h=>ids.has(h.a.id)&&ids.has(h.b.id)));
    for(const i of selected){
      const shell=shells[i];beginShell(shell,horizon);
      if(method==="gradient"){
        // This canonical shell metric has no quasistatic option; zero the
        // inertial target at the current position, so its material gradient
        // is the static constitutive gradient, then add actual gravity.
        // Non-implicit articles (including room fabric) do not allocate
        // predicted. Supply the same zero-inertia target to every shell.
        const metric=implicitContactMetric({...shell,predicted:shell.m.p},horizon,{gradient:true});
        for(const [j,p] of shell.m.p.entries())for(let ax=0;ax<3;ax++){
          const k=3*j+ax,d=metric.diag[k],g=metric.gradient[k]+(ax===1?9.81*horizon*horizon*metric.mass[k]:0);
          if(d>0&&Number.isFinite(d)&&Number.isFinite(g))p.setComponent(ax,p.getComponent(ax)-g/d);
        }
      }else solveShell(shell,horizon);
    }
    own.reset();own.solve(horizon);restoreVelocity();
  }
  const positions=()=>meshes.map(m=>copy(m.p));
  const set=points=>{for(const [i,m] of meshes.entries())m.p.forEach((v,j)=>v.copy(points[i][j]));restoreVelocity();};
  const blend=(a,b,f)=>{for(const [i,m] of meshes.entries())m.p.forEach((v,j)=>v.copy(a[i][j]).lerp(b[i][j],f));restoreVelocity();};
  const movement=(a,b)=>a.reduce((max,points,i)=>points.reduce((n,v,j)=>Math.max(n,v.distanceTo(b[i][j])),max),0);
  // Charge every distinct geometry check to the existing projection
  // budget, including failed backtracks and already-clear energy trials.
  // Previously those two inner loops could each run down to machine
  // epsilon without spending even one projection.
  const budget=96;
  let iterations=0,audits=0;
  const remaining=()=>audits<budget;
  const checkTrial=()=>{
    audits++;
    return audit(meshes,skin,triangles,shapes,seams,dt,stats);
  };
  const samePosition=prior=>meshes.every((m,i)=>m.p.every((p,j)=>p.equals(prior[i][j])));
  const stalled=()=>{if(stats)stats.stalledDirections=(stats.stalledDirections??0)+1;};
  // Backtrack in position space, moving both stored velocity endpoints
  // together. Evaluate one final sub-clearance increment, then change
  // direction instead of resolving progressively sub-tolerance motion.
  function* fractions(move,first){
    for(let f=first;remaining()&&move*f>Number.EPSILON;f*=.5){
      if(f<1&&stats)stats.dampedTrials=(stats.dampedTrials??0)+1;
      yield f;
      if(move*f<=1e-8)return;
    }
  }
  // First find the actual common hard-contact endpoint. The source is a
  // thickness inconsistency, never an excuse to cross another surface.
  function projectToClear(q,origin){
    if(!rawClear(q))return null;
    while(!clear(q)&&remaining()){
      const prior=positions();project(q);iterations++;
      // A fixed point of the contact projection cannot make progress by
      // blending it with itself. Return an exact previously audited
      // endpoint when the search direction projected back to its origin.
      if(samePosition(prior)){stalled();return null;}
      if(origin&&auditPairReuse(origin,meshes,skin,shapes,seams,dt)){
        if(stats)stats.wholeAuditsReused=(stats.wholeAuditsReused??0)+1;
        return origin;
      }
      const next=checkTrial();
      if(rawClear(next)&&better(next,q)){q=next;continue;}
      const proposed=positions(),move=movement(prior,proposed);let progress=false;
      for(const f of fractions(move,.5)){
        blend(prior,proposed,f);
        if(samePosition(prior)){stalled();break;}
        const trial=checkTrial();
        if(rawClear(trial)&&better(trial,q)){q=trial;progress=true;break;}
      }
      if(!progress){set(prior);return null;}
    }
    return clear(q)?q:null;
  }
  if(!rawClear(initial)){restore();return ledger(baseline,initial,0);}
  let q=projectToClear(initial);
  if(!q){restore();return {...ledger(baseline,initial,iterations),budgetExhausted:!remaining(),status:'unresolved'};}
  let current=ledger(completeEnergy(),q,iterations);
  if(current.status==='resolved')return current;
  // The clearance projection can store potential at zero time. Report
  // that cost honestly, then seek a passive feasible endpoint per actual
  // contact-connected component with the original shell metric.
  const placement=structuredClone(current);
  if(stats)stats.energyStageStartedAtAudit=stats.audits;
  const trust=new Map();
  const sameGroup=(a,b)=>a.articles.length===b.articles.length&&a.articles.every((id,i)=>id===b.articles[i]);
  function passiveDescent(result,key){
    // Reject new inter-component coupling rather than crediting another
    // component's energy reduction to the one being corrected.
    return result.components.every(row=>{
      const old=current.components.find(x=>sameGroup(x,row));
      if(!old)return false;
      if(row.articles[0]!==key)return row.afterJ<=old.afterJ+row.toleranceJ;
      const gain=old.afterJ-row.afterJ;
      // A round-off decrease alone cannot justify another full solve.
      return gain>0&&(row.deltaJ<=row.toleranceJ||
        gain>Number.EPSILON*(Math.abs(old.afterJ)+Math.abs(row.afterJ)));
    });
  }
  function reduceEnergy(offender){
    const ids=new Set(offender.articles),selected=new Set(meshes.flatMap((m,i)=>ids.has(m.id)?[i]:[]));
    const prior=positions(),groups=parent.slice(),key=offender.articles[0];
    // A contact seen only in a rejected search direction cannot pool
    // the energies of two otherwise independent components.
    const resetGroups=()=>{for(let i=0;i<groups.length;i++)parent[i]=groups[i];};
    for(const method of ["gradient","shell"]){
      let blocked=false;
      for(let horizon=H;horizon>Number.EPSILON&&!blocked&&remaining();horizon*=.5){
        if(stats)stats.energyAttempts++;
        resetGroups();set(prior);relax(selected,horizon,method);
        const proposed=positions(),move=movement(prior,proposed);
        if(move<=Number.EPSILON){stalled();break;}
        // A previous successful damped correction sets the trust distance
        // for this component, with one doubling allowed on the next solve.
        const distance=trust.get(key)??Infinity;
        for(const f of fractions(move,Math.min(1,2*distance/move))){
          resetGroups();
          blend(prior,proposed,f);
          if(samePosition(prior)){stalled();break;}
          const checked=projectToClear(checkTrial(),q);
          if(!checked)continue;
          if(checked===q||samePosition(prior)){
            stalled();blocked=true;break;
          }
          const result=ledger(completeEnergy(),checked,iterations);
          if(passiveDescent(result,key)){
            trust.set(key,move*f);
            q=checked;current=result;
            return true;
          }
        }
        if(move<=1e-8)break;
      }
    }
    resetGroups();set(prior);
    return false;
  }
  while(remaining()){
    let progress=false;
    for(const offender of current.components){
      if(offender.deltaJ<=offender.toleranceJ)continue;
      if(reduceEnergy(offender))progress=true;
      if(current.status==='resolved')return {...current,placement};
      if(!remaining())break;
    }
    if(!progress)break;
  }
  const rejected={...current,placement,iterations,budgetExhausted:!remaining(),status:'unresolved'};
  restore();return rejected;

}

export function refineCaptureMaterial({body,room,state,videoAnchor=false,between=null}){
  const start=performance.now(),stats={audits:0,auditMs:0,softAuditsReused:0,wholeAuditsReused:0,energyAttempts:0},report={status:'unresolved',auditStats:stats};
  try{
    const {sim,matrix}=body.captureSimulation?.()??{},wardrobe=sim?.wardrobeTextiles;
    const sheet=room.quiltPhysics.sheet,shop=room.textiles.shop;
    requireCapture(wardrobe&&matrix?.determinant()>0&&!body.writing&&!room.writing,'Missing private physical boundary');
    requireCapture(!wardrobe.report?.rejected&&!wardrobe.pattern?.report?.rejected&&
      sheet?.integration?.accepted!==false&&!shop?.observation?.failed,'Rejected material snapshot');
    requireCapture(!state.silk||sheet,'Missing physical quilt');
    requireCapture(!state.textiles||shop,'Missing workshop');
    const articles=wardrobe.articles,local=articles.map(authored);
    requireCapture(articles.length||!sim.list?.some(it=>it.cloth&&it.o.visible),'Unbound visible clothing');
    if(articles.length){
      const receipt=wardrobe.pattern?wardrobe.pattern.report?.result:wardrobe.report;
      requireCapture((!wardrobe.pattern||wardrobe.pattern.report?.accepted)&&
        receipt?.checked&&!receipt.unresolvedJ&&receipt.accepted!==false,'Unverified wardrobe boundary');
    }
    const sources=[...local,...(sheet?[sheet.mesh]:[]),...shop?.meshes??[]];
    requireCapture(sources.length&&new Set(sources.map(m=>m.id)).size===sources.length,'Missing or ambiguous material owner');
    const skin=skinAt(sim,matrix),triangles=shutterTriangles(skin.world,stats);
    const meshes=sources.map((m,i)=>privateShell(m,i<local.length?matrix:null));
    const shapes=room.contactShapes(state).slice(),seams=[],handles=[];
    garmentLoads(sim,articles,matrix,shapes,seams,handles);
    roomLoads(sheet,shop,shapes,seams,handles);
    for(const h of handles)requireCapture(finitePoint(h.goal)&&binding(meshes,h),'Missing capture attachment');
    for(const h of seams)requireCapture(binding(meshes,h.a)&&binding(meshes,h.b),'Missing capture seam');

    if(between){
      const {left,right,t}=between;
      if(!(t>0&&t<1&&compatible(sources,seams,handles,left,right)))
        return {status:'discontinuity'};
      const candidate=()=>{
        const delta=vector(),end=vector();
        for(const [i,m] of meshes.entries())for(const [j,p] of m.p.entries()){
          const k=3*j;
          delta.fromArray(left.rows[i].delta,k).lerp(end.fromArray(right.rows[i].delta,k),t);
          p.copy(sources[i].p[j]).add(delta);
          if(i<local.length)p.applyMatrix4(matrix);
        }
      };
      const dt=Math.min(H,...meshes.map(m=>m.stepSeconds??H));
      const check=reconstructCaptureClearance(meshes,skin.world,triangles,shapes,seams,handles,dt,null,stats,candidate);
      if(check.status!=='resolved'||!check.staticAttachments.checked)return {status:'rejected'};
      const posed=actorSurfaces(meshes,matrix);
      return {status:'interpolated',skin:skin.local,articles:posed,
        draw:()=>drawMaterial(wardrobe,room,sources,displayPoints(meshes,posed,local.length))};
    }

    // One isolated relaxation interval at the shortest accepted material
    // step. Bound inertial travel by the contact half-thickness during the
    // correction, so fast motion cannot turn into a second pose. No warm
    // velocities or strain from another shutter ever replace this input.
    let dt=Math.min(H,...meshes.map(m=>m.stepSeconds??H));
    for(const m of meshes)for(let i=0;i<m.p.length;i++){
      const speed=m.p[i].distanceTo(m.prev[i])/(m.stepSeconds??H);
      const half=m.material.thickness/2;
      dt=Math.min(dt,2*half/(speed+Math.sqrt(speed*speed+4*9.81*half)));
    }
    requireCapture(dt>0&&Number.isFinite(dt),'Invalid refinement interval');
    const physicalFaces=meshes.map((m,i)=>({id:m.id,accepted:(articles[i]?.m??m).faces.length,authored:m.faces.length}));
    Object.assign(report,{dt,skinFaces:skin.world.faces.length,skinTopologyReused:skin.reuse,
      handles:handles.length,seams:seams.length,articlesCount:meshes.length,physicalFaces,
      acceptedFaces:physicalFaces.reduce((sum,v)=>sum+v.accepted,0),
      authoredFaces:physicalFaces.reduce((sum,v)=>sum+v.authored,0),
      adaptiveArticles:articles.filter(a=>a.binding).length});
    const sample=previous=>{
      const cached=previous&&auditPairReuse(previous,meshes,skin.world,shapes,seams,dt);
      if(cached)stats.wholeAuditsReused++;
      return {...readings(meshes,seams,dt),contact:cached?previous:audit(meshes,skin.world,triangles,shapes,seams,dt,stats)};
    };
    const solveAt=performance.now();
    stats.prepareMs=solveAt-start;
    report.before=sample();
    if(report.before.contact.violations){
      report.reconstruction=reconstructCaptureClearance(meshes,skin.world,triangles,shapes,seams,handles,dt,report.before.contact,stats);
      requireCapture(report.reconstruction.status==='resolved','Unresolved static capture contact or energy');
      report.reconstructed=sample(report.reconstruction.contact);
    }
    // A shutter has no prescribed extra time. Select an independently
    // accepted full material reconstruction before running any dynamics.
    // It is not a fallback from a rejected simulated step. Actual attachment
    // locations and seam strength must survive the zero-time correction.
    const staticProof=report.reconstruction;
    const staticExposure=staticProof?.status==='resolved'&&staticProof.staticAttachments.checked;
    if(staticExposure){
      // No material, topology, force or time changes between these two
      // readings. Reuse the exact verified reconstructed endpoint.
      report.after=report.reconstructed;stats.wholeAuditsReused++;
      const q=report.after.contact;
      requireCapture(!q.body&&!q.self&&!q.between&&!q.violations&&!q.uncertain,'Unresolved static exposure contact');
      Object.assign(report,{method:'zero-time-reconstruction',checked:true,maximumRefinementStepSeconds:dt,dt:0,
        physicalSeconds:0,substeps:0,unresolvedJ:0,workBoundJ:0,spatialAttempts:staticProof.iterations,
        normalForceSource:'retained-source-only',solveMs:performance.now()-solveAt});
    }else{
    const physicalContact=kinematicSurfaceProjector(skin.world,constraints);
    const incomplete=new RangeError('Unresolved capture contact');
    let result,prior=Infinity;
    report.attempts=[];
    // Contact sweeps can converge more slowly than energy. The endpoint
    // hook rolls back the whole transaction, including strain and grip
    // history, before each spatial retry. Keep time and load unchanged.
    for(let passes=6;!result;passes*=2){
      try{
        result=stepCloth(meshes,shapes,seams,handles,{dt,passes,preferIterations:true,
          physicalContactEachSweep:true,physicalContact,
          validateEndpoint(receipt){
            requireCapture(receipt.checked&&receipt.unresolvedJ===0&&!receipt.rejected&&receipt.accepted!==false,
              'Unresolved material work');
            requireCapture(!seams.some(s=>s.forceEstimateN>s.strengthN),'Seam failed under refinement');
            report.after=sample();
            const q=report.after.contact;
            report.attempts.push({passes,maximumM:q.maximumM,violations:q.violations});
            if(q.body||q.self||q.between||q.violations||q.uncertain)throw incomplete;
          }});
      }catch(error){
        if(error!==incomplete)throw error;
        const q=report.after.contact;
        if(!q.violations||q.maximumM>=prior||passes>=48)throw error;
        prior=q.maximumM;
      }
    }
    Object.assign(report,{substeps:result.substeps,unresolvedJ:result.unresolvedJ,
      method:'dynamic-refinement',checked:true,physicalSeconds:dt,
      workBoundJ:result.workBoundJ,spatialAttempts:report.attempts.length,solveMs:performance.now()-solveAt});
    }

    // Present only after all components, including the quilt and workshop,
    // pass together. Keep the restored solver values and journal untouched.
    const posed=actorSurfaces(meshes,matrix),points=displayPoints(meshes,posed,local.length);
    drawMaterial(wardrobe,room,sources,points);
    if(videoAnchor)Object.defineProperty(report,'anchor',{value:materialAnchor(sources,points,seams,handles)});
    Object.defineProperties(report,{articles:{value:posed},skin:{value:skin.local}});
    report.status='resolved';
  }catch(error){report.reason=String(error.message??error);}
  if(stats.energyStageStartedAtAudit!==undefined)stats.energyAudits=stats.audits-stats.energyStageStartedAtAudit;
  report.elapsedMs=performance.now()-start;
  return report;
}

function actorSurfaces(meshes,matrix){
  const inverse=matrix.clone().invert();
  return meshes.map(m=>({id:m.id,faces:m.faces,material:m.material,
    p:m.p.map(q=>q.clone().applyMatrix4(inverse)),prev:m.prev.map(q=>q.clone().applyMatrix4(inverse))}));
}
const displayPoints=(meshes,posed,n)=>meshes.map((m,i)=>i<n?posed[i].p:m.p);

function drawMaterial(wardrobe,room,sources,points){
  const original=sources.map(m=>m.p);
  try{
    sources.forEach((m,i)=>{m.p=points[i];});
    if(wardrobe.articles.length)wardrobe.drawCapture();
    if(room.quiltPhysics.sheet)room.quiltPhysics.drawCapture(room.quiltPhysics.sheet.mesh.p);
    if(room.textiles.shop)room.textiles.presentAccepted();
  }finally{sources.forEach((m,i)=>{m.p=original[i];});}
}

// Only residuals above each exposure's own authored drape may interpolate.
// Wardrobe residuals live in actor coordinates, quilt and workshop in world
// coordinates. No pose, rest state, solver history or camera is interpolated.
function chartKey(m){
  const layers=new Map();
  const charts=m.faceCharts&&m.faces.map(f=>{
    const {panel,uv,material}=m.faceCharts.get(f);
    if(!layers.has(material))layers.set(material,layers.size);
    return [panel,uv,layers.get(material)];
  });
  return JSON.stringify([m.id,m.revision,m.material,m.fit,m.uv,m.periodU,m.referenceP,
    m.creases&&[...m.creases],charts,[...layers.keys()]]);
}
const loadKey=(seams,handles)=>JSON.stringify([
  seams.map(s=>[s.id,s.a,s.b,s.boundaryJoin,s.slack,s.strengthN,s.stiffnessNPerM,s.capacityN]),
  handles.map(h=>[h.id,h.binding,h.uv,h.slack,h.capacityN])]);
function materialAnchor(sources,points,seams,handles){
  return {points,loads:loadKey(seams,handles),rows:sources.map((m,i)=>{
    const delta=vectorSnapshot(points[i]);
    m.p.forEach((p,j)=>{delta[3*j]-=p.x;delta[3*j+1]-=p.y;delta[3*j+2]-=p.z;});
    return {chart:chartKey(m),faces:faceSnapshot(m.faces),delta};
  })};
}
function compatible(sources,seams,handles,left,right){
  return sources.length===left.rows.length&&sources.length===right.rows.length&&
    left.loads===right.loads&&loadKey(seams,handles)===left.loads&&sources.every((m,i)=>{
      const l=left.rows[i],r=right.rows[i];
      return l.delta.length===r.delta.length&&m.p.length*3===r.delta.length&&
        sameFaces(m.faces,l.faces)&&sameFaces(m.faces,r.faces)&&l.chart===r.chart&&chartKey(m)===r.chart;
    });
}

// Caller has restored and independently verified the identical future
// snapshot again. Present the solved endpoint without running a second solve.
export function presentMaterialAnchor(body,room,anchor){
  const wardrobe=body.captureSimulation().sim.wardrobeTextiles,sheet=room.quiltPhysics.sheet;
  const sources=[...wardrobe.articles.map(authored),...(sheet?[sheet.mesh]:[]),...room.textiles.shop?.meshes??[]];
  requireCapture(sources.length===anchor.rows.length&&sources.every((m,i)=>
    m.p.length===anchor.points[i].length&&sameFaces(m.faces,anchor.rows[i].faces)&&chartKey(m)===anchor.rows[i].chart),
  'Changed keyframe material topology');
  drawMaterial(wardrobe,room,sources,anchor.points);
}
