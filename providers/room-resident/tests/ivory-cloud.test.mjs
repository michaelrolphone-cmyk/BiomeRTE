import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {surfaceTriangles} from '../web/pattern-sections.js';
import {withOutfitPattern,selected,outfitKey} from '../web/ivory-cloud.js';
import {fitDimensions,outfitIdentities} from '../web/garments.js';

test('saved half-length, unrelated keys and anchoring survive an opt-in round trip',()=>{
  const state=Object.freeze({outfit:outfitKey,posture:'standing',
    wardrobeFitScales:{topAxes:{Ivory:{length:.5}},wholeAxes:{unrelated:{depth:.5}},bodyAnchoring:false}});
  const next=withOutfitPattern(state);
  assert.ok(selected(next,outfitKey));
  assert.equal(selected(state,outfitKey),false);
  assert.deepEqual(fitDimensions(next.wardrobeFitScales,next.outfit,outfitIdentities(outfitKey)),
    {top:[1,.5,1],bottom:[1,1,1]});
  assert.equal(selected(next,'Ivory'),false);
  assert.equal(selected({...next,action:'change'},outfitKey),false);
  assert.throws(()=>withOutfitPattern({...state,outfit:'Ivory'}));
  assert.deepEqual(withOutfitPattern(next,false),state);
  assert.equal(next.wardrobeFitScales,state.wardrobeFitScales);
});

test('native Surface torso participates in tailoring and all arm faces remain in collision',()=>{
  const p=Array.from({length:6},(_,i)=>new Vector3(i,i%3,0));
  const s={p,faces:[[0,1,2],[3,4,5]],global:new Map(p.map((_,i)=>[i,i])),
    skinTopology:['Surface','Arms'].map((k,i)=>({it:{k},ix:[0,1,2],off:3*i}))};
  const skin=surfaceTriangles(s);
  assert.equal(skin.length,2);
  assert.deepEqual(surfaceTriangles(s,{coreOnly:true}),[skin[0]]);
});

import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {mass} from '../web/textile_mesh.js';
import {constraints} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';
import {worldSurfaces} from '../web/wardrobe_textiles.js';
import {Matrix4} from 'three';

function sample(){
  // Intentionally unrelated material origins. Two triangles with one
  // shared seam must not acquire an arbitrary rest extension or extra mass.
  const a={id:'front',uv:[[0,0],[.1,0],[0,.1]],
    p:[[0,1,0],[.1,1,0],[0,1.1,0]],faces:[[0,1,2]],material:'cotton'};
  const b={id:'back',uv:[[4.1,2],[4,2],[4.1,1.9]],
    p:[[.1,1,0],[0,1,0],[.1,.9,0]],faces:[[0,1,2]],material:'elastane'};
  return {panels:[a,b],seams:[{name:'straight',a:['front',[0,1]],b:['back',[1,0]]}]};
}
test('shared nodes keep independent material charts, scaled mass and crease-free rest',()=>{
  const m=assemblePattern(sample(),'sample',PRESETS.cotton);
  const s=constraints(m);
  assert.equal(m.p.length,4);
  assert.equal(s.bends.length,1);
  assert.ok(shellEnergy(s,1/45).membraneJ<1e-20);
  assert.ok(Math.abs(mass(m)-.005*(PRESETS.cotton.density+PRESETS.elastane.density))<1e-10);
  const world=worldSurfaces([{m,inv:s.inv}],new Matrix4().makeScale(1.1,1.1,1.1),1,()=>false);
  assert.ok(Math.abs(mass(world.meshes[0])-mass(m)*1.21)<1e-10);
  assert.ok(shellEnergy(constraints(world.meshes[0]),1/45).membraneJ<1e-20);
});
test('an invalid join fails before the source cut is changed',()=>{
  const draft=sample();
  draft.panels[0].p[0][0]=.001;
  const before=structuredClone(draft);
  assert.throws(()=>assemblePattern(draft,'sample',PRESETS.cotton),/Disjoint seam/);
  assert.deepEqual(draft,before);
});

import {stepCloth} from '../web/textile_physics.js';
test('failed geometric postcondition rolls back both articles, history and seam state',()=>{
  const a=assemblePattern(sample(),'upper',PRESETS.cotton);
  const b=assemblePattern(sample(),'lower',PRESETS.cotton);
  for(const q of [...b.p,...b.prev])q.y-=.4;
  const ms=[a,b],snap=()=>ms.map(m=>[m.p,m.prev].map(arr=>arr.map(p=>p.toArray())));
  const before=snap();
  assert.throws(()=>stepCloth(ms,[],[],[],{dt:1/240,validateEndpoint(r){
    assert.equal(r.checked,true);
    assert.notDeepEqual(snap(),before);
    throw RangeError('endpoint probe');
  }}),/endpoint probe/);
  assert.deepEqual(snap(),before);
});

