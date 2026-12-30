// Explicit, reversible two-article selection. No catalogue, stored fit or
// enrolled asset is rewritten. A replacement is prepared off the render
// buffers and published only after an accepted coupled interval.
import {BufferGeometry,BufferAttribute,Color,Vector3,Mesh} from 'three';
import {prepareAssembly} from './textile_shell.js';
import {ivoryPattern} from './ivory-pattern.js';
import {cloudShorts} from './cloud-shorts-pattern.js';
import {assemblePattern} from './sewn-pattern.js';
import {bodyMeasurements,surfaceTriangles} from './pattern-sections.js';
import {auditOutfit,retainAuditEndpoint,unchangedAuditEndpoint} from './outfit-audit.js';
import {posedBodySurface,kinematicSurfaceProjector,posedSkinUnitM} from './textile_kinematic_surface.js';
import {constraints,stepClothSteps,acceptedMaterialSubsteps,acceptedFineHistory,repairLocalMaterialContacts,boundFittedMaterialWork} from './textile_physics.js';
import {kinematicSurfaceContacts,softContacts,projectCapsules,exportContactOrder,contactOrderIdentity,importContactOrder} from './textile_contact.js';
import {runPhysicalSync} from './textile_async.js';
import {shellEnergy} from './textile_shell.js';
import {PRESETS} from './textile_presets.js';
import {worldSurfaces,handContact,runWardrobeAsync} from './wardrobe_textiles.js';
import {checkpointMesh,installCheckpointMesh,encodePhysicalValue,equalPhysicalValue,interactivePatternAnchor} from './host_checkpoint.js';
import {requestFullResolution,inspectPhysicalLOD,recordLOD,wardrobePolicy,crossingSites} from './physical_lod.js';
import {replaceChart,localResolution,trialDense,transferRepresentation,updateAcceptedDense,protectContacts,useFull,reduceDraft,denseBinding,installConstitutiveHistory,checkpointAdaptive,restoreAdaptive,interactiveResolution,interactiveLiftIssues} from './adaptive_garment.js';
import {interactiveSkin,interactiveContactReceipt} from './physical_lod.js';
import {fittedSupport} from './fitted_support.js';
import {focusedSkin} from './focused_skin.js';
import {fittedContactSites,fittedContactTrial,isFittedContactFailure,fittedBodyWitnesses,fittedRefinementReceipt} from './fitted_contact_sites.js';


// During an interactive interval which actually required higher detail,
 // a terminal native rejection is explicit evidence, not unavailable hardware.
 // Permit the existing independent exact CPU solver to try the same retained
 // transaction within its remaining convergence effort. Acceptance remains
 // exclusively the ordinary checked full endpoint.
export function interactiveNativeAlternative(candidate,report,interactive){
 if(!candidate||!interactive)return candidate;
 return async (...args)=>{
   try{return await candidate(...args);}
   catch(error){
     if(!error?.physicalNumericalRejected||error.convergenceExhausted)throw error;
     report.nativeRejectedFallback={reason:String(error.message),detail:error.detail};
     return null;
   }
 };
}
export const outfitKey='Custom~Ivory~CloudSweaterShorts';
export const patternVersion='ivory-cloud/1';
export function withOutfitPattern(state,enabled=true){
  if(state.outfit!==outfitKey)throw RangeError('Pattern is specific to Ivory and CloudSweaterShorts');
  if(state.outfitPatternVersion!=null&&state.outfitPatternVersion!==patternVersion)
    throw RangeError('Another construction version is already selected');
  const next={...state};
  if(enabled)next.outfitPatternVersion=patternVersion;
  else delete next.outfitPatternVersion;
  return next;
}
export const selected=(state,key)=>state.outfitPatternVersion===patternVersion&&
  state.outfit===outfitKey&&key===outfitKey&&state.action!=='change'&&!state.motor?.layer;
const unit=.0024;
function measureSource(it){
  const array=it.fitOriginalSource??it.source;
  const positions=Array.from({length:array.length/3},(_,i)=>Array.from(array.subarray(i*3,i*3+3)));
  let at=0;
  const parts=it.labels.map(([name,faces,n])=>{
    const ps=positions.slice(at,at+n);at+=n;
    const bounds=[0,1,2].map(j=>{
      const v=ps.map(q=>q[j]);return [Math.min(...v),Math.max(...v)];
    });
    return {name,faces,n,bounds};
  });
  if(at!==positions.length)throw RangeError('Incomplete source chart '+it.id);
  const hemY=Math.min(...parts.map(r=>r.bounds[1][0]));
  const result={positions,labels:it.labels,parts,hemY};
  if(it.k==='Lime'){
    const band=parts.find(s=>s.name==='Band'),leg=parts.find(s=>s.name.startsWith('Canvas shorts.'));
    if(!band||!leg)throw RangeError('Unrecognized shorts source');
    // For a periodic rectangular sheet F=2*C*(R-1), V=C*R.
    const columns=leg.n-leg.faces/2,bandCols=band.n-band.faces/2;
    const [bottom,waistY]=band.bounds[1];
    Object.assign(result,{columns,rows:leg.n/columns,bandRows:band.n/bandCols,waistY,bandHeight:waistY-bottom});
  }
  return result;
}
// The flat reference is immutable. This is a contact-constrained initial
// dressing proposal only, before any simulated time or velocity exists.
// Accept improvements against independent actual triangle and thickness
// witnesses, then hand a feasible initial loft to the original dynamic solve.
export function prepareClearAssembly(m,shell,skin,radius,iterations){
  return runPhysicalSync(clearAssemblySteps(m,shell,skin,radius,iterations));
}
function* clearAssemblySteps(m,shell,skin,radius,iterations,shouldYield){
  const dt=1/240,skinTriangles=surfaceTriangles(skin);
  const copy=()=>m.p.map(q=>q.clone());
  const set=points=>{for(let i=0;i<m.p.length;i++){m.p[i].copy(points[i]);m.prev[i].copy(points[i]);}};
  const check=()=>{
    const audit=auditOutfit([m],m.links,skinTriangles);
    const body=kinematicSurfaceContacts([m],constraints,skin,dt,{collectOnly:true}).witnesses.filter(w=>w.depth>0);
    const cloth=softContacts([m],constraints,dt,null,{},null,true).witnesses.filter(w=>w.depth>0);
    const depth=[...body,...cloth].reduce((n,w)=>n+w.depth*w.depth,0);
    return {audit,body,cloth,depth,valid:!audit.body&&!audit.self&&!audit.between&&!body.length&&!cloth.length};
  };
  const origin=copy(),before=check();
  const reference=before,baseline=origin;
  if(!reference.valid){const error=new RangeError('Initial contact placement did not establish a physically clear cut '+JSON.stringify({mesh:m.id,body:reference.audit.body,self:reference.audit.self,between:reference.audit.between,skinThickness:reference.body.length,clothThickness:reference.cloth.length}));error.contactWitnesses=[...reference.body,...reference.cloth];throw error;}
  // Relax actual rest energy, but never accept an unqualified relaxed
  // overlap. The raw cut remains a valid fallback initial loft.
  if(shouldYield?.())yield;
  const placement=prepareAssembly(shell,radius,iterations),relaxed=copy();
  if(shouldYield?.())yield;
  let fraction=1,final=check();
  while(!final.valid&&fraction>Number.EPSILON){
    if(shouldYield?.())yield;
    fraction*=.5;set(baseline.map((q,i)=>q.clone().lerp(relaxed[i],fraction)));final=check();
  }
  if(!final.valid){fraction=0;set(baseline);final=reference;}
  const energy=shellEnergy(shell,1);
  return {...placement,after:energy.membraneJ+energy.bendingJ,relaxationFraction:fraction,contactPasses:0,
    initialCrossings:before.audit.body+before.audit.self+before.audit.between,initialThicknessWitnesses:before.body.length+before.cloth.length,
    maxDressingCorrectionM:Math.max(...m.p.map((q,i)=>q.distanceTo(origin[i])))};
}
export function applyDressingLayout(draft,loft){
  const byId=new Map(loft.panels.map(p=>[p.id,p]));
  for(const panel of draft.panels){
    const next=byId.get(panel.id);
    if(!next||next.p.length!==panel.p.length)throw RangeError('Incompatible dressing chart correspondence');
    panel.p=next.p;
  }
  return draft;
}
export function cutOutfit(sim,skin,axes,body=bodyMeasurements(surfaceTriangles(skin,{coreOnly:true}),0,surfaceTriangles(skin,{armsOnly:true})),placementBody=null){
  return runPhysicalSync(cutSteps(sim,skin,axes,body,placementBody));
}
function* cutSteps(sim,skin,axes,body,placementBody,shouldYield){
  const sources={},cuts={},articles=[],proposals=[];
  for(const [slot,k,draw,id,material] of [
    ['top','Ivory',ivoryPattern,'tops',PRESETS.wardrobe],
    ['bottom','Lime',cloudShorts,'fittedLime',PRESETS.cotton]
  ]){
    if(shouldYield?.())yield;
    const items=sim.list.filter(it=>it.k===k&&it.o.visible);
    if(items.length!==1)throw RangeError('Expected one enrolled '+k+' source');
    const item=items[0],source=measureSource(item);
    sources[slot]=source.parts;
    const draft=draw({body,source,axes:axes[slot]});
    if(placementBody){
      // One stable material cut and a separate current-pose dressing proposal.
      // Position only: the rest UV charts, triangulation, seams, grain and
      // dimensions of the enrolled cut remain byte-identical.
      const loft=draw({body:placementBody,source,axes:axes[slot],placementLayout:draft.layout});
      applyDressingLayout(draft,loft);
    }
    proposals.push({slot,item,draft,id,material,source});
  }
  // Draft every article before expensive assembly/relaxation. An infeasible
  // cut must not repeatedly spend work dressing another valid article.
  for(const {slot,item,draft,id,material,source} of proposals){
    const original=assemblePattern(draft,id,material);
    if(original.faces.length<source.parts.reduce((n,p)=>n+p.faces,0))throw RangeError('Incomplete '+slot+' resolution');
    if(shouldYield?.())yield;
    const referenceShell=constraints(original),referencePlacement=yield* clearAssemblySteps(original,referenceShell,skin,2*original.material.thickness,36,shouldYield);
    let m=original,dense=original,binding,shell=referenceShell,placement=referencePlacement;
    const extra=new Map(),attempts=[];
    // Only a fresh unadvanced garment may be relaxed on a different chart.
    // Never use this initial dressing path to recut an accepted live state.
    if(sim.wardrobeTextiles?.adaptiveResolution!==false&&wardrobePolicy(sim.wardrobeTextiles?.physicalAttention).mode==='legacy'){
      let previous=Infinity;
      for(;;){
        if(shouldYield?.())yield;
        let candidate,trial;
        try{
          const reduced=reduceDraft(draft,material,.5,extra);
          candidate=assemblePattern(reduced.draft,id,material);
          if(candidate.faces.length>=original.faces.length)break;
          trial=denseBinding(draft,reduced,candidate,material);
          if(shouldYield?.())yield;
          const c=constraints(candidate),proposal=yield* clearAssemblySteps(candidate,c,skin,2*candidate.material.thickness,36,shouldYield);
          trial.update();const d=trial.dense,dt=1/240;
          const q=auditOutfit([d],d.links,surfaceTriangles(skin));
          const rows=[...kinematicSurfaceContacts([d],constraints,skin,dt,{collectOnly:true}).witnesses,
            ...softContacts([d],constraints,dt,null,{},null,true).witnesses].filter(w=>w.depth>0);
          if(q.body||q.self||q.between||rows.length){const error=new RangeError('Dense initial clearance');error.contactWitnesses=rows;throw error;}
          m=candidate;dense=assemblePattern(draft,id,material);
          for(let i=0;i<dense.p.length;i++){dense.p[i].copy(d.p[i]);dense.prev[i].copy(d.prev[i]);}
          trial.strainSites(true);binding=trial;shell=c;placement=proposal;break;
        }catch(error){
          const rows=error.contactWitnesses??[],added=trial?.protect(rows,extra)??0;
          attempts.push({reason:error.message,witnesses:rows.length,added});
          sim.wardrobeTextiles?.observeAdaptive?.({id,stage:'initial-refinement',...attempts.at(-1)});
          // A local repair must reduce the actual witness population. If
          // it does not, the proven full chart is the physical fallback.
          if(!added||rows.length>=previous)break;
          previous=rows.length;
        }
      }
    }
    if(shell.inv.some(w=>!Number.isFinite(w)||w<=0))throw RangeError('Unsupported or pinned node');
    const group={id,p:new Float32Array(3*dense.p.length),lookup:dense.p.map((_,i)=>({m:dense,i}))};
    for(const q of [m,dense]){q.fitAxes=axes[slot].slice();q.anchored=false;}
    articles.push({m,dense,draft,extra,binding,inv:shell.inv,group,item,slot,initialAttempts:attempts,fullInitial:original});
    sim.wardrobeTextiles?.observeAdaptive?.({id,stage:'initial-ready',faces:m.faces.length,visualFaces:dense.faces.length});
    cuts[slot]={placement,measurements:draft.measurements??draft.panels.map(q=>q.measurements).filter(Boolean),
      joins:m.joins.map(({name,marks,lengths,slack})=>({name,lengths,marks:marks.length,slack})),panels:m.ranges};
  }
  const {hemY,waistY}=measureSource(articles[1].item);
  const tapes={};
  for(const [key,y,region] of [['waist',waistY,'hip'],['hip',(waistY+hemY)/2,'hip'],
    ['thighA',hemY,'left'],['thighB',hemY,'right'],['chest',cuts.top.measurements.side,'torso']]){
    const {rx,rz,circumference}=body.section(y,region);
    tapes[key]={y,width:2*rx,depth:2*rz,circumference};
  }
  return {articles,measurements:{sources,axes,cuts,tapes}};
}

