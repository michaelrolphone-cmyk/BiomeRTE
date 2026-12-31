import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {ivoryPattern} from '../web/ivory-pattern.js';
import {bodyMeasurements} from '../web/pattern-sections.js';
import {auditOutfit} from '../web/outfit-audit.js';
import {makeShell,shellEnergy} from '../web/textile_shell.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepCloth} from '../web/textile_physics.js';
import {assemblePattern} from '../web/sewn-pattern.js';

// Synthetic drafting block, not an enrolled qualification. Vary both
// radii and the sagittal centre with height to exercise graded side seams.
function fixture() {
  const positions=[], labels=[], triangles=[];
  for (let j=0;j<=20;j++) for (let i=0;i<100;i++) {
    const a=i*Math.PI/50, x=.14*Math.sin(a);
    const rise=.2+.025*Math.sin(2*a)**2-.01*Math.cos(a);
    positions.push([x,1.05+j/20*rise,.10*Math.cos(a)]);
  }
  labels.push(['Tank',4000,positions.length]);
  for (const side of [-1,1]) {
    const start=positions.length;
    for (let j=0;j<=25;j++) for (let i=0;i<=4;i++) {
      const a=j*Math.PI/25;
      positions.push([side*.089+i*.005-.01,1.25+.14*Math.sin(a),.072*Math.cos(a)]);
    }
    labels.push(['Shoulder tape.'+(side>0?'L':'R'),200,positions.length-start]);
  }
  for (let j=0;j<2;j++) for (let i=0;i<100;i++) {
    const a=i*Math.PI/50;
    positions.push([.14*Math.sin(a),1.04+j*.01,.10*Math.cos(a)]);
  }
  labels.push(['Bound edge',200,200]);
  let prev;
  for (let j=0;j<80;j++) {
    const y=.84+j*.007, row=[];
    const r=y<=1.31?1:Math.sqrt(1-((y-1.31)/.09)**2);
    const rx=(.13+.014*Math.sin(30*y))*r, rz=(.093+.018*Math.cos(26*y))*r;
    for (let i=0;i<=64;i++) {
      const a=i*Math.PI/32;
      row.push([rx*Math.sin(a),y,rz*Math.cos(a)+.013*Math.sin(24*y)]);
      if (j&&i) triangles.push([row[i-1],prev[i-1],prev[i]],[row[i-1],prev[i],row[i]]);
    }
    prev=row;
  }
  return {body:bodyMeasurements(triangles),source:{positions,labels,hemY:1.04,shoulderY:1.39}};
}

function checkSewing(panels,seams) {
  const panelsById=new Map(panels.map(p=>[p.id,p])), parent=new Map();
  const find=x=>parent.has(x)?find(parent.get(x)):x;
  const dist=(p,q)=>Math.hypot(...p.map((x,i)=>x-q[i]));
  for (const {name,a:[aid,ai],b:[bid,bi]} of seams) {
    assert.ok(ai.length>1,name);
    assert.equal(ai.length,bi.length,name);
    const a=panelsById.get(aid), b=panelsById.get(bid);
    for (let i=0;i<ai.length;i++) {
      assert.deepEqual(a.p[ai[i]],b.p[bi[i]],name);
      if (i) {
        const la=dist(a.uv[ai[i]],a.uv[ai[i-1]]);
        const lb=dist(b.uv[bi[i]],b.uv[bi[i-1]]);
        assert.ok(Math.abs(la-lb)<1e-12,name);
      }
      const x=find(aid+'/'+ai[i]), y=find(bid+'/'+bi[i]);
      if (x!==y) parent.set(x,y);
    }
  }
  // Weld only in this diagnostic. Each shared edge needs exactly two
  // opposite windings. The remaining boundaries must be four closed loops.
  const edges=new Map();
  for (const {id,faces} of panels) for (const f of faces) for (let j=0;j<3;j++) {
    const a=find(id+'/'+f[j]), b=find(id+'/'+f[(j+1)%3]);
    assert.notEqual(a,b);
    const k=a<b?a+' '+b:b+' '+a;
    if (edges.has(k)) {
      assert.deepEqual(edges.get(k),[b,a]);
      edges.set(k,null);
    } else edges.set(k,[a,b]);
  }
  const next=new Map();
  for (const pair of edges.values()) if (pair) {
    assert.ok(!next.has(pair[0]));
    next.set(...pair);
  }
  let count=0;
  while (next.size) {
    count++;
    const start=next.keys().next().value;
    let a=start;
    do {
      const b=next.get(a);
      assert.ok(next.delete(a));
      a=b;
    } while (a!==start);
  }
  assert.equal(count,4,'neck, armholes, bound hem');
}

