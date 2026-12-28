// Explicit, reversible two-article selection. No catalogue, stored fit or
// enrolled asset is rewritten. A replacement is prepared off the render
// buffers and published only after an accepted coupled interval.
import {BufferGeometry,BufferAttribute,Color,Vector3} from 'three';
import {ivoryPattern} from './ivory-pattern.js';
import {cloudShorts} from './cloud-shorts-pattern.js';
import {assemblePattern} from './sewn-pattern.js';
import {bodyMeasurements,surfaceTriangles} from './pattern-sections.js';
import {auditOutfit} from './outfit-audit.js';
import {posedBodySurface} from './textile_kinematic_surface.js';
import {constraints,stepCloth} from './textile_physics.js';
import {kinematicSurfaceContacts} from './textile_contact.js';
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
export function cutOutfit(sim,skin,axes){
  const body=bodyMeasurements(surfaceTriangles(skin,{coreOnly:true}));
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
    const m=assemblePattern(draft,id,material);
    if(m.faces.length<source.parts.reduce((n,p)=>n+p.faces,0))throw RangeError('Incomplete '+slot+' resolution');
    const shell=constraints(m);
    if(shell.inv.some(w=>!Number.isFinite(w)||w<=0))throw RangeError('Unsupported or pinned node');
    const group={id,p:new Float32Array(3*m.p.length),lookup:m.p.map((_,i)=>({m,i}))};
    m.fitAxes=axes[slot].slice();m.anchored=false;
    articles.push({m,inv:shell.inv,group,item,slot});
    cuts[slot]={measurements:draft.measurements??draft.panels.map(q=>q.measurements).filter(Boolean),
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

function display(article){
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
    originalState={geometry:o.geometry,material:o.material,labels:item.labels,source:item.source,freeWorld:item.freeWorld};
    o.geometry=geo;o.material=mat;Object.assign(item,{labels,source,freeWorld:group.p,sewn:{m,regions}});
  }
  function restore(){
    if(!originalState)return;
    const {geometry,material,...old}=originalState;
    Object.assign(item.o,{geometry,material});Object.assign(item,old);delete item.sewn;
    originalState=null;
  }
  return {draw,restore,dispose(){restore();geo.dispose();mat.dispose();}};
}

function collisionStep(skin){
  let last,revision;
  const start=skin.prev,end=skin.p;
  return (meshes,dt,from,to)=>{
    if(!last||last.from!==from||last.to!==to){
      const interpolate=t=>t===0?start:t===1?end:end.map((q,i)=>new Vector3().lerpVectors(start[i],q,t));
      revision={...skin,p:interpolate(to),prev:interpolate(from),sweepRevision:{}};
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
    for(const t of s.tris)peak=Math.max(peak,t.e[0],t.e[1]);
    for(const join of m.joins)for(const [a,b] of join.marks)
      opening=Math.max(opening,m.p[a].distanceTo(m.p[b])-join.slack);
    return {id:m.id,nodes:m.p.length,faces:m.faces.length,massKg:s.inv.reduce((v,w)=>v+1/w,0),
      ...energy,peakExtension:peak,excessSeamGapM:opening,
      skinNodes:m.contactNodes['resident-surface']?.size??0,forceEstimateN:m.contactEstimate?.forceN??0};
  });
}
export function patternWear(sim){
  const contact=sim.contact15;
  let built,prior,surface,signature,version=0;
  const groups=()=>built.articles.map(a=>a.group);
  function restore(){for(const a of built?.articles??[])a.view?.restore();}
  function release(){
    for(const a of built?.articles??[]){a.view?.dispose();contact.live.delete(a.group.id);}
    built=signature=prior=surface=null;version++;
  }
  function publish(){
    for(const a of built.articles){
      a.view??=display(a);a.view.draw();
      contact.live.set(a.group.id,{p:a.group.p,seen:contact.clock});
    }
  }
  const api={restore,release,get articles(){return built?.articles??[];},
    surfaces(matrix){return worldSurfaces(api.articles,matrix,version,(generation,apply)=>{
      if(generation!==version||!built||api.report?.rejected)return false;
      apply();publish();return true;
    });},
    step(axes,dt){
      const key=JSON.stringify(axes);
      if(key!==signature){release();signature=key;}
      const start=performance.now();
      surface=posedBodySurface(sim,[],PRESETS.wardrobe,prior,surface);
      const skin=surfaceTriangles(surface);
      if(!built){
        built=cutOutfit(sim,surface,axes);
        api.measurements=built.measurements;
      }
      const meshes=built.articles.map(a=>a.m),links=meshes.flatMap(m=>m.links);
      const audit=()=>auditOutfit(meshes,links,skin);
      const report=api.report={accepted:false,rejected:true,dt};
      if(!prior){
        report.initial=audit();report.initialReadings=physicalReadings(meshes);
        report.prepareMs=performance.now()-start;
        api.observe?.({stage:'initial',...report});
        if(report.initial.body||report.initial.self||report.initial.between)
          throw RangeError('Initial pattern intersections');
      }
      const shapes=[],handles=[];
      handContact(contact,groups(),shapes,handles,!prior);
      const solve=performance.now(),profile={};
      const result=stepCloth(meshes,shapes,links,handles,{dt,profile,preferIterations:true,
        physicalContactEachSweep:true,physicalContact:collisionStep(surface)});
      report.solveMs=performance.now()-solve;
      Object.assign(report,{result,profile,audit:audit(),readings:physicalReadings(meshes),handles:handles.length});
      if(!result.checked||result.unresolvedJ>0||report.audit.body||report.audit.self||report.audit.between){
        release();throw RangeError('Unqualified physical interval');
      }
      prior=surface.source;
      version++;publish();
      report.elapsedMs=performance.now()-start;
      report.rejected=false;report.accepted=true;
    }
  };
  return api;
}
