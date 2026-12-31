// The studio owns a restored, isolated rig. At a shutter there is no extra
// interval to integrate: project the actual guide constraints at that pose.
// In particular, do not replay the groom gesture, move the head, or run a
// guessed extra gravity step. All surface queries below are in local metres.
import {Box3,Ray,Vector3} from 'three';
import {posedBodySurface} from './textile_kinematic_surface.js';
import {kinematicTriangleQuery,projectCapsules} from './textile_contact.js';
import {PRESETS} from './textile_presets.js';
import {relaxCapturedGuide,uploadCapturedGroom} from './portrait_hair.js';

const unit=.0024, toleranceM=.00002; // same 20 µm skin clearance precision as room capsules
const point=(p,j)=>new Vector3().fromArray(p,3*j).multiplyScalar(unit);
const requireValue=(ok,what)=>{if(!ok)throw Error('Capture contact: '+what);};

// Scan every authored face at a new shutter. Keep only those whose
// bounds can touch a guide; repeat the scan when a correction escapes the
// search volume. For the same source and same face list, reuse the ordered
// contact tree and refit its endpoints. Solver scratch stays with this view.
const trees=new WeakMap();
function obstacle(source,region){
  const {faces,p,material}=source,candidates=[],bounds=new Box3();
  for(const face of faces){
    bounds.makeEmpty();
    for(const i of face)bounds.expandByPoint(p[i]);
    if(bounds.intersectsBox(region))candidates.push(face);
  }
  if(!candidates.length)return;
  let view=trees.get(source);
  if(!view||view.material!==material||view.kinematicSurface!==!!source.kinematicSurface||
    view.faces.length!==candidates.length||!candidates.every((f,i)=>
      f.every((address,j)=>view.indices[view.faces[i][j]]===address))){
    const ids=new Map();
    const mapped=candidates.map(f=>f.map(i=>{
      if(!ids.has(i))ids.set(i,ids.size);
      return ids.get(i);
    }));
    view={id:source.id,faces:mapped,material,indices:[...ids.keys()],
      fixedSweptGeometry:true,kinematicSurface:!!source.kinematicSurface,zeroInv:new Float64Array(ids.size)};
    trees.set(source,view);
  }
  // A zero-time projection queries the current endpoints at both ends
  // of the CCD interval. Keep the measured velocities on the source.
  view.p=view.indices.map(i=>p[i]);
  view.prev=view.p;
  view.sweepRevision={};
  return view;
}

function enrolledGuides(hair,locks,state){
  const all=hair.groups.flatMap(group=>group.groom?.guides??[]);
  const grips=new Map((locks?.grasp?.rows??[]).map(([i,grip])=>{
    requireValue(Number.isInteger(grip.id)&&grip.id>0&&grip.id<all[i]?.m,'missing grasp');
    return [all[i],grip];
  }));
  const tied=new Set(all.map(g=>g.parent).filter(Boolean));
  const active=hair.groups.filter(group=>group.on&&group.it.o.visible);
  const rows=[],segments=[];
  for(const group of active)for(const g of group.groom.guides){
    const {m,len,radius,p,prev}=g;
    requireValue(m>=2&&m*3===p.length&&prev.length===p.length&&len.length===m&&
      radius.length===m&&p.every(Number.isFinite)&&prev.every(Number.isFinite),'guide history');
    const fixed=new Set([0]),grip=grips.get(g);
    // Both ends determine the captured barycentric grasp location. The
    // parent tip is the attachment for the roots of a bundle's children.
    if(grip){fixed.add(grip.id-1);fixed.add(grip.id);}
    if(tied.has(g))fixed.add(m-1);
    for(const pin of state.hairPins??[])if(pin.layer===group.it.k&&pin.guide===g.id&&Number.isFinite(pin.at))
      fixed.add(Math.max(1,Math.min(m-1,Math.round(pin.at*(m-1)))));
    const row={g,fixed,p:p.slice(),nodes:Array.from({length:m},(_,j)=>point(p,j))};
    rows.push(row);
    for(let j=1;j<m;j++){
      const r=radius[j]*unit;
      requireValue(Number.isFinite(r)&&r>=0&&Number.isFinite(len[j])&&len[j]>0,'guide material');
      const a=row.nodes[j-1],b=row.nodes[j];
      segments.push({id:segments.length,row,j,bounds:new Box3(),
        segment:{a,b,r,oldA:a,oldB:b}});
    }
  }
  requireValue(rows.length&&[...grips.keys()].every(guide=>rows.some(row=>row.g===guide)),
    'missing active guide binding');
  return {active,rows,segments};
}