export function displayPattern(article){
  const {m,item,slot,group}=article,geo=new BufferGeometry(),mat=item.o.material.clone();
  geo.userData.solvedGarment=true;
  const pos=new BufferAttribute(new Float32Array(3*m.p.length),3);
  geo.setAttribute('position',pos);geo.setIndex(m.faces.flat());
  const colors=new BufferAttribute(new Float32Array(pos.array.length),3);
  const original=item.o.geometry.attributes.color;
  const c=new Color(),trim=new Color('#f9f4ea');
  const points=item.fitOriginalSource??item.source;
  if(slot==='bottom'){
    mat.map=null;mat.color.set(0xffffff);mat.roughness=m.material.roughness;
    mat.userData.roomDye=true;mat.userData.textile=m.material.name;
    for(const [i,q] of m.p.entries()){
      c.set('#475c70');
      if(q.y>.914)c.lerp(trim,.70);
      c.multiplyScalar(1+.028*Math.sin(q.x*362+q.y*1041+q.z*793));
      colors.setXYZ(i,c.r,c.g,c.b);
    }
  }else if(original){
    // Transfer dye once from the nearest enrolled material samples.
    for(const [i,q] of m.p.entries()){
      let best=Infinity,k=0;
      for(let j=0;j<points.length;j+=3){
        const r=(points[j]-q.x)**2+(points[j+1]-q.y)**2+(points[j+2]-q.z)**2;
        if(r<best){best=r;k=j/3;}
      }
      colors.setXYZ(i,original.getX(k),original.getY(k),original.getZ(k));
    }
  }
  if(slot==='bottom'||original){geo.setAttribute('color',colors);mat.vertexColors=true;}
  const label=(name)=>name.startsWith('ivory-strap-')?'Strap.'+name.at(-1):
    name.startsWith('ivory-binding')?'Bound edge':name.startsWith('cloud-waist')?'Elastic waist':name;
  const source=Float32Array.from(m.p.flatMap(q=>q.toArray()));
  const labels=m.ranges.map(row=>[label(row.panel),row.count,0]);
  // Render indices are welded. Give fit sensing explicit material addresses
  // instead of pretending each chart has disjoint vertices.
  const regions=m.ranges.map(({start,count,panel})=>({label:label(panel),
    ids:Array.from(new Set(m.faces.slice(start,start+count).flat()))}));
  let originalState;
  function draw(){
    for(let i=0;i<m.p.length;i++){
      const p=m.p[i];p.toArray(pos.array,3*i);
      group.p[3*i]=p.x/unit;group.p[3*i+1]=p.y/unit;group.p[3*i+2]=p.z/unit;
    }
    pos.needsUpdate=true;geo.boundingBox=geo.boundingSphere=null;geo.computeVertexNormals();
    if(originalState)return;
    const o=item.o;
    // The solver already produces posed rig-local vertices. A replacement
    // SkinnedMesh would skin those vertices again and require nonexistent
    // skinIndex/skinWeight attributes. Render the actual accepted cloth as
    // an ordinary Mesh in the same native frame; restore the enrolled
    // source object before the next body update.
    const view=new Mesh(geo,mat);view.name=o.name;view.position.copy(o.position);
    view.quaternion.copy(o.quaternion);view.scale.copy(o.scale);view.matrix.copy(o.matrix);
    view.matrixAutoUpdate=o.matrixAutoUpdate;view.layers.mask=o.layers.mask;
    view.castShadow=o.castShadow;view.receiveShadow=o.receiveShadow;view.renderOrder=o.renderOrder;
    view.userData={...o.userData};view.visible=o.visible;o.parent.add(view);
    originalState={o,visible:o.visible,view,labels:item.labels,source:item.source,freeWorld:item.freeWorld};
    o.visible=false;Object.assign(item,{o:view,labels,source,freeWorld:group.p,sewn:{m,regions}});
  }
  function restore(){
    if(!originalState)return;
    const {o,visible,view,...old}=originalState;view.removeFromParent();o.visible=visible;
    Object.assign(item,{o,...old});delete item.sewn;
    originalState=null;
  }
  return {draw,restore,dispose(){restore();geo.dispose();mat.dispose();}};
}

