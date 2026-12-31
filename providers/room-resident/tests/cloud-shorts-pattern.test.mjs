import test from 'node:test';
import assert from 'node:assert/strict';
import {cloudShorts} from '../web/cloud-shorts-pattern.js';
import {bodyMeasurements} from '../web/pattern-sections.js';
import {auditOutfit} from '../web/outfit-audit.js';

// Separate thigh sections below a joined upper support. The section centres
// vary in both depth and width. This is a construction control only.
function block(){
  const triangles=[];
  for(const side of [-1,1]){
    let prev;
    for(let i=0;i<=40;i++){
      const y=.57+i*.01,h=Math.max(0,y-.7),top=Math.max(0,y-.8);
      const x=(.075-top*.1)*side,z=-.01+.008*Math.sin(20*y);
      const rx=.057+(y-.57)*.105+h*.175-top*.51,rz=.065+h*.154-top*.15;
      const row=Array.from({length:56},(_,j)=>[x+rx*Math.sin(Math.PI*j/28),y,z+rz*Math.cos(Math.PI*j/28)]);
      if(prev)for(let j=0;j<row.length;j++){
        const k=(j+1)%row.length;
        triangles.push([prev[j],prev[k],row[k]],[row[k],row[j],prev[j]]);
      }
      prev=row;
    }
  }
  return bodyMeasurements(triangles);
}
const source={waistY:.92,bandHeight:.03,hemY:.65,rows:60,columns:96};
function validateJoins({panels,seams}){
  const index=new Map(panels.map(m=>[m.id,m])),parent=new Map();
  function root(x){
    while(parent.has(x))x=parent.get(x);
    return x;
  }
  for(const {name,a:[a,A],b:[b,B],boundaryJoin,slack} of seams){
    assert.equal(A.length,B.length,name);
    for(const [k,i] of A.entries()){
      const p=index.get(a).p[i],q=index.get(b).p[B[k]];
      if(boundaryJoin===false){
        assert.equal(slack,.001);
        assert.ok(Math.abs(Math.hypot(...p.map((x,j)=>x-q[j]))-slack)<1e-12);
        continue;
      }
      assert.deepEqual(p,q,name);
      const x=root(a+'/'+i),y=root(b+'/'+B[k]);
      if(x!==y)parent.set(x,y);
    }
  }
  // The shell before turning back the hems must have one waist and two
  // leg openings. The turnbacks form real three-way joins on the inside.
  const vertices=new Set(),edges=new Map();
  let count=0;
  for(const {id,uv,faces} of panels){
    for(const f of faces){
      const [[a,b],[c,d],[e,k]]=f.map(i=>uv[i]);
      assert.ok((c-a)*(k-b)>(e-a)*(d-b),'positive material area in '+id);
      if(id.startsWith('cloud-turnback-'))continue;
      count++;
      const nodes=f.map(i=>root(id+'/'+i));
      for(let j=0;j<3;j++){
        const x=nodes[j],y=nodes[(j+1)%3];
        assert.notEqual(x,y);
        vertices.add(x);
        const key=x<y?x+' '+y:y+' '+x;
        if(!edges.has(key))edges.set(key,[]);
        edges.get(key).push([x,y]);
      }
    }
  }
  assert.equal(vertices.size-edges.size+count,-1);
  const next=new Map();
  for(const samples of edges.values()){
    const [[x,y]]=samples;
    if(samples.length===1){
      assert.equal(next.has(x),false);
      next.set(x,y);
    }else{
      assert.equal(samples.length,2);
      assert.deepEqual(samples[1],[y,x]);
    }
  }
  let loops=0;
  while(next.size){
    const first=next.keys().next().value;
    let i=first;
    do{
      const j=next.get(i);
      assert.ok(next.delete(i));
      i=j;
    }while(i!==first);
    loops++;
  }
  assert.equal(loops,3);
}
test('Cloud shorts retain the same three-opening construction at independent grades',()=>{
  const body=block();
  for(const axes of [[1,1,1],[1,.5,1],[1.1,.95,.9],[.92,1.1,1.06]]){
    const cut=cloudShorts({body,source,axes});
    assert.equal(cut.panels.length,12);
    assert.equal(cut.seams.filter(s=>s.boundaryJoin===false).length,4);
    assert.equal(cut.panels.filter(p=>p.material==='elastane').length,4);
    validateJoins(cut);
    const result=auditOutfit(cut.panels,[],body.triangles);
    assert.equal(result.body+result.between+result.self,0,JSON.stringify(result.examples));
  }
});
test('Cloud grade changes the flat pattern with no changes to the collision body',()=>{
  const body=block(),make=axes=>cloudShorts({body,source,axes}).panels[0];
  const nominal=make([1,1,1]);
  for(const axes of [[1.1,1,1],[1,1,1.1]]){
    const graded=make(axes);
    assert.deepEqual(graded.p,nominal.p);
    assert.ok(graded.measurements.waistWidth>nominal.measurements.waistWidth);
  }
  assert.ok(make([1,1.1,1]).measurements.inseam>nominal.measurements.inseam);
  const short=make([1,.5,1]);
  assert.ok(Math.abs(short.measurements.inseam-nominal.measurements.inseam*.5)<1e-12);
  assert.equal(short.measurements.rise,nominal.measurements.rise);
  assert.equal(short.measurements.waistWidth,nominal.measurements.waistWidth);
  assert.throws(()=>make([1,.01,1]),/inseam|hem/);
  assert.throws(()=>make([NaN,1,1]),/grade/);
});