// A line can already pierce a large face at shutter time with both ends and
// all triangle edges outside the contact radius. In addition to the normal
// capsule query, retain the side established by the proximal root.
function crossings(surface,segments,project){
  const query=kinematicTriangleQuery(surface),ray=new Ray(),hit=new Vector3(),normal=new Vector3();
  const padding=surface.kinematicSurface?0:surface.material.thickness/2;
  for(const shape of segments){
    const {a,b,r}=shape.segment;
    if(shape.j===1&&surface.kinematicSurface)continue; // scalp attachment
    ray.origin.copy(a);ray.direction.subVectors(b,a);
    const length=ray.direction.length();
    if(!length)continue;
    ray.direction.divideScalar(length);
    query(shape.bounds,([i,j,k])=>{
      const x=surface.p[i],y=surface.p[j],z=surface.p[k];
      if(!ray.intersectTriangle(x,y,z,false,hit))return;
      const along=hit.distanceTo(a);
      if(along<=1e-8||along>=length-1e-8)return;
      normal.subVectors(x,y).cross(hit.subVectors(z,y)).normalize();
      if(normal.dot(ray.direction)>0)normal.negate();
      project(shape,[1],[1],normal,padding+r-(length-along)*normal.dot(ray.direction));
    });
  }
}

// As in the enrolled lock solver's sliding support, intersect a segment's
// rest-length sphere with the active tangent plane. This also closes near
// vertical chains without shortening them. If the tangent is ambiguous,
// retain the measured prior heading or leave it for the coupled sweep.
function slide(p,g,k,normal,corrected){
  const base=new Vector3().fromArray(p,3*(k-1)),delta=corrected.clone().sub(base);
  const d=delta.dot(normal),length=g.len[k];
  if(Math.abs(d)>length||Math.abs(delta.length()-length)*unit<=toleranceM)return;
  delta.addScaledVector(normal,-d);
  if(delta.lengthSq()<1e-12){
    delta.fromArray(g.prev,3*k).sub(new Vector3().fromArray(g.prev,3*(k-1)));
    delta.addScaledVector(normal,-delta.dot(normal));
  }
  if(delta.lengthSq()>=1e-12)
    corrected.copy(base).addScaledVector(normal,d).add(delta.setLength(Math.sqrt(length**2-d**2)));
}

