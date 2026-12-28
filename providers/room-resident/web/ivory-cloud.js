// Explicit, reversible two-article selection. No catalogue, stored fit or
// enrolled asset is rewritten. A replacement is prepared off the render
// buffers and published only after an accepted coupled interval.
import {BufferGeometry,BufferAttribute,Color,Vector3,Mesh} from 'three';
import {prepareAssembly} from './textile_shell.js';
import {ivoryPattern} from './ivory-pattern.js';
import {cloudShorts} from './cloud-shorts-pattern.js';
import {assemblePattern} from './sewn-pattern.js';
import {bodyMeasurements,surfaceTriangles} from './pattern-sections.js';
import {auditOutfit} from './outfit-audit.js';
import {posedBodySurface} from './textile_kinematic_surface.js';
import {constraints,stepCloth} from './textile_physics.js';
import {kinematicSurfaceContacts,softContacts} from './textile_contact.js';
import {shellEnergy} from './textile_shell.js';
import {PRESETS} from './textile_presets.js';
import {worldSurfaces,handContact} from './wardrobe_textiles.js';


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
  if(!reference.valid)throw RangeError('Initial contact placement did not establish a physically clear cut '+JSON.stringify({mesh:m.id,body:reference.audit.body,self:reference.audit.self,between:reference.audit.between,skinThickness:reference.body.length,clothThickness:reference.cloth.length}));
  // Relax actual rest energy, but never accept an unqualified relaxed
  // overlap. The raw cut remains a valid fallback initial loft.
  const placement=prepareAssembly(shell,radius,iterations),relaxed=copy();
  let fraction=1,final=check();
  while(!final.valid&&fraction>Number.EPSILON){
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
  const sources={},cuts={},articles=[];
  for(const [slot,k,draw,id,material] of [
    ['top','Ivory',ivoryPattern,'tops',PRESETS.wardrobe],
    ['bottom','Lime',cloudShorts,'fittedLime',PRESETS.cotton]
  ]){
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
    const m=assemblePattern(draft,id,material);
    if(m.faces.length<source.parts.reduce((n,p)=>n+p.faces,0))throw RangeError('Incomplete '+slot+' resolution');
    const shell=constraints(m);
    const placement=prepareClearAssembly(m,shell,skin,2*m.material.thickness,36);
    if(shell.inv.some(w=>!Number.isFinite(w)||w<=0))throw RangeError('Unsupported or pinned node');
    const group={id,p:new Float32Array(3*m.p.length),lookup:m.p.map((_,i)=>({m,i}))};
    m.fitAxes=axes[slot].slice();m.anchored=false;
    articles.push({m,inv:shell.inv,group,item,slot});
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

function collisionStep(skin){
  let last,revision;
  const start=skin.prev,end=skin.p;
  const stationary=start.every((p,i)=>p.equals(end[i]));
  return (meshes,dt,from,to)=>{
    if(!last||last.from!==from||last.to!==to){
      const interpolate=t=>t===0?start:t===1?end:end.map((q,i)=>new Vector3().lerpVectors(start[i],q,t));
      // The complete interval has precisely the posed surface's sweep.
      // Reuse its prepared topology for both articles and for stationary
      // retries. Moving subintervals still get independent endpoints.
      revision=stationary||from===0&&to===1?skin:
        {...skin,p:interpolate(to),prev:interpolate(from),sweepRevision:{}};
      last={from,to};
    }
    let workBoundJ=0;
    for(const m of meshes){
      const result=kinematicSurfaceContacts([m],constraints,revision,dt);
      m.contactEstimate.forceN+=result.normalImpulseNs/dt;
      workBoundJ+=result.workBoundJ;
    }
    return workBoundJ;
  };
}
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
  let built,prior,surface,signature,block,version=0;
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
      a.view??=displayPattern(a);a.view.draw();
      contact.live.set(a.group.id,{p:a.group.p,seen:contact.clock});
    }
  }
  const api={restore,release,get articles(){return built?.articles??[];},
    reject(error){
      clearHands();
      Object.assign(api.report,{accepted:false,rejected:true,error:error.message});
      if(prior)publish();
    },
    surfaces(matrix){return worldSurfaces(api.articles,matrix,version,(generation,apply)=>{
      if(generation!==version||!built||api.report?.rejected)return false;
      const ms=api.articles.map(a=>a.m);
      const old=ms.map(m=>[m.p.map(q=>q.clone()),m.prev.map(q=>q.clone())]);
      apply();
      const check=auditOutfit(ms,ms.flatMap(m=>m.links),surfaceTriangles(surface));
      if(check.body||check.self||check.between){
        for(const [j,m] of ms.entries())for(let i=0;i<m.p.length;i++){
          m.p[i].copy(old[j][0][i]);m.prev[i].copy(old[j][1][i]);
        }
        api.report.roomRejection=check;
        return false;
      }
      publish();return true;
    });},
    step(axes,dt){
      const report=api.report={accepted:false,rejected:true,dt};
      const key=JSON.stringify(axes);
      if(key!==signature){release();signature=key;}
      const start=performance.now();
      surface=posedBodySurface(sim,[],PRESETS.wardrobe,prior,surface);
      const skin=surfaceTriangles(surface);
      if(!built){
        // Retain the enrolled measurement block across posture changes,
        // opt-out and grading. Always validate against the current pose.
        block??=enrolledMeasurementBlock(sim,surface);
        built=cutOutfit(sim,surface,axes,block,bodyMeasurements(surfaceTriangles(surface,{coreOnly:true}),0,surfaceTriangles(surface,{armsOnly:true})));
        api.measurements=built.measurements;
      }
      const meshes=built.articles.map(a=>a.m),links=meshes.flatMap(m=>m.links);
      const audit=()=>auditOutfit(meshes,links,skin);
      if(!prior){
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
      const shapes=[],handles=[];
      handContact(contact,groups(),shapes,handles,!prior);
      const solve=performance.now(),profile={};
      try{
        stepCloth(meshes,shapes,links,handles,{dt,profile,preferIterations:true,
          trace:sim.wardrobeTextiles?.trace,
          physicalContactEachSweep:true,physicalContact:collisionStep(surface),
          validateEndpoint(result){
            Object.assign(report,{result,audit:audit(),readings:physicalReadings(meshes),handles:handles.length});
            if(!result.checked||result.unresolvedJ>0||report.audit.body||report.audit.self||report.audit.between)
              throw RangeError('Unqualified physical interval');
          }});
      }catch(error){
        Object.assign(report,{profile,solveMs:performance.now()-solve,error:error.message});
        throw error;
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
    }
  };
  return api;
}