import {assemblePattern} from '../web/sewn-pattern.js';
import {constraints,stepCloth} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';
import {mass} from '../web/textile_mesh.js';
import {shellEnergy} from '../web/textile_shell.js';
test('graded cotton and elastic waistband share permanent seams and conserve cut mass',()=>{
 const body=block();
 const draft=cloudShorts({body,source,axes:[1,1,1]});
 const m=assemblePattern(draft,'shorts',PRESETS.cotton);
 const s=constraints(m);
 assert.equal(s.tris.length,draft.panels.reduce((n,p)=>n+p.faces.length,0));
 assert.ok(s.inv.every(i=>i>0));
 assert.ok(Math.abs(s.inv.reduce((n,i)=>n+1/i,0)-mass(m))<1e-10);
 assert.equal(new Set(s.tris.map(t=>t.response)).size,2);
 assert.ok(m.links.length>0);
 for(const j of m.joins)if(j.permanent)assert.ok(j.marks.every(([a,b])=>a===b));
 const audit=auditOutfit([m],m.links,body.triangles);
 assert.deepEqual([audit.body,audit.self],[0,0]);
});

test('posed crotch placement follows the measured body without changing the sewn cut dimensions',()=>{
 const body=block(),draft=cloudShorts({body,source});
 // Lower the rest-to-current split while retaining the original material grade.
 const posed=bodyMeasurements(body.triangles.map(t=>t.map(([x,y,z])=>[x,y-.012,z])));
 const loft=cloudShorts({body:posed,source,placementLayout:draft.layout});
 assert.deepEqual(loft.panels.map(p=>[p.id,p.p.length]),draft.panels.map(p=>[p.id,p.p.length]));
 assert.notDeepEqual(loft.panels[0].p,draft.panels[0].p);
 const old=JSON.stringify(draft.panels.map(p=>[p.uv,p.faces]));
 const map=new Map(loft.panels.map(p=>[p.id,p]));for(const p of draft.panels)p.p=map.get(p.id).p;
 assert.equal(JSON.stringify(draft.panels.map(p=>[p.uv,p.faces])),old);
 validateJoins(draft);
});

import {reduceDraft,denseBinding} from '../web/adaptive_garment.js';
test('adaptive shorts reduction retains every registered seam and protected interior address',()=>{
 const draft=cloudShorts({body:block(),source,axes:[1,1,1]});
 const protectedSites=new Map(draft.panels.map(p=>[p.id,new Set()]));
 for(const seam of draft.seams)for(const [id,path] of [seam.a,seam.b])
   for(const i of path)protectedSites.get(id).add(i);
 const contacts=new Map();
 for(const panel of draft.panels){
   const marks=protectedSites.get(panel.id);
   const extra=panel.faces.flat().filter(i=>!marks.has(i)&&i%13===1);
   for(const i of extra)marks.add(i);
   contacts.set(panel.id,new Set(extra));
 }
 const reduced=reduceDraft(draft,PRESETS.cotton,.5,contacts);
 for(const [id,marks] of protectedSites){
   const {coarse}=reduced.charts.get(id);
   for(const i of marks)assert.equal(coarse.sites[coarse.sourceMap[i]],i);
 }
 const shell=assemblePattern(reduced.draft,'shorts',PRESETS.cotton);
 const binding=denseBinding(draft,reduced,shell,PRESETS.cotton);
 assert.ok(shell.faces.length<binding.dense.faces.length);
 assert.ok(binding.evidence.massErrorKg<1e-12);
 assert.equal(binding.evidence.seamDelta,0);
 assert.ok(binding.update().sharedJoinErrorM<1e-12);
});
