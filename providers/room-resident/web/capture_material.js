// Physical still and keyframe refinement. This module belongs to the private
// studio, after restorePhysical readback. No live driver, clock or commit.
import {Vector3} from 'three';
import {constraints,stepCloth,binding,placementSeams} from './textile_physics.js';
import {shellEnergy} from './textile_shell.js';
import {PRESETS,resolveMaterial} from './textile_presets.js';
import {posedBodySurface,kinematicSurfaceProjector} from './textile_kinematic_surface.js';
import {softContacts,kinematicSurfaceContacts,projectCapsules,exportContactOrder,importContactOrder} from './textile_contact.js';
import {handContact,comparisonHandles,worldSurfaces} from './wardrobe_textiles.js';
import {capsule,H,padReading,pinchDepth} from './room_fabric.js';
import {toolShapes} from './textile_shop.js';
import {surfaceTriangles} from './pattern-sections.js';
import {auditOutfit} from './outfit-audit.js';
function trialDense(a){
  if(!a.binding)return a.m;
  if(a.lod)throw RangeError('Capture source uses a newer unbound LOD representation');
  a.binding.update();
  return a.binding.dense;
}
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
  const local=posedBodySurface(sim,[],PRESETS.wardrobe,null,previous?.local);
  requireCapture(local.faces.length&&local.p.every(finitePoint),'Missing posed skin');
  const reuse=local===previous?.local;
  const world=reuse?previous.world:{id:local.id,material:local.material,kinematicSurface:true,
    fixedSweptGeometry:true,faces:local.faces,p:copy(local.p)};
  for(let i=0;i<world.p.length;i++)world.p[i].copy(local.p[i]).applyMatrix4(matrix);
  // Collision is against the captured articulation, not a second traversal
  // of the resident's already accepted movement.
  world.prev=world.p;world.sweepRevision={};
  skins.set(sim,{local,world});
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

// Diagnostic mode only. A final bad witness invalidates the whole result.
// Never push vertices around after a checked material solve.
function audit(meshes,skin,triangles,shapes,seams,dt){
  const {body,self,between}=auditOutfit(meshes,seams,triangles);
  let maximumM=0,violations=0,uncertain=0;
  const check=depth=>{
    requireCapture(Number.isFinite(depth),'Nonfinite contact depth');
    maximumM=Math.max(maximumM,depth);
    if(depth>1e-8)violations++; // same geometric tolerance as textile_contact
  };
  function collect(report){
    uncertain+=report.uncertain;
    for(const w of report.witnesses)check(w.depth);
  }
  // Use the proposed geometry at both endpoints for a static gap query.
  // Keep the actual incoming velocity in the material solve and readings.
  const old=meshes.map(m=>m.prev);
  try{
    for(const m of meshes)m.prev=m.p;
    const trial={seamAdjacency:placementSeams(meshes,seams).adjacency};
    collect(softContacts(meshes,constraints,dt,null,trial,null,true));
    collect(kinematicSurfaceContacts(meshes,constraints,skin,dt,{collectOnly:true}));
    const probe=vector();
    for(const m of meshes){
      collect(projectCapsules(m,shapes,constraints(m).inv,dt,null,true));
      for(const p of m.p){
        check(m.material.thickness/2-p.y);
        for(const s of shapes)if(!s.segment&&(!s.bounds||s.bounds.containsPoint(p))&&s.project(probe.copy(p),p))
          check(probe.distanceTo(p));
      }
    }
  }finally{meshes.forEach((m,i)=>{m.prev=old[i];});}
  return {body,self,between,violations,maximumM,uncertain};
}

export function refineCaptureMaterial({body,room,state}){
  const start=performance.now(),report={status:'unresolved'};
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
    const skin=skinAt(sim,matrix),triangles=surfaceTriangles(skin.world);
    const meshes=sources.map((m,i)=>privateShell(m,i<local.length?matrix:null));
    const shapes=room.contactShapes(state).slice(),seams=[],handles=[];
    garmentLoads(sim,articles,matrix,shapes,seams,handles);
    roomLoads(sheet,shop,shapes,seams,handles);
    for(const h of handles)requireCapture(finitePoint(h.goal)&&binding(meshes,h),'Missing capture attachment');
    for(const h of seams)requireCapture(binding(meshes,h.a)&&binding(meshes,h.b),'Missing capture seam');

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
    const sample=()=>({...readings(meshes,seams,dt),contact:audit(meshes,skin.world,triangles,shapes,seams,dt)});
    report.before=sample();
    const solveAt=performance.now();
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
      workBoundJ:result.workBoundJ,spatialAttempts:report.attempts.length,solveMs:performance.now()-solveAt});

    // Present only after all components, including the quilt and workshop,
    // pass together. Keep the restored solver values and journal untouched.
    const inverse=matrix.clone().invert();
    const posed=meshes.map(m=>({id:m.id,faces:m.faces,material:m.material,
      p:m.p.map(q=>q.clone().applyMatrix4(inverse)),prev:m.prev.map(q=>q.clone().applyMatrix4(inverse))}));
    const original=sources.map(m=>m.p);
    try{
      sources.forEach((m,i)=>{m.p=i<local.length?posed[i].p:meshes[i].p;});
      if(local.length)wardrobe.drawCapture();
      if(sheet)room.quiltPhysics.drawCapture(sheet.mesh.p);
      if(shop)room.textiles.presentAccepted();
    }finally{sources.forEach((m,i)=>{m.p=original[i];});}
    Object.defineProperties(report,{articles:{value:posed},skin:{value:skin.local}});
    report.status='resolved';
  }catch(error){report.reason=String(error.message??error);}
  report.elapsedMs=performance.now()-start;
  return report;
}