function collisionStep(skin){return kinematicSurfaceProjector(skin,constraints);}
export function physicalReadings(meshes){
  return meshes.map(m=>{
    const s=constraints(m),energy=shellEnergy(s,m.stepSeconds??1/45);
    let peak=0,opening=0;
    let peakPanel,peakShear=0;
    const extensions={};
    for(const t of s.tris){
      const panel=m.faceCharts.get(t.face).panel;
      const e=Math.max(0,t.e[0],t.e[1]);
      if(e>peak){peak=e;peakPanel=panel;}
      peakShear=Math.max(peakShear,Math.abs(t.e[2]));
      extensions[panel]=Math.max(extensions[panel]??0,e);
    }
    for(const join of m.joins)for(const [a,b] of join.marks)
      opening=Math.max(opening,m.p[a].distanceTo(m.p[b])-join.slack);
    return {id:m.id,nodes:m.p.length,faces:m.faces.length,massKg:s.inv.reduce((v,w)=>v+1/w,0),
      ...energy,peakExtension:peak,peakPanel,peakShear,extensions,excessSeamGapM:opening,
      skinNodes:m.contactNodes['resident-surface']?.size??0,forceEstimateN:m.contactEstimate?.forceN??0,contactEstimate:m.contactEstimate};
  });
}
// Draft the sewn material from immutable enrolled source coordinates;
// current kinematic skin remains the independent physical contact oracle.
export function enrolledMeasurementBlock(sim,surface){
  const core=[],arms=[];
  for(const {it,ix,n} of surface.skinTopology){
    if(/^(Head|Face|Eye|Hair)/i.test(it.k))continue;
    const source=it.source;
    if(!source||source.length!==n*3)throw RangeError('No immutable enrolled body coordinates');
    const target=/^(Arms|Hand|Finger)/i.test(it.k)?arms:core;
    for(let i=0;i<ix.length;i+=3)target.push([0,1,2].map(j=>Array.from(source.subarray(3*ix[i+j],3*ix[i+j]+3))));
  }
  return bodyMeasurements(core,0,arms);
}
export function patternWear(sim){
  const contact=sim.contact15;
  let built,prior,surface,signature,block,version=0,checkpointRevision=0;
  function clearHands(){
    if(contact.holds)for(const side of ['L','R'])contact.holds[side]=null;
    contact.hitCount=0;contact.reports={};
  }
  const groups=()=>built.articles.map(a=>a.group);
  function restore(){for(const a of built?.articles??[])a.view?.restore();}
  function release(){
    if(built){clearHands();contact.pointer=null;}
    for(const a of built?.articles??[]){a.view?.dispose();contact.live.delete(a.group.id);}
    built=signature=prior=surface=null;version++;
  }
  function publish(){
    checkpointRevision++;
    for(const a of built.articles){
      updateAcceptedDense(a);
      a.view??=displayPattern({...a,m:a.dense});a.view.draw();
      contact.live.set(a.group.id,{p:a.group.p,seen:contact.clock});
    }
  }
  function full(a,reason,report){
    if(!useFull(a))return false;
    a.inv=constraints(a.m).inv;
    report.adaptive.push({id:a.m.id,reason,faces:a.m.faces.length});
    return true;
  }
  function reduced(a,report,reason){
    const candidate=transferRepresentation(a.draft,a.dense,.5,a.extra);
    if(!candidate)return false;
    replaceChart(a,{m:candidate.m,binding:candidate.binding});
    report.adaptive.push({id:a.m.id,reason,faces:a.m.faces.length,positionError:candidate.positionError,historyError:candidate.historyError});
    return true;
  }
  function denseTrial(){
    // Candidate projection is separate from the committed dense material.
    // Never publish or refine from a rejected trial.
    return built.articles.map(trialDense);
  }
  function denseWitnesses(ms,dt,{active=false}={}){
    return [...kinematicSurfaceContacts(ms,constraints,surface,dt,{collectOnly:true,collectActive:active}).witnesses,
      ...softContacts(ms,constraints,dt,null,{},null,true,active).witnesses];
  }
  function interactiveDenseIssues(dt){
    const dense=denseTrial();
    const issues=interactiveLiftIssues(built.articles);
    // First address the measured local tangent-lift discrepancy. If that
    // is already invalid, no expensive contact calculation on the corrupt
    // candidate is useful. Re-evaluate after rollback and physical refinement.
    if(issues.size)return issues;
    // Interactive physics intentionally approximates the swept thickness
    // law. Its authored visual surface may not cross actual skin or itself.
    // Exact static triangle intersections record every implicated original
    // material address, not just the diagnostic sample.
    const audit=auditOutfit(dense,dense.flatMap(m=>m.links),surfaceTriangles(surface),{collectSites:true});
    for(const a of built.articles){
      const m=a.binding?.dense??a.m,ids=audit.materialSites.get(m.id);
      if(ids?.size)issues.set(a,ids);
    }
    if(issues.size)return issues;
    if(built.articles.some(a=>a.binding)){
      const ms=built.articles.map(a=>a.m);
      const coarse=auditOutfit(ms,ms.flatMap(m=>m.links),surfaceTriangles(surface),{collectSites:true});
      for(const a of built.articles){
        const faces=coarse.materialFaces.get(a.m.id);
        if(!faces?.size)continue;
        issues.set(a,a.binding?a.binding.sourceSitesForFaces(faces):coarse.materialSites.get(a.m.id));
      }
    }
    return issues;
  }
  const copyLinks=(links,saved)=>{
    if(links.length!==saved.length)throw RangeError('Wardrobe seam count changed');
    for(const [i,link] of links.entries())for(const k of ['forceEstimateN','slipM','strain']){
      if(saved[i][k]===undefined)delete link[k];else link[k]=saved[i][k];
    }
  };
  function captureDurable(){
    if(!built||!prior||!api.report?.accepted||!api.report.result?.checked||api.report.result.unresolvedJ!==0)return null;
    const addresses=new Uint32Array(surface.p.length);
    for(const [key,i] of surface.global)addresses[i]=key;
    // Store the exact original cut, not a re-measured posed cross section.
    const entries=built.articles.map(a=>{
      const material=Object.keys(PRESETS).find(k=>PRESETS[k]===a.dense.material);
      if(!material)throw RangeError('Unbound enrolled material identity');
      const {panels,seams,layout}=a.draft;
      return {slot:a.slot,itemId:a.item.id,itemKey:a.item.k,material,
        draft:{panels:panels.map(({id,p,uv,faces,material})=>({id,p,uv,faces,material})),seams,layout},
        physical:checkpointMesh(a.m),links:a.m.links,adaptive:checkpointAdaptive(a,checkpointMesh),
        world:a.world&&{frame:a.world.frame,rejected:a.world.rejected,lastMatrix:a.world.lastMatrix,mesh:checkpointMesh(a.world.mesh)}};
    });
    return {format:'wardrobe-physical/1',signature,version,report:api.report,entries,addresses,
      positions:surface.p,previous:surface.prev,prior,skinOrder:exportContactOrder(surface)};
  }
  // A chart's dense surface is derived from the current coarse material.
  // Keep authored construction and binding once per actual immutable chart.
  let interactiveAnchor=null,interactiveAnchorRefs=null;
  function captureInteractive(){
    // The static/dynamic codec is lossless independently of numerical
    // solver quality. Preserve a genuinely accepted full unbound fallback
    // without serializing its immutable authored geometry every frame.
    const accepted=api.report?.accepted&&api.report.result?.checked===true&&api.report.result.unresolvedJ===0;
    const full=accepted&&api.report.audit?.body===0&&api.report.audit.self===0&&api.report.audit.between===0&&built?.articles.every(a=>!a.binding&&a.m===a.dense);
    const interactive=accepted&&api.report.quality==='interactive-position'&&(api.report.fittedSurface||built?.articles.every(a=>a.binding));
    if(!built||!prior||!(full||interactive)) {
      interactiveAnchor=interactiveAnchorRefs=null;return null;
    }
    const refs=[surface.faces,contactOrderIdentity(surface),...built.articles.flatMap(a=>{
      const w=a.world?.mesh;
      return [a.binding,a.draft,a.m.faces,a.dense.faces,a.binding?null:contactOrderIdentity(a.m),
        w,a.world?.scale,w?.revision,w?.faces,w?.uv,w?.faceCharts,w?.referenceP,w?.material,w?.creases,w?contactOrderIdentity(w):null];
    })];
    if(!interactiveAnchorRefs||refs.length!==interactiveAnchorRefs.length||refs.some((v,i)=>v!==interactiveAnchorRefs[i])){
      const full=captureDurable();
      interactiveAnchor=JSON.stringify(encodePhysicalValue(interactivePatternAnchor(full)));
      interactiveAnchorRefs=refs;
    }
    // Store one copy when the accepted source Map has precisely the same XYZ
    // as its addressed surface, retaining its exact iteration order.
    const priorAddresses=new Uint32Array(prior.size);let n=0,shared=prior.size===surface.global.size;
    for(const [key,v] of prior){
      const q=surface.p[surface.global.get(key)];
      if(!q||!Object.is(v.x,q.x)||!Object.is(v.y,q.y)||!Object.is(v.z,q.z)||!Number.isSafeInteger(key)||key<0||key>0xffffffff){shared=false;break;}
      priorAddresses[n++]=key;
    }
    // Current posed XYZ is already present bit-for-bit in the native skin
    // buffer. The previous accepted endpoint also originated as Float32
    // kit units. Preserve only verified reversible representations; any
    // unusual history retains its complete original physical coordinates.
    const nativeB=sim.fabric?.B,previousF32=new Float32Array(3*surface.p.length),unit=posedSkinUnitM;
    let nativeExact=nativeB instanceof Float32Array,previousExact=true,anchorOrder=shared;
    for(const [key,i] of surface.global){
      const p=surface.p[i],q=surface.prev[i];
      if(anchorOrder&&priorAddresses[i]!==key)anchorOrder=false;
      const k=12*key;
      if(nativeExact&&(!Object.is(p.x,nativeB[k]*unit)||!Object.is(p.y,nativeB[k+1]*unit)||!Object.is(p.z,nativeB[k+2]*unit)))nativeExact=false;
      const x=Math.fround(q.x/unit),y=Math.fround(q.y/unit),z=Math.fround(q.z/unit);
      previousF32[3*i]=x;previousF32[3*i+1]=y;previousF32[3*i+2]=z;
      if(!Object.is(q.x,x*unit)||!Object.is(q.y,y*unit)||!Object.is(q.z,z*unit))previousExact=false;
    }
    const patch={format:'wardrobe-interactive-pattern/1',signature,version,report:api.report,
      ...(nativeExact?{skinNativeUnitM:unit}:{positions:surface.p}),
      ...(previousExact?{skinPreviousF32:previousF32,skinPreviousUnitM:unit}:{previous:surface.prev}),
      ...(shared?(anchorOrder?{priorAddressOrder:'anchor'}:{priorAddresses}):{prior}),
      entries:built.articles.map(a=>({physical:checkpointMesh(a.m,{includeTopology:!!a.binding,includeOrder:!!a.binding}),links:a.m.links,
        adaptive:{...(a.lod&&{lod:a.lod}),extra:a.extra,contactActive:a.contactActive,refineRoom:a.refineRoom},
        world:a.world&&{frame:a.world.frame,rejected:a.world.rejected,lastMatrix:a.world.lastMatrix,mesh:checkpointMesh(a.world.mesh,{includeTopology:false,includeOrder:false})}}))};
    return {anchor:interactiveAnchor,patch};
  }
  function restoreDurable(row,axes,reuse=null){
    if(row?.format!=='wardrobe-physical/1'||row.signature!==JSON.stringify(axes)||!row.entries?.length||
       !(row.addresses instanceof Uint32Array)||row.addresses.length!==surface.p.length||row.positions?.length!==surface.p.length||
       row.previous?.length!==surface.p.length||!(row.prior instanceof Map)||
       !row.report?.accepted||!row.report.result?.checked||row.report.result.unresolvedJ!==0)
      throw RangeError('Invalid exact durable wardrobe checkpoint');
    for(const [key,i] of surface.global)if(row.addresses[i]!==key)throw RangeError('Durable skin address changed');
    // A physical checkpoint restores its exact charts and histories first.
    // Do not run initial dressing, re-cut, adaptive selection, or the solver.
    if(reuse&&reuse.articles.length!==row.entries.length)throw RangeError('Capture inventory changed');
    const articles=row.entries.map((e,i)=>{
      const items=sim.list.filter(it=>it.o.visible&&it.id===e.itemId&&it.k===e.itemKey);
      if(items.length!==1||!PRESETS[e.material]||!axes[e.slot])throw RangeError('Durable wardrobe identity changed');
      let a=reuse?.articles[i];
      if(a){
        if(a.item!==items[0]||a.slot!==e.slot||a.dense.id!==e.physical.topology.id||
           a.dense.material!==PRESETS[e.material]||!equalPhysicalValue(a.draft,e.draft))
          throw RangeError('Capture material addresses changed');
        delete a.world;
      }else{
        const dense=assemblePattern(e.draft,e.physical.topology.id,PRESETS[e.material]);
        const group={id:dense.id,p:new Float32Array(3*dense.p.length),lookup:dense.p.map((_,i)=>({m:dense,i}))};
        a={m:dense,dense,draft:e.draft,extra:new Map(),binding:null,group,item:items[0],slot:e.slot};
      }
      const {dense}=a;
      // Preserve the exact flat material fit metadata before topology check.
      dense.fitAxes=axes[e.slot].slice();dense.anchored=false;
      restoreAdaptive(a,e.adaptive,installCheckpointMesh,copyLinks);
      copyLinks(a.m.links,e.links);installCheckpointMesh(a.m,e.physical);a.inv=constraints(a.m).inv;
      if(e.world===null)a.world=null;
      if(e.world){
        worldSurfaces([a],e.world.lastMatrix,e.world.frame,()=>false);
        installCheckpointMesh(a.world.mesh,e.world.mesh);a.world.rejected=e.world.rejected;
      }
      return a;
    });
    built={articles};version=row.version;api.report=row.report;
    for(let i=0;i<surface.p.length;i++){
      surface.p[i].copy(row.positions[i]);surface.prev[i].copy(row.previous[i]);
    }
    surface.source=prior=row.prior;surface.sweepRevision={};
    if(!row.skinOrder&&!row.interactiveCompact)throw RangeError("Durable posed-skin contact order unavailable");
    importContactOrder(surface,{inv:surface.zeroInv??=surface.p.map(()=>0)},row.skinOrder);
    publish();
    // The capture host performs one complete readback after the pose,
    // native buffers, controller and scene have all been installed.
    if(reuse)return;
    // Re-read the exact working state before accepting custody; readback
    // compares topology, previous state, contact order, fine history and
    // adaptive binding, not just the displayed vertices.
    let actual=encodePhysicalValue(captureDurable()),expected;
    if(row.interactiveCompact){
      // Dense positions/velocity/contact display are lifted from the exact
      // coarse state. Other material and full native histories remain exact.
      const expectedFull={...row};delete expectedFull.interactiveCompact;
      expectedFull.entries=expectedFull.entries.map((e,i)=>e.adaptive?.fine?({...e,adaptive:{...e.adaptive,fine:{
        ...e.adaptive.fine,links:built.articles[i].dense.links,mesh:{...e.adaptive.fine.mesh,values:{...e.adaptive.fine.mesh.values,
          ...Object.fromEntries(['p','prev','stepSeconds','contacts','contactNodes','contactEstimate','tension'].map(k=>[k,built.articles[i].dense[k]]))}}}}}):e);
      expected=encodePhysicalValue(expectedFull);
    }else expected=encodePhysicalValue(row);
    if(!equalPhysicalValue(actual,expected)){
      const diff=(a,b,path='pattern')=>{
        if(Object.is(a,b))return null;
        if(!a||!b||typeof a!=='object'||typeof b!=='object')return path;
        for(const k of new Set([...Object.keys(a),...Object.keys(b)])){
          if(!Object.hasOwn(a,k)||!Object.hasOwn(b,k))return path+'.'+k;
          const d=diff(a[k],b[k],path+'.'+k);if(d)return d;
        }return null;
      };
      throw RangeError('Durable wardrobe readback differs at '+diff(actual,expected));
    }
  }
  const api={restore,release,
    checkpointAdaptive,restoreAdaptive,
    // A private cold destination must mount the two actual solved Mesh
    // children before the host verifies its pose traversal. Bind directly
    // from the accepted cut without running a first-wear interval.
    mountCapture(axes,row){
      release();
      signature=JSON.stringify(axes);
      surface=posedBodySurface(sim,[],PRESETS.wardrobe);
      restoreDurable(row,axes);
    },
    restoreCapture(row){
      if(!built||!surface||!signature)throw RangeError('Unbound capture pattern');
      restoreDurable(row,JSON.parse(signature),built);
    },
    requestFullResolution:()=>requestFullResolution(api),
    inspectPhysicalLOD:()=>inspectPhysicalLOD(api),
    get articles(){return built?.articles??[];},get checkpointRevision(){return checkpointRevision;},captureDurable,captureInteractive,
    reject(error){
      clearHands();
      Object.assign(api.report,{accepted:false,rejected:true,error:error.message});
      // A rejected proposal must not replace either accepted velocity sample.
      if(prior)for(const a of built.articles)a.view?.draw();
    },
    surfaces(matrix){return worldSurfaces(api.articles,matrix,version,(generation,apply)=>{
      if(generation!==version||!built||api.report?.rejected)return false;
      const ms=api.articles.map(a=>a.m);
      const old=ms.map(m=>[m.p.map(q=>q.clone()),m.prev.map(q=>q.clone())]);
      // Coupled room contact must not use approximate load propagation.
      const active=built.articles.filter(a=>a.binding&&Object.values(a.world?.mesh?.contactNodes??{}).some(n=>n.size));
      const unresolved=active.filter(a=>!a.lod||Object.values(a.world.mesh.contactNodes)
        .some(nodes=>[...nodes].some(i=>!a.lod.required.has(a.binding.sourceIndex[i]))));
      if(unresolved.length){for(const a of unresolved)a.refineRoom=true;return false;}
      let qualified=false;
      try{
        apply();
        if(api.report?.quality==='interactive-position'){
          if(api.report.fittedSurface){
            const audit=auditOutfit(ms,ms.flatMap(m=>m.links),surfaceTriangles(surface),{collectSites:true});
            api.report.roomApproximation={accepted:!audit.materialSites.size,mode:'fitted-vertex-body',body:audit.body,self:audit.self,between:audit.between};
            if(audit.materialSites.size)return false;
            qualified=true;publish();return true;
          }
          const policy=api.report.lod,proxy=interactiveSkin(surface,policy.skinSpacingM);
          const measured=interactiveContactReceipt(ms,proxy,[],api.report.dt,{constraints,kinematicSurfaceContacts,softContacts,projectCapsules},policy.skinSpacingM);
          api.report.roomApproximation=measured;
          if(!measured.accepted)return false;
          const issues=interactiveDenseIssues(api.report.dt);
          if(issues.size){
            for(const [a,ids] of issues){
              if(a.lod)a.lod={...a.lod,integrity:new Set([...(a.lod.integrity??[]),...ids])};
              a.refineRoom=true;
            }
            api.report.roomIntegrity=Array.from(issues,([a,ids])=>({id:a.m.id,sites:ids.size}));
            return false;
          }
          for(const a of built.articles)a.chordQualification={mesh:a.m,body:prior};
          qualified=true;publish();return true;
        }
        const dense=denseTrial();
        const check=auditOutfit(dense,dense.flatMap(m=>m.links),surfaceTriangles(surface));
        const witnesses=built.articles.some(a=>a.binding)?denseWitnesses(dense,api.report.dt):[];
        const affected=crossingSites(built.articles,check,false,witnesses);
        if(check.body||check.self||check.between||affected.size){
          for(const [a,ids] of affected){
            a.refineRoom=true;
            if(a.lod)a.lod={...a.lod,pending:new Set([...(a.lod.pending??[]),...ids])};
          }
          api.report.roomRejection=check;
          return false;
        }
        qualified=true;
      }finally{
        if(!qualified)for(const [j,m] of ms.entries())for(let i=0;i<m.p.length;i++){
          m.p[i].copy(old[j][0][i]);m.prev[i].copy(old[j][1][i]);
        }
      }
      publish();return true;
    });},
    step(axes,dt,origin){return runPhysicalSync(api.steps(axes,dt,origin));},
    stepAsync(axes,dt,origin,localPhysicalCandidate){return runWardrobeAsync(due=>api.steps(axes,dt,origin,localPhysicalCandidate,due));},
    *steps(axes,dt,origin,localPhysicalCandidate,shouldYield){
      const attention=sim.wardrobeTextiles?.physicalAttention??{};
      const policy=wardrobePolicy(attention,api);
      if(sim.wardrobeTextiles?.adaptiveResolution===false)policy.mode='full';
      const key=JSON.stringify(axes);
      const previousRefinement=key===signature&&api.report?.accepted?api.report.fittedContactRefinement:null;
      const report=api.report={accepted:false,rejected:true,dt,adaptive:[],lod:{...policy}};
      if(key!==signature){release();signature=key;}
      const start=performance.now();
      surface=posedBodySurface(sim,[],PRESETS.wardrobe,prior,surface);
      if(shouldYield?.())yield;
      if(origin?.format==='wardrobe-physical/1'){
        // The exact accepted parent may be restored after a rejected
        // trial even when its authored binding is already mounted.
        try{restoreDurable(origin,axes,built??null);}catch(error){release();throw error;}
        return;
      }
      const interactive=policy.mode==='interactive';
      let skin=(!interactive||!built||!prior)?surfaceTriangles(surface):null;
      if(!built){
        // Retain the enrolled measurement block across posture changes,
        // opt-out and grading. Always validate against the current pose.
        block??=enrolledMeasurementBlock(sim,surface);
        built=yield* cutSteps(sim,surface,axes,block,bodyMeasurements(surfaceTriangles(surface,{coreOnly:true}),0,surfaceTriangles(surface,{armsOnly:true})),shouldYield);
        api.measurements=built.measurements;
      }
      let meshes=built.articles.map(a=>a.m),links=meshes.flatMap(m=>m.links);
      const audit=()=>auditOutfit(meshes,links,skin);
      if(!prior){
        if(built.articles.some(a=>a.binding)){
          const ds=denseTrial(),raw=audit(),d=auditOutfit(ds,ds.flatMap(m=>m.links),skin);
          if(raw.body||raw.self||raw.between||d.body||d.self||d.between||denseWitnesses(ds,dt).some(w=>w.depth>0)||denseWitnesses(meshes,dt).some(w=>w.depth>0)){
            for(const a of built.articles)if(a.binding){
              a.m=a.dense=a.fullInitial;a.binding=null;a.inv=constraints(a.m).inv;
              a.group.lookup=a.m.p.map((_,i)=>({m:a.m,i}));
              report.adaptive.push({id:a.m.id,reason:'coupled initial full reference',faces:a.m.faces.length});
            }
            meshes=built.articles.map(a=>a.m);links=meshes.flatMap(m=>m.links);
          }
        }
        if(shouldYield?.())yield;
        report.initial=audit();report.initialReadings=physicalReadings(meshes);
        // Collect only. This independent thickness check never corrects a
        // position or changes the work of a future gravity/contact trial.
        const clearance=rows=>rows.reduce((r,w)=>{
          if(w.depth>0){r.count++;r.maximumM=Math.max(r.maximumM,w.depth);}
          return r;
        },{count:0,maximumM:0});
        report.clearance={
          body:clearance(kinematicSurfaceContacts(meshes,constraints,surface,dt,{collectOnly:true}).witnesses),
          cloth:clearance(softContacts(meshes,constraints,dt,null,{},null,true).witnesses)
        };
        report.prepareMs=performance.now()-start;
        sim.wardrobeTextiles?.observePattern?.({stage:'initial',...report});
        if(report.initial.body||report.initial.self||report.initial.between||
           report.clearance.body.count||report.clearance.cloth.count)
          throw RangeError('Initial pattern clearance failure');
      }
      if(!prior)for(const a of built.articles){
        report.adaptive.push({id:a.m.id,reason:'initial qualified representation',faces:a.m.faces.length,attempts:a.initialAttempts});
        delete a.fullInitial;
      }
      if(interactive&&prior){
        // Passive worn material can retain its actual authored curved
        // surface and use the cheaper position law and exact vertex/skin
        // contact. No through-body coarse triangles enter this contact
        // path. Real hand/fabric manipulation still gets higher fidelity.
        const passiveShapes=[],passiveHandles=[];
        handContact(contact,groups(),passiveShapes,passiveHandles,false);
        const activeFabric=passiveHandles.length>0||!!contact.pointer?.hit||
          Object.values(contact.holds??{}).some(Boolean);
        if(!activeFabric){
          const saved=built.articles.map(a=>({m:a.m,binding:a.binding,extra:a.extra,world:a.world,inv:a.inv,lod:a.lod,refineRoom:a.refineRoom}));
          let complete=false;
          try{
            for(const a of built.articles){full(a,'curved fitted material surface',report);delete a.lod;}
            const ms=built.articles.map(a=>a.m),seams=ms.flatMap(m=>m.links);
            const stationarySkin=surface.p.every((v,i)=>v.equals(surface.prev[i]));
            const measuredRefinement=new Map(ms.map(m=>[m,new Set()]));
            const priorRefinement=new Map((previousRefinement?.signature===signature?previousRefinement.articles:[]).map(row=>[row.id,row]));
            // Interactive fitted garments retain full authored curvature.
            // Only skin whose actual swept bounds can reach this material
            // enters contact and endpoint checks; full capture and active
            // manipulation continue on the existing full body surface.
            const fittedTiming=report.fittedTiming={focusMs:0,focusCalls:0,skinContactMs:0,skinContactCalls:0,staticAuditMs:0,staticAuditCalls:0,fittedSupportMs:0,fittedSupportCalls:0,fittedSelectionMs:0,nesting:"fittedSupportMs includes its staticAuditMs and focusMs"};
            const focus=()=>{
              const began=performance.now(),local=attention.policy?.skinLOD===false?surface:focusedSkin(surface,ms,policy.skinSpacingM);
              const prior=report.fittedSkinNeighborhood;
              report.fittedSkinNeighborhood={mode:local===surface?'full-skin':'exact-swept-neighborhood',
                fullFaces:surface.faces.length,checkedFaces:local.faces.length,checkedVertices:local.p.length,
                maxCheckedFaces:Math.max(prior?.maxCheckedFaces??0,local.faces.length)};
              fittedTiming.focusMs+=performance.now()-began;fittedTiming.focusCalls++;return local;
            };
            const staticAudit=(collectBody=false)=>{
              const local=focus(),began=performance.now(),audit=auditOutfit(ms,seams,surfaceTriangles(local),{collectSites:true,collectBody,patchSpacing:policy.spacingM/2});
              fittedTiming.staticAuditMs+=performance.now()-began;fittedTiming.staticAuditCalls++;
              // A local disk certificate is only a geometric proof for
              // this actual trial. Failed patches and cross-patch pairs
              // still run the original exact intersection predicate.
              report.fittedSelfCertificate=audit.patchCertificate;
              if(samplePass)fittedBodyWitnesses(ms,audit,collectBody,measuredRefinement);
              if(local.originalFaces)for(const pair of audit.examples.body)pair.b[1]=local.originalFaces[pair.b[1]];
              return audit;
            };
            let finalAuditReceipt=null;
            const repaired=new Map(ms.map(m=>[m,new Set()]));const velocityContacts=new Map();
            const priorSupport=new Map(ms.map(m=>[m,new Set(m.contactNodes?.['resident-surface']??[])]));
            let samplePass=false;
            function sampledEvidence(m,h,r,selection){
              if(!m.contactEstimate)return;
              m.contactEstimate.forceN+=r.normalImpulseNs/h;
              if(selection&&selection.selected<selection.total)
                Object.assign(m.contactEstimate,{model:'sampled passive support normal impulse / dt',
                  uncertainty:'partial measured contact sites; not a whole-article force estimate',
                  sampledNodes:selection.selected,totalNodes:selection.total});
            }
            function contactProject(ms,h){
              let work=0;
              // The swept body union covers both garments before this
              // pass. Reuse its unchanged geometry across the independent
              // material projections; the endpoint audit refits after.
              const local=focus();
              for(const m of ms){
                const planBegan=performance.now(),selection=samplePass?fittedContactSites(m,constraints(m).neighbors,priorSupport.get(m),policy.skinSpacingM,attention,priorRefinement.get(m.id)):null;
                if(selection)fittedTiming.fittedSelectionMs+=performance.now()-planBegan;
                const began=performance.now(),r=kinematicSurfaceContacts([m],constraints,local,h,{vertexOnly:true,velocityContacts,
                  ...(selection?{verticesByMesh:new Map([[m,selection.sites]])}:{})});
                fittedTiming.skinContactMs+=performance.now()-began;fittedTiming.skinContactCalls++;
                work+=r.workBoundJ;sampledEvidence(m,h,r,selection);
                if(selection){
                  const {sites,...coverage}=selection;
                  (report.fittedSampleContacts??=[]).push({id:m.id,...coverage,measuredContactNodes:velocityContacts.get(m)?.size??0});
                }
              }
              return work;
            }
            function repairFitted(ms,h,start,incoming){
              let workBoundJ=0,count=0,previousSelf=Infinity;
              if(!stationarySkin){
                const began=performance.now(),supported=fittedSupport(ms,start,incoming,velocityContacts,h,policy.passes,surface,constraints,staticAudit);
                 fittedTiming.fittedSupportMs+=performance.now()-began;fittedTiming.fittedSupportCalls++;
                if(supported){
                  finalAuditReceipt=retainAuditEndpoint(ms,supported.result);
                  report.fittedContactAudit={body:supported.result.body,self:supported.result.self,between:supported.result.between,sites:[]};
                  report.fittedSupport={articles:supported.checks,corrected:supported.corrected};
                  return {workBoundJ,count:ms.reduce((n,m)=>n+m.p.length,0)};
                }
              }
              function restoreAffected(audit,expand){
                const selected=new Map();
                for(const m of ms){
                  const ids=audit.materialSites.get(m.id);if(!ids?.size)continue;
                  const old=start.get(m),done=repaired.get(m),local=new Set(),support=new Set(ids);
                  if(expand){const neighbors=constraints(m).neighbors;
                    for(const i of ids)for(const j of neighbors[i])support.add(j);}
                  for(const i of support)if(!done.has(i)){done.add(i);local.add(i);m.p[i].copy(old[i]);m.prev[i].copy(old[i]);count++;}
                  if(local.size)selected.set(m,local);
                }
                return selected;
              }
              for(;;){
                // Restoring a contact patch must not leave its valid
                // neighbors stretching against a fixed repaired edge.
                // Contract only locally unsupported material work, using
                // actual prior geometry and the measured motion/work.
                const workRepair=ms.map(m=>({m,ids:boundFittedMaterialWork(m,start.get(m),incoming.get(m),velocityContacts.get(m),h)}));
                count+=workRepair.reduce((n,r)=>n+r.ids.size,0);
                report.fittedWorkRepair=[...(report.fittedWorkRepair??[]),...workRepair.filter(r=>r.ids.size).map(r=>({id:r.m.id,sites:r.ids.size}))];
                const audit=staticAudit();
                report.fittedContactAudit={body:audit.body,self:audit.self,between:audit.between,sites:Array.from(audit.materialSites,([id,ids])=>[id,ids.size])};
                if(!audit.materialSites.size){finalAuditReceipt=retainAuditEndpoint(ms,audit);return {workBoundJ,count};}
                // First repair invalid original fragments against their
                // proven accepted endpoint. Only if the actual boundary
                // still intersects do we include its incident material ring.
                let selected=restoreAffected(audit,false);
                if(!selected.size)selected=restoreAffected(audit,true);
                if(selected.size){
                  previousSelf=Infinity;
                  // If actual skin coordinates are exactly unchanged, an
                  // original accepted fragment is already a valid body
                  // contact state. Do not displace it again. The complete
                  // static audit still verifies interactions with its new
                  // material neighbors before acceptance.
                  if(!stationarySkin)for(const [m,ids] of selected){
                    const local=kinematicSurfaceContacts([m],constraints,focus(),h,{vertexOnly:true,verticesByMesh:new Map([[m,ids]]),velocityContacts});
                    workBoundJ+=local.workBoundJ;
                    if(m.contactEstimate)m.contactEstimate.forceN+=local.normalImpulseNs/h;
                  }
                  continue;
                }
                // Remaining isolated self/contact intersections are
                // resolved by actual local material impulses. Do not
                // project a severe intersecting trial all over the garment
                // before restoring its known valid physical fragments.
                const self=audit.self+audit.between;
                if(audit.body===0&&self>0&&self<previousSelf){
                  previousSelf=self;
                  const localSites=new Map(ms.flatMap(m=>audit.materialSites.has(m.id)?[[m,audit.materialSites.get(m.id)]]:[]));
                  const local=repairLocalMaterialContacts(ms,seams,h,localSites);
                  workBoundJ+=local.workBoundJ;
                  if(local.normalImpulseNs>0)count+=Array.from(localSites.values()).reduce((n,ids)=>n+ids.size,0);
                  report.fittedLocalSelf=[...(report.fittedLocalSelf??[]),{crossings:self,sites:Array.from(localSites,([m,ids])=>[m.id,ids.size]),normalImpulseNs:local.normalImpulseNs}];
                  continue;
                }
                const error=new RangeError('Actual fitted surface remains intersecting');error.fittedFallback=true;throw error;
              }
            }
            try{
              const solve=performance.now(),profile={};
              function* attempt(sparse){
                samplePass=sparse;
                const mode=report.fittedContactMode=sparse?'attention-sampled-passive':'dense-fitted';
                const began=performance.now();let accepted=false;
                try{const result=yield* stepClothSteps(ms,passiveShapes,seams,[],{dt,passes:policy.passes,interactive:true,passiveFitted:true,
                  shouldYield,profile,physicalContact:contactProject,physicalContactEachSweep:false,interactiveRepair:repairFitted,fittedVelocityContacts:velocityContacts,
                  interactiveEndpoint(){
                    const reused=unchangedAuditEndpoint(finalAuditReceipt,ms);
                    const audit=reused?finalAuditReceipt.audit:staticAudit();
                    report.fittedAuditReused=reused;
                    return {accepted:!audit.materialSites.size,mode:'fitted-vertex-body',body:audit.body,self:audit.self,between:audit.between,
                      repaired:Array.from(repaired,([m,ids])=>({id:m.id,nodes:ids.size}))};
                  }});
                  accepted=true;return result;
                }finally{(report.fittedAttempts??=[]).push({mode,accepted,elapsedMs:performance.now()-began,
                  contacts:report.fittedSampleContacts?.map(x=>({...x})),bodyCrossings:report.fittedContactAudit?.body});}
              }
              const result=yield* fittedContactTrial(attention.policy?.skinLOD!==false,attempt,error=>{
                report.fittedSampleFallback={reason:error.message,contacts:report.fittedSampleContacts,audit:report.fittedContactAudit};
                // stepClothSteps restored the actual parent on failure;
                // only the per-proposal witness/cache records need reset.
                velocityContacts.clear();for(const ids of repaired.values())ids.clear();finalAuditReceipt=null;
                for(const key of ['fittedSampleContacts','fittedWorkRepair','fittedContactAudit','fittedLocalSelf','fittedSupport','fittedAuditReused'])delete report[key];
              });
              report.fittedContactRefinement={signature,articles:ms.map(m=>fittedRefinementReceipt(m,policy.skinSpacingM,priorRefinement.get(m.id),measuredRefinement.get(m)))};
              Object.assign(report,{result,profile,solveMs:performance.now()-solve,quality:'interactive-position',fittedSurface:true,
                readings:ms.map(m=>({id:m.id,nodes:m.p.length,faces:m.faces.length,quality:'interactive-fitted-surface',peakExtension:m.tension,
                  forceEstimateN:m.contactEstimate?.forceN??0,contactEstimate:m.contactEstimate,skinNodes:m.contactNodes?.['resident-surface']?.size??0})),
                handles:0,handleReceipts:[]});
              for(const {m,group} of built.articles){for(const side of ['L','R']){const n=m.contactNodes['hand'+side]?.size??0;if(n){contact.hitCount+=n;contact.reports[group.id]=(contact.reports[group.id]??0)+n;}}contact.total+=m.p.length;}
              prior=surface.source;version++;publish();report.elapsedMs=performance.now()-start;report.rejected=false;report.accepted=true;complete=true;
            }catch(error){
              if(!isFittedContactFailure(error))throw error;
              report.fittedFallback=error.message;
              policy.mode='full';report.lod.mode='full';skin=surfaceTriangles(surface);
            }
          }finally{
            if(!complete)for(const [i,a] of built.articles.entries())Object.assign(a,saved[i]);
            recordLOD(api,report,built.articles);
          }
          if(complete)return;
          // Exact full path owns an actual unresolved contact, without
          // repeating the failed coarse chart or losing accepted history.
        }
      }
      if(interactive&&prior&&policy.mode==='interactive'){
        const saved=built.articles.map(a=>({m:a.m,binding:a.binding,extra:a.extra,world:a.world,inv:a.inv,lod:a.lod,refineRoom:a.refineRoom}));
        const integrity=new Map(built.articles.map(a=>[a,new Set(a.lod?.integrity??[])]));
        let fallback=false,acceptedSkin;
        try{
          // Active native grip/material addresses and local attention keep
          // original support. No dense global cloth-thickness veto in this tier.
          const probeShapes=[],probeHandles=[];
          handContact(contact,groups(),probeShapes,probeHandles,false);
          for(const a of built.articles){
            const sites=new Set(integrity.get(a));
            for(const h of probeHandles)if(h.id===a.group.id)for(const i of h.binding?.f??[])sites.add(i);
            for(const w of projectCapsules(a.dense,probeShapes,constraints(a.dense).inv,dt,null,true,true).witnesses)
              for(const i of w.aIds??[])sites.add(i);
            for(const hit of [contact.pointer?.hit,contact.holds?.L,contact.holds?.R])if(hit?.id===a.group.id)
              for(const {i} of hit.patch)sites.add(i/3);
            // Action-local attention increases detail without attaching a
            // permanent goal or forcing every old skin contact to stay fine.
            for(const {kind,p} of attention.points??[])if(kind==='touch'||kind==='construction'||kind==='intent'){
              for(const [i,q] of a.dense.p.entries())if((q.x-p[0])**2+(q.y-p[1])**2+(q.z-p[2])**2<policy.skinSpacingM**2)sites.add(i);
            }
            if(a.refineRoom){for(const nodes of Object.values(a.world?.mesh?.contactNodes??{}))for(const i of nodes)sites.add(a.binding?a.binding.sourceIndex[i]:i);a.refineRoom=false;}
            if(!interactiveResolution(a,policy.spacingM,sites,report))full(a,'interactive support requires original chart',report);
            if(a.lod)a.lod={...a.lod,integrity:new Set(integrity.get(a))};
          }
          for(;;){
           const ms=built.articles.map(a=>a.m),seams=ms.flatMap(m=>m.links),shapes=[],handles=[];
           // A valid dense lift does not imply its coarse straight
           // collision triangles are valid on a curved body. Do not let
           // a false chord create an impulse and then chase it through
           // dense strain repair. Locate actual crossed material faces
           // against the enrolled skin, before moving any native vertex.
           if(built.articles.some(a=>a.binding&&(a.chordQualification?.mesh!==a.m||a.chordQualification?.body!==prior))){
             acceptedSkin??=surfaceTriangles({...surface,p:surface.prev});
             const audit=auditOutfit(ms,seams,acceptedSkin,{collectSites:true});
             if(audit.materialFaces.size){
               let refined=false;
               for(const [a,local] of integrity){
                 const faces=audit.materialFaces.get(a.m.id);
                 if(!faces?.size)continue;
                 if(!a.binding){fallback=true;continue;}
                 const sites=a.binding.sourceSitesForFaces(faces),before=local.size;
                 for(const i of sites)local.add(i);
                 if(local.size===before){fallback=true;continue;}
                 const wanted=new Set([...(a.lod?.required??[]),...local]);
                 if(interactiveResolution(a,policy.spacingM,wanted,report)&&[...local].every(i=>a.binding.retained.has(i))){
                   a.lod={...a.lod,integrity:new Set(local)};refined=true;
                 }else{
                   // The actual involved surface requires the authored
                   // representation; unrelated articles retain their chart.
                   full(a,'physical chord crossed actual enrolled skin',report);
                   refined=true;
                 }
               }
               report.chordRepairs=[...(report.chordRepairs??[]),{body:audit.body,self:audit.self,between:audit.between,sites:Array.from(audit.materialSites,([id,ids])=>[id,ids.size])}];
               if(fallback||!refined){fallback=true;break;}
               if(shouldYield?.())yield;
               continue;
             }
             report.chordPrecondition={body:audit.body,self:audit.self,between:audit.between,faces:ms.map(m=>m.faces.length)};
           }else report.chordPrecondition={reusedAccepted:true,faces:ms.map(m=>m.faces.length)};
          handContact(contact,groups(),shapes,handles,false);
          for(const h of handles){const a=built.articles.find(a=>a.m.id===h.id);
            if(a?.binding)h.binding.f=h.binding.f.map(i=>{const j=a.binding.retained.get(i);if(j===undefined)throw RangeError('Unresolved interactive grip support');return j;});
          }
          const proxy=interactiveSkin(surface,policy.skinSpacingM),profile={},solve=performance.now();
           let result;
           try{
          result=yield* stepClothSteps(ms,shapes,seams,handles,{dt,passes:policy.passes,interactive:true,adaptive:false,profile,shouldYield,
            physicalContact:collisionStep(proxy),physicalContactEachSweep:true,
            interactiveEndpoint:()=>interactiveContactReceipt(ms,proxy,shapes,dt,{constraints,kinematicSurfaceContacts,softContacts,projectCapsules},policy.skinSpacingM),
             validateEndpoint(){
               const issues=interactiveDenseIssues(dt);
               if(issues.size){const error=new RangeError('Interactive dense material requires local repair');error.integrity=issues;throw error;}
             }});
           }catch(error){
             if(!error.integrity)throw error;
             let progress=false;
             for(const [a,ids] of error.integrity){
               const local=integrity.get(a),before=local.size;
               for(const i of ids)local.add(i);
               if(a.binding&&local.size>before){
                 const sites=new Set([...(a.lod?.required??[]),...local]);
                 if(interactiveResolution(a,policy.spacingM,sites,report)&&[...local].every(i=>a.binding.retained.has(i))){
                   a.lod={...a.lod,integrity:new Set(local)};progress=true;continue;
                 }
               }
               // No finer representable patch: resume the real native
               // material interval from the accepted endpoint, never publish
               // a stretched/penetrating approximation or keep reattempting it.
               fallback=true;
             }
             report.integrityRepairs=[...(report.integrityRepairs??[]),...Array.from(error.integrity,([a,ids])=>({id:a.m.id,sites:ids.size}))];
             if(fallback||!progress){fallback=true;break;}
             if(shouldYield?.())yield;
             continue;
           }
          Object.assign(report,{result,solveMs:performance.now()-solve,profile,quality:'interactive-position',readings:ms.map(m=>({id:m.id,nodes:m.p.length,faces:m.faces.length,quality:'interactive-position',peakExtension:m.tension,forceEstimateN:m.contactEstimate?.forceN??0,skinNodes:m.contactNodes?.['resident-surface']?.size??0})),handles:handles.length,
            handleReceipts:handles.map(h=>({id:h.id,capacityN:h.capacityN,forceEstimateN:h.forceEstimateN,slipM:h.slipM}))});
          for(const {m,group} of built.articles){for(const side of ['L','R']){const n=m.contactNodes['hand'+side]?.size??0;if(n){contact.hitCount+=n;contact.reports[group.id]=(contact.reports[group.id]??0)+n;}}contact.total+=m.p.length;}
          prior=surface.source;for(const a of built.articles)a.chordQualification={mesh:a.m,body:prior};version++;publish();report.elapsedMs=performance.now()-start;report.rejected=false;report.accepted=true;break;
          }
        }finally{
          if(!report.accepted)for(const [i,a] of built.articles.entries())Object.assign(a,saved[i]);
          recordLOD(api,report,built.articles);
        }
        if(!fallback)return;
        // The coarse transaction rolled back before all original chart
        // bindings were restored in finally. Continue the same interval in
        // the established native solver, preserving accepted history.
        policy.mode='full';report.lod.mode='full';report.lod.interactiveFallback=true;
        skin=surfaceTriangles(surface);
      }
      const adaptive=policy.mode==='adaptive';
      const saved=built.articles.map(a=>({m:a.m,binding:a.binding,extra:a.extra,world:a.world,
        inv:a.inv,lod:a.lod,contactActive:a.contactActive,refineRoom:a.refineRoom}));
      try{
      const sites=new Map(built.articles.map(a=>[a,new Set()]));
      const addWitness=(a,w,m)=>{
        for(const [owner,ids] of [[w.a,w.aIds],[w.b,w.bIds]])if(owner===m)
          for(const i of ids)sites.get(a).add(i);
      };
      function adapt(a,reason,force=false){
        if(!localResolution(a,attention,policy,sites.get(a),report,force)){
          full(a,reason,report);
        }
      }
      if(policy.mode==='full'){
        for(const a of built.articles){full(a,'full-resolution request',report);delete a.lod;delete a.m.interactiveRest;}
      }else if(adaptive){
        const probes=[];
        handContact(contact,[],probes,[],!prior);
        const predicted=denseWitnesses(built.articles.map(a=>a.dense),dt,{active:true});
        for(const a of built.articles){
          const set=sites.get(a);
          for(const w of predicted)addWitness(a,w,a.dense);
          for(const w of projectCapsules(a.dense,probes,constraints(a.dense).inv,dt,null,true,true).witnesses)
            addWitness(a,w,a.dense);
          for(const hit of [contact.pointer?.hit,contact.holds?.L,contact.holds?.R])
            if(hit?.id===a.group.id)for(const {i} of hit.patch)set.add(i/3);
          for(const nodes of Object.values(a.m.contactNodes??{}))
            for(const i of nodes)set.add(a.binding?a.binding.sourceIndex[i]:i);
          // A rejected coupled room response retained exact contact sites.
          if(a.refineRoom){
            if(a.lod?.pending){
              for(const i of a.lod.pending)set.add(i);
              const {pending,...remaining}=a.lod;a.lod=remaining;
            }
            for(const nodes of Object.values(a.world?.mesh?.contactNodes??{}))
              for(const i of nodes)set.add(a.binding?a.binding.sourceIndex[i]:i);
            if(!set.size){full(a,'unlocalized room contact',report);a.refineRoom=false;continue;}
            a.refineRoom=false;
          }
          a.contactActive=set.size>0;
          adapt(a,'unrepresentable local motion');
        }
      }else{
      for(const a of built.articles)if(a.lod){full(a,'restore legacy physics',report);delete a.lod;}
      // Stable dense material address is the interface for grasp, pointer
      // and visual pickup. Preserve native force distribution by restoring
      // the exact involved full article before an actual hold or tool touch.
      const probeShapes=[];
      handContact(contact,[],probeShapes,[],!prior);
      const activeNow=new Set();
      for(const a of built.articles){
        const held=[contact.pointer?.hit,contact.holds?.L,contact.holds?.R].some(h=>h?.id===a.group.id);
        if(held||a.refineRoom||projectCapsules(a.dense,probeShapes,constraints(a.dense).inv,dt,null,true,true).witnesses.length)activeNow.add(a);
      }
      for(const a of built.articles)if(!a.binding&&a.contactActive&&!activeNow.has(a)&&sim.wardrobeTextiles?.adaptiveResolution!==false){
        // The actual release boundary is a fresh representation opportunity.
        // A previous endpoint that cannot be represented exactly leaves the
        // full mesh intact until another real contact lifecycle occurs.
        try{reduced(a,report,'contact release representation');}catch{}
      }
      for(const a of built.articles)a.contactActive=activeNow.has(a);
      for(const a of built.articles){
        if(!a.binding)continue;
        if(activeNow.has(a)){full(a,a.refineRoom?'coupled room contact':'native grip/contact',report);a.refineRoom=false;}
      }
      // Preflight actual dense swept body and inter-article contacts. Their
      // original material sites, including incident support, are protected.
      if(shouldYield?.())yield;
      const predicted=built.articles.some(a=>a.binding)?denseWitnesses(built.articles.map(a=>a.dense),dt,{active:true}):[];
      for(const a of built.articles)if(a.binding&&predicted.some(w=>w.a===a.dense||w.b===a.dense)){
        const added=protectContacts(a,predicted);
        if(added){
          try{
            if(!reduced(a,report,'local swept material refinement'))full(a,'exact contact-state transfer',report);
          }catch(error){full(a,'contact representation declined',report);}
        }
        // Body/contact pressure was not equivalent at reduced resolution
        // in the measured loaded trial. Exact native contact takes priority.
        if(a.binding)full(a,'exact active contact response',report);a.contactActive=true;
      }
      }
      report.lod.prepareMs=performance.now()-start;
      sim.wardrobeTextiles?.observeAdaptive?.({stage:'solving',faces:built.articles.map(a=>a.m.faces.length)});
      const solve=performance.now(),profile={};
      // A rejected coarse geometric candidate never advances time. The
      // existing shared solver transaction rolls back the entire interval.
      // Restore the accepted dense state and refine involved articles before
      // replay; no dropped work, changed target, or artificial time step.
      const strainProgress=new Map();
      for(;;){
        if(shouldYield?.())yield;
        meshes=built.articles.map(a=>a.m);links=meshes.flatMap(m=>m.links);
        const shapes=[],handles=[];
        handContact(contact,groups(),shapes,handles,!prior);
        // Pinch testing always uses the dense incident triangles. Only the
        // resulting force addresses cross into the retained physical mesh.
        if(adaptive)for(const h of handles){
          const a=built.articles.find(a=>a.m.id===h.id);
          if(a?.binding)h.binding.f=h.binding.f.map(i=>{
            const j=a.binding.retained.get(i);
            if(j===undefined)throw RangeError('Unresolved grip site');
            return j;
          });
        }
        try{
        const prospectiveHistory=new Map();
        const captureMaterialSubsteps=new Set(built.articles.filter(a=>a.binding).map(a=>a.m.id));
        const deviceFineHistory=new Map(built.articles.filter(a=>a.binding).map(a=>[a.m.id,()=>a.binding.deviceHistoryDescriptor(a.dense)]));
        const qualifiedCandidate=interactiveNativeAlternative(localPhysicalCandidate,report,interactive);
        const receipt=yield* stepClothSteps(meshes,shapes,links,handles,{dt,profile,shouldYield,preferIterations:true,strictLocalWork:true,captureMaterialSubsteps,deviceFineHistory,localPhysicalCandidate:qualifiedCandidate,compactDeviceFineHistory:!sim.wardrobeTextiles?.observeDeviceHistory,
          trace:sim.wardrobeTextiles?.trace,
          physicalContactEachSweep:true,physicalContact:collisionStep(surface),
          validateEndpoint(result){
            Object.assign(report,{result,audit:audit(),readings:physicalReadings(meshes),handles:handles.length});
            if(adaptive&&result.checked&&!result.unresolvedJ&&(report.audit.body||report.audit.self||report.audit.between)){
              const affected=crossingSites(built.articles,report.audit,true);
              for(const [a,ids] of affected)for(const i of ids)sites.get(a).add(i);
              const error=new RangeError('Crossing at the physical endpoint');
              error.refine=[...affected.keys()];throw error;
            }
            if(!result.checked||result.unresolvedJ>0||report.audit.body||report.audit.self||report.audit.between)
              throw RangeError('Unqualified physical interval '+JSON.stringify({checked:result.checked,unresolvedJ:result.unresolvedJ,
                body:report.audit.body,self:report.audit.self,between:report.audit.between}));
            if(!built.articles.some(a=>a.binding))return;
            for(const a of built.articles)if(a.binding){
              const rows=(result.components??[result]).flatMap(c=>c[acceptedMaterialSubsteps]??[]).filter(r=>r.rows.some(m=>m.id===a.m.id));
              if(!rows.length||rows[0].from!==0||rows.at(-1).to!==1||rows.some((r,i)=>i&&r.from!==rows[i-1].to)){
                const e=new RangeError('Incomplete accepted material history');e.refine=[a];throw e;
              }
            }
            const dense=denseTrial(),q=auditOutfit(dense,dense.flatMap(m=>m.links),skin);
            const witnesses=denseWitnesses(dense,dt,{active:true});
            const affected=built.articles.filter(a=>{
              if(!a.binding)return false;
              const m=a.binding.dense,local=sites.get(a);
              const pads=projectCapsules(m,shapes,constraints(m).inv,dt,null,true,true).witnesses;
              if(!adaptive)return q.body||q.self||q.between||pads.length||
                witnesses.some(w=>w.a===m||w.b===m)||Object.values(a.m.contactNodes??{}).some(nodes=>nodes.size);
              let refine=false;
              for(const row of Object.values(q.examples).flat())for(const [id,index] of [row.a,row.b])
                if(id===a.m.id){refine=true;for(const i of m.faces[index])local.add(i);}
              // A load may be accepted only on an original material patch.
              // Missing support or any positive unresolved depth is retried.
              for(const w of [...witnesses,...pads]){
                if(w.a!==m&&w.b!==m)continue;
                const ids=[...(w.a===m?w.aIds:[]),...(w.b===m?w.bIds:[])];
                if(w.depth>0||ids.some(i=>!a.lod.required.has(i))){refine=true;addWitness(a,w,m);}
              }
              for(const nodes of Object.values(a.m.contactNodes??{}))for(const k of nodes){
                const i=a.binding.sourceIndex[k];
                if(!a.lod.required.has(i)){local.add(i);refine=true;}
              }
              return refine;
            });
            if((q.body||q.self||q.between)&&!affected.length)
              throw RangeError('Dense crossing escaped patch attribution');
            const strain=built.articles.filter(a=>a.binding&&!affected.includes(a)).map(a=>({a,rows:a.binding.strainSites()})).filter(x=>x.rows.length);
            if(strain.length){
              const e=new RangeError('Differential strain requires local physical refinement');e.strain=strain;throw e;
            }
            if(affected.length){
              const e=new RangeError('Dense contact requires exact physical resolution');e.refine=affected;throw e;
            }
            for(const a of built.articles)if(a.binding){
              const rows=(result.components??[result]).flatMap(c=>c[acceptedMaterialSubsteps]??[]).flatMap(r=>r.rows.filter(m=>m.id===a.m.id).map(m=>({seconds:r.seconds,p:m.p})));
              const native=(result.components??[result]).map(c=>c[acceptedFineHistory]?.get(a.m.id)).find(Boolean);
              if(!native&&rows.some(r=>!r.p))throw RangeError("Incomplete native fine material history");
              const history=native??a.binding.advanceHistory(a.dense,rows);
              if(native&&sim.wardrobeTextiles?.observeDeviceHistory){
                const reference=a.binding.advanceHistory(a.dense,rows);
                sim.wardrobeTextiles.observeDeviceHistory({id:a.m.id,faces:a.dense.faces.length,substeps:rows.length,
                  maxError:history.reduce((max,v,i)=>Math.max(max,Math.abs(v-reference[i])),0)});
              }
              prospectiveHistory.set(a,history);
            }
          }});
          for(const [a,history] of prospectiveHistory)installConstitutiveHistory(a.dense,history);
          for(const component of receipt.components??[receipt]){delete component[acceptedMaterialSubsteps];delete component[acceptedFineHistory];}
          report.handleReceipts=handles.map(h=>({id:h.id,capacityN:h.capacityN,forceEstimateN:h.forceEstimateN,slipM:h.slipM}));
          break;
        }catch(error){
          if(error.name==='AbortError')throw error;
          if(adaptive&&error.refine?.length===0)throw error;
          if(adaptive&&(error.strain||error.refine)){
            for(const {a,rows=[]} of error.strain??error.refine.map(a=>({a}))){
              for(const w of rows)addWitness(a,w,a.binding.dense);
              const previous=strainProgress.get(a)??-1,n=sites.get(a).size;
              strainProgress.set(a,n);
              if(n>previous&&n>0)adapt(a,'local error transfer declined',true);
              else full(a,'unresolved local error after rollback',report);
            }
            continue;
          }
          if(error.strain){
            for(const {a,rows} of error.strain){
              // Witness references are stable original material chart IDs.
              // Shared integrator has rolled back to accepted physical state.
              const added=a.binding.protect(rows,a.extra),previous=strainProgress.get(a)??Infinity;
              strainProgress.set(a,rows.length);
              try{if(added&&rows.length<previous&&reduced(a,report,'local differential strain'))continue;}catch{}
              full(a,'strain transfer requires original chart',report);
            }
            continue;
          }
          const candidates=error.refine??built.articles.filter(a=>a.binding);
          if(candidates.length){for(const a of candidates){full(a,'rolled-back dense/contact trial: '+error.message,report);if(error.refine)a.contactActive=true;}continue;}
          Object.assign(report,{profile,solveMs:performance.now()-solve,error:error.message});
          throw error;
        }
      }

      report.solveMs=performance.now()-solve;
      report.profile=profile;
      for(const {m,group} of built.articles){
        for(const side of ['L','R']){
          const n=m.contactNodes['hand'+side]?.size??0;
          if(n){
            contact.hitCount+=n;
            contact.reports[group.id]=(contact.reports[group.id]??0)+n;
          }
        }
        contact.total+=m.p.length;
      }
      prior=surface.source;
      version++;publish();
      report.elapsedMs=performance.now()-start;
      report.rejected=false;report.accepted=true;
      }finally{
        if(!report.accepted){
          for(const [i,a] of built.articles.entries())Object.assign(a,saved[i]);
          report.elapsedMs=performance.now()-start;
        }
        recordLOD(api,report,built.articles);
      }
    }
  };
  return api;
}
