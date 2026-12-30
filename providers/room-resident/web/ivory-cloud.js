// Explicit, reversible two-article selection. No catalogue, stored fit or
// enrolled asset is rewritten. A replacement is prepared off the render
// buffers and published only after an accepted coupled interval.
import {BufferGeometry,BufferAttribute,Color,Vector3} from 'three';
import {mountSolvedGeometry} from './solved_geometry.js';
import {prepareAssembly} from './textile_shell.js';
import {ivoryPattern} from './ivory-pattern.js';
import {cloudShorts} from './cloud-shorts-pattern.js';
import {assemblePattern} from './sewn-pattern.js';
import {bodyMeasurements,surfaceTriangles} from './pattern-sections.js';
import {auditOutfit} from './outfit-audit.js';
import {posedBodySurface,kinematicSurfaceProjector} from './textile_kinematic_surface.js';
import {constraints,stepClothSteps,acceptedMaterialSubsteps,acceptedFineHistory} from './textile_physics.js';
import {kinematicSurfaceContacts,softContacts,projectCapsules} from './textile_contact.js';
import {runPhysicalSync} from './textile_async.js';
import {shellEnergy} from './textile_shell.js';
import {PRESETS} from './textile_presets.js';
import {worldSurfaces,handContact,runWardrobeAsync} from './wardrobe_textiles.js';
import {requestFullResolution,inspectPhysicalLOD,recordLOD,wardrobePolicy,crossingSites} from './physical_lod.js';
import {replaceChart,localResolution,trialDense,transferRepresentation,updateAcceptedDense,protectContacts,useFull,installConstitutiveHistory,checkpointAdaptive,restoreAdaptive} from './adaptive_garment.js';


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
  let reference=before,baseline=origin,contactPasses=0;
  // Solve only an unadvanced rest loft. A true surface crossing, a
  // self-intersection, or a saved dynamical state cannot use this path.
  // The minimum mass-norm normal correction keeps the original flat
  // charts, stitch addresses, cut, inverse masses and thickness intact.
  const clean=r=>!r.audit.body&&!r.audit.self&&!r.audit.between&&!r.cloth.length;
  const within=()=>before.valid||m.p.every((p,i)=>p.distanceTo(origin[i])<=radius);
  if(!before.valid&&clean(before)&&!m.stepSeconds&&m.p.every((q,i)=>q.equals(m.prev[i]))){
    for(;contactPasses<iterations&&!reference.valid;){
      if(shouldYield?.())yield;
      for(const w of reference.body){
        const left=w.a===m,idx=left?w.aIds:w.bIds,offset=left?0:w.aIds.length;
        if((left?w.b:w.a)!==skin)continue;
        let denom=0,scale=1;
        for(const [k,i] of idx.entries()){
          denom+=shell.inv[i]*w.weights[offset+k]**2;
          scale=Math.max(scale,m.p[i].length());
        }
        if(!(denom>0))continue;
        // Round away from the excluded surface. The independent
        // postcondition below still requires exactly zero violations.
        const distance=(w.depth+32*Number.EPSILON*scale)/denom;
        for(const [k,i] of idx.entries())
          m.p[i].addScaledVector(w.normal,shell.inv[i]*w.weights[offset+k]*distance);
      }
      if(!within())break;
      set(m.p);
      const trial=check();
      if(!clean(trial)||!(trial.depth<reference.depth))break;
      reference=trial;baseline=copy();contactPasses++;
    }
    set(reference.valid?baseline:origin);
  }
  if(!reference.valid){reference=before;const error=new RangeError('Initial contact placement did not establish a physically clear cut '+JSON.stringify({mesh:m.id,body:reference.audit.body,self:reference.audit.self,between:reference.audit.between,skinThickness:reference.body.length,clothThickness:reference.cloth.length}));error.contactWitnesses=[...reference.body,...reference.cloth];throw error;}
  // Relax actual rest energy, but never accept an unqualified relaxed
  // overlap. The raw cut remains a valid fallback initial loft.
  if(shouldYield?.())yield;
  const placement=prepareAssembly(shell,radius,iterations),relaxed=copy();
  if(shouldYield?.())yield;
  let fraction=1,final=check();
  while((!final.valid||!within())&&fraction>Number.EPSILON){
    if(shouldYield?.())yield;
    fraction*=.5;set(baseline.map((q,i)=>q.clone().lerp(relaxed[i],fraction)));final=check();
  }
  if(!final.valid||!within()){fraction=0;set(baseline);final=reference;}
  const energy=shellEnergy(shell,1);
  return {...placement,after:energy.membraneJ+energy.bendingJ,relaxationFraction:fraction,contactPasses,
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
// The immutable cut is shared by first wear and private checkpoint binding.
// Only a new live garment needs a current-pose loft or an initial solve.
function* enrolledCuts(sim,body,axes,shouldYield){
  for(const [slot,k,draw,id,material] of [
    ['top','Ivory',ivoryPattern,'tops',PRESETS.wardrobe],
    ['bottom','Lime',cloudShorts,'fittedLime',PRESETS.cotton]
  ]){
    if(shouldYield?.())yield null;
    const items=sim.list.filter(it=>it.k===k&&it.o.visible);
    if(items.length!==1)throw RangeError('Expected one enrolled '+k+' source');
    const item=items[0],source=measureSource(item);
    const draft=draw({body,source,axes:axes[slot]});
    yield {slot,draw,id,material,item,source,draft};
  }
}
function denseGroup(dense){
  return {id:dense.id,p:new Float32Array(3*dense.p.length),lookup:dense.p.map((_,i)=>({m:dense,i}))};
}
export function cutOutfit(sim,skin,axes,body=bodyMeasurements(surfaceTriangles(skin,{coreOnly:true}),0,surfaceTriangles(skin,{armsOnly:true})),placementBody=null){
  return runPhysicalSync(cutSteps(sim,skin,axes,body,placementBody));
}
function* cutSteps(sim,skin,axes,body,placementBody,shouldYield){
  const sources={},cuts={},articles=[],proposals=[];
  for(const piece of enrolledCuts(sim,body,axes,shouldYield)){
    if(!piece){yield;continue;}
    const {slot,draw,id,material,item,source,draft}=piece;
    sources[slot]=source.parts;
    if(placementBody){
      // One stable material cut and a separate current-pose dressing proposal.
      // Position only: the rest UV charts, triangulation, seams, grain and
      // dimensions of the enrolled cut remain byte-identical.
      const loft=draw({body:placementBody,source,axes:axes[slot],placementLayout:draft.layout});
      applyDressingLayout(draft,loft);
    }
    proposals.push({slot,item,draft,id,material,source});
  }
  // Draft all articles before expensive assembly/relaxation.
  for(const {slot,item,draft,id,material,source} of proposals){
    const original=assemblePattern(draft,id,material);
    if(original.faces.length<source.parts.reduce((n,p)=>n+p.faces,0))throw RangeError('Incomplete '+slot+' resolution');
    if(shouldYield?.())yield;
    const referenceShell=constraints(original),referencePlacement=yield* clearAssemblySteps(original,referenceShell,skin,2*original.material.thickness,36,shouldYield);
    let m=original,dense=original,binding,shell=referenceShell,placement=referencePlacement;
    const extra=new Map(),attempts=[];
    // A resolution decision must not dress the same body twice. Freeze
    // the qualified dense loft and derive the reduced chart, including
    // its residual frame and previous positions, from that exact state.
    if(sim.wardrobeTextiles?.adaptiveResolution!==false&&wardrobePolicy(sim.wardrobeTextiles?.physicalAttention).mode==='legacy'){
      let previous=Infinity;
      for(;;){
        if(shouldYield?.())yield;
        let trial;
        try{
          const reduced=transferRepresentation(draft,original,.5,extra);
          if(!reduced)break;
          trial=reduced.binding;
          // Check the physical and reconstructed layers independently.
          // Never relax the reduced surface away from the source loft.
          const dt=1/240,triangles=surfaceTriangles(skin);
          for(const layer of [reduced.m,trial.dense]){
            if(shouldYield?.())yield;
            const q=auditOutfit([layer],layer.links,triangles);
            const rows=[...kinematicSurfaceContacts([layer],constraints,skin,dt,{collectOnly:true}).witnesses,
              ...softContacts([layer],constraints,dt,null,{},null,true).witnesses].filter(w=>w.depth>0);
            if(q.body||q.self||q.between||rows.length){
              const error=new RangeError(layer===reduced.m?'Reduced initial clearance':'Dense initial clearance');
              error.contactWitnesses=rows;throw error;
            }
          }
          trial.strainSites(true);m=reduced.m;binding=trial;shell=constraints(m);break;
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
    const group=denseGroup(dense);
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
    if(originalState){item.o.boundingSphere=item.o.boundingBox=null;return;}
    const o=item.o;
    originalState={unmount:mountSolvedGeometry(o,geo),material:o.material,labels:item.labels,source:item.source,freeWorld:item.freeWorld};
    o.material=mat;Object.assign(item,{labels,source,freeWorld:group.p,sewn:{m,regions}});
  }
  function restore(){
    if(!originalState)return;
    const {unmount,material,...old}=originalState;
    unmount();item.o.material=material;Object.assign(item,old);delete item.sewn;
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
      skinNodes:m.contactNodes['resident-surface']?.size??0,forceEstimateN:m.contactEstimate?.forceN??0};
  });
}
// The original tape measurements belong to the cut, even after the
// resident changes posture. Rebind exact skin addresses to the same local
// triangle topology without replacing the current skin used for contact.
export function measurementBlock(surface,saved,enrolled=false){
  const n=surface.p.length;
  const points=saved?.points??new Float64Array(3*n);
  const addresses=saved?.addresses??new Uint32Array(n);
  if(!(points instanceof Float64Array)||points.length!==3*n||
     !(addresses instanceof Uint32Array)||addresses.length!==n||surface.global.size!==n)
    throw RangeError('Measurement topology changed');
  const immutable=new Map();
  if(enrolled&&!saved)for(const {it,n,off} of surface.skinTopology){
    if(!it.source||it.source.length!==3*n)throw RangeError('No immutable enrolled body coordinates');
    for(let j=0;j<n;j++)if(surface.global.has(off+j))immutable.set(off+j,it.source.subarray(j*3,j*3+3));
  }
  for(const [key,i] of surface.global){
    if(saved){
      if(addresses[i]!==key)throw RangeError('Measurement address changed');
    }else{
      addresses[i]=key;
      if(enrolled){const q=immutable.get(key);if(!q)throw RangeError('No immutable enrolled skin address');points.set(q,3*i);}
      else surface.p[i].toArray(points,3*i);
    }
  }
  const measured=saved||enrolled?{...surface,p:surface.p.map((_,i)=>new Vector3().fromArray(points,3*i))}:surface;
  return {cut:{points,addresses},body:bodyMeasurements(surfaceTriangles(measured,{coreOnly:true}),0,
    surfaceTriangles(measured,{armsOnly:true}))};
}
// Draft the sewn material from immutable enrolled source coordinates;
// current kinematic skin remains the independent physical contact oracle.
export function enrolledMeasurementBlock(sim,surface){
  return measurementBlock(surface,undefined,true).body;
}
function full(a,reason,report){
  if(a.binding&&a.fullInitial&&a.dense===a.fullInitial){
    // No interval was accepted. Reuse the original buffers byte for
    // byte instead of re-interpolating a failed initial proposal.
    a.m=a.fullInitial;a.binding=null;a.world=null;
  }else if(!useFull(a))return false;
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

export function resolveContactResolution(articles,contact,first,dt,report,allowReduction){
  const probeShapes=[];
  handContact(contact,[],probeShapes,[],first);
  const activeNow=new Set();
  for(const a of articles){
    const held=[contact.pointer?.hit,contact.holds?.L,contact.holds?.R].some(h=>h?.id===a.group.id);
    if(held||a.refineRoom||projectCapsules(a.dense,probeShapes,constraints(a.dense).inv,dt,null,true,true).witnesses.length)activeNow.add(a);
  }
  for(const a of articles)if(!a.binding&&a.contactActive&&!activeNow.has(a)&&allowReduction){
    // The actual release boundary is a fresh representation opportunity.
    // A previous endpoint that cannot be represented exactly leaves the
    // full mesh intact until another real contact lifecycle occurs.
    try{
      if(!reduced(a,report,'contact release representation'))
        report.adaptive.push({id:a.m.id,reason:'release retained exact full state',faces:a.m.faces.length});
    }catch(error){
      report.adaptive.push({id:a.m.id,reason:'contact release reduction declined',error:error.message,faces:a.m.faces.length});
    }
  }
  for(const a of articles)a.contactActive=activeNow.has(a);
  for(const a of articles){
    if(!a.binding)continue;
    if(activeNow.has(a)){full(a,a.refineRoom?'coupled room contact':'native grip/contact',report);a.refineRoom=false;}
  }
}

export function patternWear(sim){
  const contact=sim.contact15;
  let built,prior,surface,signature,block,cut,version=0;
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
    for(const a of built.articles){
      updateAcceptedDense(a);
      a.view??=displayPattern({...a,m:a.dense});a.view.draw();
      contact.live.set(a.group.id,{p:a.group.p,seen:contact.clock});
    }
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
  const api={restore,release,
    requestFullResolution:()=>requestFullResolution(api),
    inspectPhysicalLOD:()=>inspectPhysicalLOD(api),
    get articles(){return built?.articles??[];},
    checkpointAdaptive,restoreAdaptive,
    // Studio assembly creates material addresses, never a rest-dressed
    // alternative pose. restoreAdaptive installs the exact chart and both
    // endpoints before restoreCheckpoint is allowed to mount its view.
    mountCapture(axes,origin){
      if(!origin)throw RangeError('Missing capture cut');
      release();
      surface=posedBodySurface(sim,[],PRESETS.wardrobe);
      ({body:block,cut}=measurementBlock(surface,origin,true));
      const articles=[];
      for(const {slot,item,draft,id,material} of enrolledCuts(sim,block,axes)){
        const dense=assemblePattern(draft,id,material);
        articles.push({slot,item,draft,dense,m:dense,group:denseGroup(dense),extra:new Map()});
      }
      signature=JSON.stringify(axes);
      built={articles};
    },
    checkpoint(){
      // The contact acceleration structure is local. Its previous posed
      // samples, indexed by exact native skin address, are physical state.
      return {signature,version,report:api.report,cut,prior,positions:surface?.p,previous:surface?.prev};
    },
    restoreCheckpoint(row){
      if(!built||signature!==row.signature||!surface||surface.p.length!==row.positions?.length||
         !row.cut||!cut||!['addresses','points'].every(k=>row.cut[k]?.length===cut[k].length&&
           cut[k].every((v,i)=>Object.is(v,row.cut[k][i]))))
        throw RangeError('Sewn garment binding changed');
      for(let i=0;i<surface.p.length;i++){
        surface.p[i].copy(row.positions[i]);surface.prev[i].copy(row.previous[i]);
      }
      surface.sweepRevision={};surface.source=prior=row.prior;
      version=row.version;api.report=row.report;
      if(prior)publish();
    },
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
      const report=api.report={accepted:false,rejected:true,dt,adaptive:[],lod:{...policy}};
      const key=JSON.stringify(axes);
      if(key!==signature){release();signature=key;}
      const start=performance.now();
      surface=posedBodySurface(sim,[],PRESETS.wardrobe,prior,surface);
      if(shouldYield?.())yield;
      const skin=surfaceTriangles(surface);
      if(!built){
        // Retain the enrolled measurement block across posture changes,
        // opt-out and grading. Always validate against the current pose.
        if(!block)({body:block,cut}=measurementBlock(surface,origin,true));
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
        for(const a of built.articles){full(a,'full-resolution request',report);delete a.lod;}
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
      resolveContactResolution(built.articles,contact,!prior,dt,report,sim.wardrobeTextiles?.adaptiveResolution!==false);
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
        const receipt=yield* stepClothSteps(meshes,shapes,links,handles,{dt,profile,shouldYield,preferIterations:true,strictLocalWork:true,captureMaterialSubsteps,deviceFineHistory,localPhysicalCandidate,compactDeviceFineHistory:!sim.wardrobeTextiles?.observeDeviceHistory,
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
              throw RangeError('Unqualified physical interval');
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
              // A newly prepared chart has an exact, prequalified full
              // solution available for retry. Local remeshing is useful
              // during later intervals with an accepted adaptive history.
              if(!prior&&a.fullInitial===a.dense){
                full(a,'initial differential strain requires original chart',report);
                continue;
              }
              // Witness references are stable original material chart IDs.
              // Shared integrator has rolled back to accepted physical state.
              const added=a.binding.protect(rows,a.extra),previous=strainProgress.get(a)??Infinity;
              strainProgress.set(a,rows.length);
              try{
                if(added&&rows.length<previous&&reduced(a,report,'local differential strain'))continue;
              }catch(error){
                report.adaptive.push({id:a.m.id,reason:'local strain reduction declined',error:error.message,faces:a.m.faces.length});
              }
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
      for(const a of built.articles)delete a.fullInitial;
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