function solve({rows,segments},surfaces,rigid,matrix,hair,metrics){
  const inverse=matrix.clone().invert(),at=new Vector3(),prior=new Vector3(),probe=new Vector3();
  const original=new Vector3(),shift=new Vector3(),saved=new Vector3();
  const actorScale=matrix.getMaxScaleOnAxis();
  const padding=Math.max(...surfaces.map(s=>s.material.thickness/2));
  // Kinematic endpoints in the cloth solver correspond to the dynamic
  // guide particles here. Collect its exact witnesses without moving the
  // clothing, skin or attachments. Apply each row once with guide masses.
  let verify=false,obstacles;
  const region=new Box3(),current=new Box3(),path=new Box3();
  const margin=segments.reduce((r,{segment})=>Math.max(r,segment.r),toleranceM);
  // Keep the original independent audit cadence, not its former hard
  // termination. A still has no time horizon: genuine decreasing geometric
  // residual can continue until the same contact and inextensibility
  // criterion is met. A full block without physical residual progress
  // rejects the snapshot rather than looping or loosening the tolerance.
  let previousCheckpoint=Infinity;
  for(let pass=0;;pass++){
    let gap=0,lengthError=0,count=0;
    const checkpoint=pass%32===0,audit=checkpoint||verify;
    for(const row of rows){
      const {p,g,fixed,nodes}=row;
      if(!audit){
        relaxCapturedGuide(p,g.len,true,.5);
        relaxCapturedGuide(p,g.len,false,.4);
        for(const j of fixed)p.set(g.p.subarray(3*j,3*j+3),3*j);
      }
      for(let j=1;j<g.m;j++){
        const offset=3*j;
        saved.fromArray(p,offset);
        original.copy(saved).multiplyScalar(unit);
        hair.contact.project(p,offset,g.radius[j],1);
        at.fromArray(p,offset).multiplyScalar(unit).applyMatrix4(matrix);
        prior.copy(original).applyMatrix4(matrix);
        path.setFromPoints([at,prior]);
        for(const shape of rigid)if(!shape.bounds||shape.bounds.intersectsBox(path))shape.project(at,prior);
        at.y=Math.max(at.y,g.radius[j]*unit*actorScale);
        at.applyMatrix4(inverse);
        gap=Math.max(gap,original.distanceTo(at));
        if(audit||fixed.has(j))saved.toArray(p,offset);
        else at.multiplyScalar(1/unit).toArray(p,offset);
        nodes[j].fromArray(p,offset).multiplyScalar(unit);
        lengthError=Math.max(lengthError,Math.abs(nodes[j].distanceTo(nodes[j-1])-unit*g.len[j]));
      }
    }
    current.makeEmpty();
    for(const {bounds,segment:{a,b,r}} of segments){
      bounds.setFromPoints([a,b]).expandByScalar(r+padding);
      current.union(bounds);
    }
    if(!region.containsBox(current)){
      region.copy(current).expandByScalar(margin);
      obstacles=surfaces.map(s=>obstacle(s,region)).filter(Boolean);
      metrics.candidateFaces=obstacles.reduce((sum,s)=>sum+s.faces.length,0);
    }
    const project=({row,j},ids,weights,normal,depth,scalp=false)=>{
      if(depth<=0)return;
      const {p,fixed,nodes}=row;
      let inv=0;
      for(let i=0;i<ids.length;i++){
        const k=j-1+ids[i];
        if(!fixed.has(k))inv+=weights[i]**2;
        // Compensate for earlier rows on the same guide in this sweep.
        shift.fromArray(p,3*k).multiplyScalar(unit).sub(nodes[k]);
        depth-=weights[i]*normal.dot(shift);
      }
      if(depth<=0)return;
      if(scalp&&j===1&&ids.length===1&&ids[0]===0)return;
      count++;gap=Math.max(gap,depth);
      if(audit||inv<1e-12)return;
      for(let i=0;i<ids.length;i++){
        const k=j-1+ids[i];
        if(!fixed.has(k)){
          probe.fromArray(p,3*k).addScaledVector(normal,weights[i]*depth/(unit*inv));
          if(ids.length===1&&depth>toleranceM)slide(p,row.g,k,normal,probe);
          probe.toArray(p,3*k);
        }
      }
    };
    for(const surface of obstacles){
      // collectOnly returns geometric depths and weights, independent of dt.
      const hit=projectCapsules(surface,segments,surface.zeroInv,1,null,true);
      requireValue(!hit.uncertain,'uncertain continuous contact');
      for(const w of hit.witnesses.sort((a,b)=>b.depth-a.depth))project(segments[w.a.id],w.aIds,w.weights,w.normal,w.depth,surface.kinematicSurface);
      crossings(surface,segments,project);
    }
    requireValue(Number.isFinite(gap+lengthError),'nonfinite solve');
    if(!pass)Object.assign(metrics,{initialGapM:gap,initialLengthErrorM:lengthError,initialContacts:count});
    Object.assign(metrics,{passes:pass,gapM:gap,lengthErrorM:lengthError,contacts:count});
    verify=gap<=toleranceM&&lengthError<=toleranceM;
    if(audit&&verify)return;
    if(checkpoint){
      const residual=Math.max(gap,lengthError);
      if(!(residual<previousCheckpoint))throw Error('Capture contact: unresolved guide tension or penetration; checked residual stalled');
      previousCheckpoint=residual;
    }
  }
}

export function refineCaptureContact({body,room,state,articles=[],skin}){
  const metrics={},started=performance.now();
  try{
    requireValue(!body.writing&&!room.writing,'in-flight body or scene');
    const {sim,matrix,locks}=body.captureSimulation?.()??{};
    requireValue(sim?.hair?.contact?.project&&matrix?.determinant()>0,'missing enrolled solver');
    const guides=enrolledGuides(sim.hair,locks,state);
    skin??=posedBodySurface(sim,[],PRESETS.wardrobe);
    requireValue(skin.kinematicSurface&&skin.faces.length&&skin.p.length,'missing posed skin');
    const surfaces=[skin,...articles.filter(a=>a.faces.length)];
    const rigid=room.contactShapes(state);
    Object.assign(metrics,{skinTriangles:skin.faces.length,guides:guides.rows.length,
      segments:guides.segments.length,materialSurfaces:surfaces.length-1,sceneShapes:rigid.length});
    solve(guides,surfaces,rigid,matrix,sim.hair,metrics);
    // Carry the measured guide velocity through this zero-time projection.
    // The native groom writes the very same ribbons and fibre atlas read by film.
    for(const {g,p} of guides.rows){
      for(let i=0;i<p.length;i++)g.prev[i]+=p[i]-g.p[i];
      g.p.set(p);
    }
    for(const group of guides.active)uploadCapturedGroom(group,sim.hair);
    body.refreshPresentation();
    return {status:'resolved',metrics};
  }catch(error){
    return {status:'unresolved',reason:error.message,metrics};
  }finally{metrics.elapsedMs=performance.now()-started;}
}