import {beginShell,solveShell,prepareAssembly,implicitMaterialObjective} from '../web/textile_shell.js';
test('joint material descent respects fixed cut coordinates, the implicit objective and free mass',()=>{
  const m=assemblePattern(sample(),'wear',PRESETS.cotton);
  const s=constraints(m),charts=structuredClone([...m.faceCharts.values()].map(c=>c.uv));
  m.p[0].x-=.009;m.prev[0].copy(m.p[0]);
  const start=m.p.map(p=>p.clone());
  const placement=prepareAssembly(s,.001,10);
  assert.ok(placement.after<placement.before);
  assert.ok(m.p.every((p,i)=>p.distanceTo(start[i])<=.001000000001&&p.equals(m.prev[i])));
  assert.ok(s.inv.every(w=>w>0));
  const dt=1/240;
  m.p[0].z+=.001;
  beginShell(s,dt);
  let objective=implicitMaterialObjective(s,dt),initial=objective;
  for(let i=0;i<6;i++){
    solveShell(s,dt);
    const next=implicitMaterialObjective(s,dt);
    assert.ok(next<=objective+Number.EPSILON);
    objective=next;
  }
  assert.ok(objective<initial);
  assert.deepEqual([...m.faceCharts.values()].map(c=>c.uv),charts);
  assert.throws(()=>prepareAssembly(s,.001,4),/at rest/);
});

import {handContact} from '../web/wardrobe_textiles.js';
test('a sewn patch only acquires native handles with two opposed touching fingertips',()=>{
  const m=assemblePattern(sample(),'wear',PRESETS.cotton),unit=.0024;
  const group={id:m.id,lookup:m.p.map((_,i)=>({i,m}))};
  // The pinch is inside the face, not at a mesh vertex.
  const center=new Vector3(.03,1.04,0).divideScalar(unit);
  const r=.004/unit;
  function engage(gap,x=0){
    const tip=z=>({r,tip:true,p:center.clone().add(new Vector3(x/unit,0,z/unit))});
    const probes=[tip(-gap/2),tip(gap/2)];
    const contact={hands:{R:{thumb:probes[0].p,index:probes[1].p,probes}},
      holds:{R:{id:m.id,probe:0,patch:[{i:0,weight:1,offset:new Vector3()}]}}};
    const handles=[],shapes=[];
    handContact(contact,[group],shapes,handles,true);
    assert.equal(shapes.length,2);
    if(!handles.length)assert.equal(contact.holds.R,null);
    return handles;
  }
  const grip=engage(.0081);
  assert.equal(grip.length,1);
  assert.ok(grip[0].capacityN>0);
  assert.equal(engage(.012).length,0);
  assert.equal(engage(.0081,.13).length,0);
});

import {garmentControls} from '../web/garments.js';
test('only the newly selected construction requests a short initialization interval',()=>{
  const sim={weave:{step(){}},list:[],fabric:{base:[[{o:{geometry:{index:{array:[0,1,2]}}}},3]],B:new Float64Array(36)},
    contact15:{drop(){},live:new Map()}};
  const clock=garmentControls({dragPlane(){},wardrobe:{[outfitKey]:['Lime','Ivory']}},sim);
  const s={outfit:outfitKey};
  clock.layers(s,outfitKey);
  assert.equal(clock.firstInterval,undefined);
  assert.equal(clock.stepTime(NaN,true),1/30);
  clock.layers(withOutfitPattern(s),outfitKey);
  assert.equal(clock.firstInterval,1/240);
  assert.equal(clock.stepTime(NaN,true),1/240);
  // Loading the portrait updates the default look at t=0 first.
  assert.equal(clock.stepTime(1,true),1/240);
  assert.equal(clock.stepTime(1,false),1/240);
  clock.prepare(withOutfitPattern(s),outfitKey,0);
  clock.layers(withOutfitPattern(s),outfitKey);
  assert.equal(clock.firstInterval,undefined);
  assert.equal(clock.stepTime(1/30,false),1/30);
  assert.equal(clock.stepTime(.1,true),1/30);
  clock.layers(s,outfitKey);
  assert.equal(clock.firstInterval,undefined);
});

import {Group,SkinnedMesh,MeshStandardMaterial,BufferGeometry,BufferAttribute} from 'three';
import {displayPattern,enrolledMeasurementBlock} from '../web/ivory-cloud.js';
test('accepted posed garment renders as unskinned actual geometry and restores original source',()=>{
 const m=assemblePattern(sample(),'sample',PRESETS.cotton),old=new SkinnedMesh(new BufferGeometry(),new MeshStandardMaterial());
 old.geometry.setAttribute('position',new BufferAttribute(new Float32Array([0,1,0,.1,1,0,0,1.1,0]),3));old.position.set(.1,.2,.3);
 const root=new Group();root.add(old);const item={o:old,source:new Float32Array([0,1,0,.1,1,0,0,1.1,0]),labels:[]};
 const view=displayPattern({m,item,slot:'bottom',group:{p:new Float32Array(3*m.p.length)}});view.draw();
 assert.notEqual(item.o,old);assert.equal(item.o.isSkinnedMesh,undefined);assert.equal(item.o.parent,root);
 assert.equal(old.visible,false);assert.deepEqual(item.o.position.toArray(),old.position.toArray());
 assert.equal(item.o.geometry.attributes.position.count,m.p.length);
 view.restore();assert.equal(item.o,old);assert.equal(old.visible,true);assert.equal(root.children.length,1);view.dispose();
});