test('Ivory has a full free jersey shell, four openings and matched seams across grades',()=>{
  const {body,source}=fixture();
  for (const axes of [[1,.5,1],[1,1,1],[1.1,.6,.96]]) {
    const {panels,seams,measurements:m}=ivoryPattern({body,source,axes});
    assert.equal(panels.length,6);
    assert.ok(panels.reduce((n,p)=>n+p.faces.length,0)>=m.block.sourceFaces);
    assert.ok(Math.abs((m.block.lengthDatum-m.hemY)/(m.block.lengthDatum-source.hemY)-axes[1])<1e-12);
    checkSewing(panels,seams);
    const result=auditOutfit(panels,[],body.triangles);
    assert.equal(result.body+result.between+result.self,0,JSON.stringify(result));
    for (const p of panels) {
      const xyz=p.p.map(v=>new Vector3(...v));
      const mesh={...p,p:xyz,prev:xyz.map(v=>v.clone()),material:PRESETS.wardrobe};
      const shell=makeShell(mesh);
      assert.ok(shell.inv.every(x=>x>0 && Number.isFinite(x)));
      assert.ok(Number.isFinite(shellEnergy(shell,1/45).membraneJ));
      assert.ok(shell.bends.every(h=>h.rest===0));
    }
  }
});
test('Ivory rejects invalid grades and incomplete tape labels',()=>{
  const f=fixture();
  assert.throws(()=>ivoryPattern({...f,axes:[1,0,1]}),/invalid grade/);
  f.source.labels.pop();
  assert.throws(()=>ivoryPattern(f),/source label/);
});

test('Permanent joins retain every triangle after a free physical interval',()=>{
  // Isolate the actual pattern seams under gravity. Skin is intentionally
  // absent in this component test. Enrolled wear requires a separate replay.
  const draft=ivoryPattern({...fixture(),axes:[1,.5,1]});
  const mesh=assemblePattern(draft,'Ivory',PRESETS.wardrobe);
  assert.equal(mesh.faces.length,draft.panels.reduce((n,p)=>n+p.faces.length,0));
  const report=stepCloth([mesh],[],[],[],{dt:1/45});
  assert.ok(report.checked && report.substeps>=1);
  assert.equal(report.unresolvedJ,0);
  const audit=auditOutfit([mesh],[],[]);
  assert.equal(audit.self,0,JSON.stringify(audit.examples));
});

test('current posed dressing charts preserve immutable top rest coordinates, topology and joins',()=>{
 const {body,source}=fixture(),axes=[1,.5,1];
 const rest=ivoryPattern({body,source,axes});
 const posed=bodyMeasurements(body.triangles.map(t=>t.map(([x,y,z])=>[x*1.01,y,z+.006])));
 const loft=ivoryPattern({body:posed,source,axes,placementLayout:rest.layout});
 assert.deepEqual(loft.panels.map(p=>[p.id,p.p.length]),rest.panels.map(p=>[p.id,p.p.length]));
 assert.notDeepEqual(loft.panels[0].p,rest.panels[0].p);
 const stable=rest.panels.map(p=>[p.uv,p.faces]);const seams=structuredClone(rest.seams);
 const map=new Map(loft.panels.map(p=>[p.id,p]));for(const p of rest.panels)p.p=map.get(p.id).p;
 assert.deepEqual(rest.panels.map(p=>[p.uv,p.faces]),stable);assert.deepEqual(rest.seams,seams);
 assert.ok(assemblePattern(rest,'top',PRESETS.wardrobe).p.length);
});
