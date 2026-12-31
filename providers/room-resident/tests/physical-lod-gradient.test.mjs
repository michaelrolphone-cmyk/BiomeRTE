import assert from 'node:assert/strict';
import test from 'node:test';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';
import {installConstitutiveHistory,localResolution,reduceDraft,transferRepresentation,useFull} from '../web/adaptive_garment.js';
import {expandPatch,protectedNodes} from '../web/physical_lod.js';

const n=16,pitch=.01,mid=8*(n+1)+8,dt=1/45;
function panel(id,offset=0){
  const p=[],uv=[],faces=[];
  for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){
    const u=(offset+x)*pitch,v=y*pitch,i=p.length;
    uv.push([x*pitch,v]);
    p.push([1.2*u+.1*v,.5+.85*v,.05*u]);
    if(x&&y)faces.push([i-n-2,i-n-1,i],[i-n-2,i,i-1]);
  }
  return {id,p,uv,faces,material:'cotton'};
}
function article(weld=false){
  const draft={panels:[panel('a')],seams:[]};
  if(weld){
    draft.panels.push(panel('b',n));
    const side=x=>Array.from({length:n+1},(_,j)=>j*(n+1)+x);
    draft.seams.push({name:'join',a:['a',side(n)],b:['b',side(0)]});
  }
  const dense=assemblePattern(draft,'graded',PRESETS.cotton);
  dense.stepSeconds=dt;
  return {m:dense,dense,draft,extra:new Map()};
}
function adapt(a,spacingM,sites=[]){
  const report={adaptive:[]};
  assert.ok(localResolution(a,{}, {spacingM},sites,report),JSON.stringify(report));
}

test('finite affine strain retains the membrane, motion and relaxed history on a genuinely smaller chart',()=>{
  const a=article(),d=a.dense,audit={};
  const history=d.faces.flatMap(()=>[.025,.014,.007]);
  installConstitutiveHistory(d,history);
  for(const p of d.prev)p.z+=.0001;
  const before=shellEnergy(constraints(d),dt);
  protectedNodes(d,{},[],audit);
  assert.ok(audit.extensions>n&&audit.compressions>n);
  assert.equal(audit.sites.strain.inclusive,0);
  assert.equal(audit.required,4*n);
  adapt(a,.05);
  assert.ok(a.m.faces.length<d.faces.length*.5);
  const after=shellEnergy(constraints(a.m),dt);
  for(const k of ['membraneJ','kineticJ','bendingJ','gravityJ'])
    assert.ok(Math.abs(after[k]-before[k])<1e-12,k);
  assert.deepEqual(d.relaxedStrain,history);
  assert.ok(a.positionError<1e-12&&a.historyError<1e-12);
  assert.equal(useFull(a),true);
  assert.equal(a.m,d);
});

test('offscreen deformation and internal strain fronts stay resolved at rest',()=>{
  const {dense:d}=article(),away={gaze:{origin:[0,0,2],direction:[0,0,1]}};
  const q=d.p[mid].clone();
  d.p[mid].x+=.001;
  d.prev[mid].copy(d.p[mid]);
  assert.ok(protectedNodes(d,away).has(mid));
  d.p[mid].copy(q);d.prev[mid].copy(q);
  const i=d.faces.findIndex(f=>f.includes(mid));
  const state=d.faces.flatMap(()=>[0,0,0]);
  state[3*i]=.1;
  installConstitutiveHistory(d,state);
  for(const j of d.faces[i])assert.ok(protectedNodes(d,away).has(j));
  installConstitutiveHistory(d,state.fill(0));
  assert.ok(!protectedNodes(d,away).has(mid));
});

test('a loaded cut leaves the adjoining panel adaptive while retaining original stitch and tactile mass',()=>{
  const a=article(true),d=a.dense;
  const loaded=d.faces.slice(0,2*n*n).flat();
  const i=d.p.length-8*(n+1)-8;
  d.contactNodes.skin=new Set([i]);
  adapt(a,.05,new Set(loaded));
  const seam=d.joins[0].marks.flat();
  for(const j of expandPatch(d,[...seam,i]))assert.ok(a.binding.retained.has(j));
  const active=constraints(a.m).inv,fine=constraints(d).inv;
  for(const j of [...seam,i])assert.equal(active[a.binding.retained.get(j)],fine[j]);
  assert.equal(a.m.ranges[0].count,d.ranges[0].count);
  assert.ok(a.m.ranges[1].count<d.ranges[1].count*.6);
  assert.deepEqual(a.m.contactNodes.skin,new Set([a.binding.retained.get(i)]));
});

test('a restored chart lacking stitch support is upgraded before warm reuse',()=>{
  const a=article(true),d=a.dense;
  const old=transferRepresentation(a.draft,d,.35,new Map(),true);
  const ring=expandPatch(d,d.joins[0].marks.flat());
  assert.ok([...ring].some(i=>!old.binding.retained.has(i)));
  Object.assign(a,old,{lod:{required:protectedNodes(d),spacing:.06,failed:false,quiet:0}});
  adapt(a,.06);
  assert.notEqual(a.m,old.m);
  for(const i of ring)assert.ok(a.binding.retained.has(i));
  const refreshed=a.m;
  adapt(a,.06);
  assert.equal(a.m,refreshed);
});

test('spacing bounds newly created edges and successive contractions resolve the entire accepted drape',()=>{
  const a=article(),b=article();
  adapt(a,.025);adapt(b,.065);
  assert.ok(a.m.faces.length>b.m.faces.length);
  for(const f of a.m.faces){
    const {uv}=a.m.faceCharts.get(f);
    for(let k=0;k<3;k++){
      const [x,y]=uv[k],[u,v]=uv[(k+1)%3];
      assert.ok(Math.hypot(x-u,y-v)<=.025+1e-14);
    }
  }
  const {draft}=article(),m=PRESETS.cotton;
  for(const p of draft.panels[0].p)p[2]+=.4*p[0]*p[0];
  const {binding}=reduceDraft(draft,m,.05).charts.get('a');
  let maxError=0;
  for(const [i,{f,weights}] of binding.bindings){
    const q=f.reduce((v,k,j)=>v.addScaledVector(binding.base[k],weights[j]),new Vector3());
    maxError=Math.max(maxError,q.distanceTo(new Vector3(...draft.panels[0].p[i])));
  }
  assert.ok(binding.base.length<binding.bindings.size*.6);
  assert.ok(maxError>0&&maxError<=m.thickness/2+1e-14,String(maxError));
});

test('a warm chart reuses exactly equal support and leaves prior membership intact when a new patch wakes',()=>{
  const a=article(),d=a.dense;
  const loaded=new Set([mid]);
  adapt(a,.05,loaded);
  const first=a.lod.required,chart=a.binding,snapshot=[...first];
  for(let i=0;i<6;i++){
    adapt(a,.05,loaded);
    assert.equal(a.binding,chart);
    assert.equal(a.lod.required,first);
  }
  const newSite=d.p.findIndex((_,i)=>!chart.retained.has(i));
  assert.ok(newSite>=0);
  adapt(a,.05,new Set([newSite]));
  assert.ok(a.binding.retained.has(newSite));
  assert.ok(a.lod.required.has(newSite));
  assert.deepEqual([...first],snapshot);
});
