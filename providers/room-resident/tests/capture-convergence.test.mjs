import test from 'node:test';
import assert from 'node:assert/strict';
import {Matrix4,Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints} from '../web/textile_physics.js';
import {surfaceTriangles} from '../web/pattern-sections.js';
import {reconstructCaptureClearance,refineCaptureMaterial} from '../web/capture_material.js';

// A horizontal sheet 40 µm inside the floor barrier. Lifting a relaxed
// sheet requires positive work. A strained one can pay for the same
// correction from its own membrane energy.
function panel(stretch=1,shell='variational'){
  const p=[],uv=[],faces=[],depth=.00004;
  const y=PRESETS.cotton.thickness/2-depth;
  for(let j=0;j<3;j++)for(let i=0;i<3;i++){
    p.push([i*.01*stretch,y,j*.01]);
    uv.push([i*.01,j*.01]);
    if(i&&j){
      const k=j*3+i;
      faces.push([k-4,k-3,k],[k-4,k,k-1]);
    }
  }
  const draft={panels:[{id:'panel',p,uv,faces,material:'cotton'}],seams:[]};
  const m=assemblePattern(draft,'cloth',PRESETS.cotton);
  m.stepSeconds=1/240;
  m.integration={shell};
  constraints(m);
  const skin={id:'skin',kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{},
    p:[new Vector3(-1,0,-1),new Vector3(1,0,-1),new Vector3(0,3,-1)],
    faces:[[0,1,2]],material:PRESETS.wardrobe};
  skin.prev=skin.p;
  const initial={body:0,self:0,between:0,uncertain:0,violations:p.length,maximumM:depth};
  const stats={audits:0,auditMs:0,softAuditsReused:0,energyAttempts:0};
  const run=()=>reconstructCaptureClearance([m],skin,surfaceTriangles(skin),[],[],[],m.stepSeconds,initial,stats);
  return {m,stats,run};
}

test('a static direction projected back to the identical endpoint stops without accepting free work',()=>{
  const {m,stats,run}=panel();
  const before=structuredClone([m.p,m.prev,m.contactNodes,m.relaxedStrain]);
  const result=run();
  assert.equal(result.status,'unresolved');
  assert.ok(result.components[0].deltaJ>result.components[0].toleranceJ);
  assert.ok(stats.stalledDirections>0);
  assert.ok(stats.wholeAuditsReused>0);
  assert.ok(stats.audits<=3,JSON.stringify(stats));
  assert.equal(result.budgetExhausted,false);
  assert.deepEqual(structuredClone([m.p,m.prev,m.contactNodes,m.relaxedStrain]),before);
});

test('a projected-native shell can pay for clearance without a predicted dynamic target',()=>{
  const {m,stats,run}=panel(1.05,'projected-native');
  const before=m.p.map((p,i)=>p.clone().sub(m.prev[i]));
  const result=run();
  assert.equal(result.status,'resolved',JSON.stringify(result));
  assert.equal(result.physicalSeconds,0);
  assert.ok(result.placement.staticDeltaJ>0);
  assert.ok(result.staticDeltaJ<0);
  assert.ok(stats.skinAuditsReused>0&&stats.capsuleAuditsReused>0);
  assert.equal(result.contact.violations,0);
  assert.ok(result.contact.maximumM<=1e-8);
  assert.ok(m.p.every((p,i)=>p.clone().sub(m.prev[i]).equals(before[i])));
});

test('unsuccessful damping and energy trials count against the same work limit',()=>{
  const {m,stats,run}=panel(1.00001);
  const before=structuredClone([m.p,m.prev]);
  const result=run();
  assert.equal(result.status,'unresolved');
  assert.ok(result.components[0].deltaJ>result.components[0].toleranceJ);
  assert.ok(stats.audits<=96&&stats.dampedTrials>0,JSON.stringify(stats));
  assert.deepEqual(structuredClone([m.p,m.prev]),before);
});

test('raw crossing candidates reuse the shutter pose and refit on the next one',()=>{
  const {m}=panel(1.05);
  const skin={id:'skin',o:{visible:true,geometry:{index:{array:[0,1,2,3,4,5]}}}};
  const B=new Float64Array(72);
  const set=(i,x,y,z)=>B.set([x/.0024,y/.0024,z/.0024],12*i);
  const move=x=>{set(0,x,-1,-1);set(1,x,1,-1);set(2,x,0,2);};
  move(-1);set(3,4,-1,-1);set(4,4,1,-1);set(5,4,0,2);
  const sim={fabric:{base:[[skin,6]],B},wardrobeTextiles:{
    articles:[{m}],report:{checked:true},drawCapture(){}
  }};
  const body={captureSimulation:()=>({sim,matrix:new Matrix4()})};
  const room={quiltPhysics:{},textiles:{},contactShapes:()=>[]};
  const run=()=>refineCaptureMaterial({body,room,state:{clock:1}});
  const clear=run();
  assert.equal(clear.status,'resolved',JSON.stringify(clear));
  assert.equal(clear.skinFaces,2);
  assert.equal(clear.auditStats.skinCandidateFaces,0);
  assert.ok(clear.auditStats.skinRangesReused>0);
  move(.004);
  const crossed=run();
  assert.equal(crossed.skinTopologyReused,true);
  assert.equal(crossed.auditStats.skinCandidateFaces,1);
  assert.ok(crossed.before.contact.body>0);
  assert.equal(crossed.status,'unresolved');
  // Mutating the same BufferAttribute in place must also replace the
  // cached leaf permutation before refitting the next body position.
  move(-1);
  const indices=skin.o.geometry.index.array;
  [indices[1],indices[2]]=[indices[2],indices[1]];
  const changed=run();
  assert.equal(changed.skinTopologyReused,false);
  assert.equal(changed.status,'resolved',JSON.stringify(changed));
});
