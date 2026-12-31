import test from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {measureTactile} from '../web/body_tactile.js';

const V=(...xyz)=>new T.Vector3(...xyz);
const UNIT=.0024;
function rig(count=1){
  const parent=new T.Group(),root=new T.Group();
  parent.add(root);
  const hand=side=>({probes:Array.from({length:count},(_,i)=>({
    p:V(side*i,0,0),r:3,name:'pad'+(i%6),tip:i%5===0
  }))});
  return {root,list:[],contact15:{hands:{L:hand(-1),R:hand(1)}}};
}
function add(sim,name,o,details={}){
  o.name=name;sim.root.add(o);
  const entry={o,id:name,...details};sim.list.push(entry);
  return entry;
}
function skin(g){
  const m=new T.SkinnedMesh(g,new T.MeshBasicMaterial());
  const bones=[new T.Bone(),new T.Bone()];
  m.add(...bones);m.bind(new T.Skeleton(bones));
  const n=g.attributes.position.count;
  g.setAttribute('skinWeight',new T.Float32BufferAttribute(new Float32Array(n*4),4));
  g.setAttribute('skinIndex',new T.Uint16BufferAttribute(new Uint16Array(n*4),4));
  for(let i=0;i<n;i++){
    g.attributes.skinIndex.setXYZW(i,0,1,0,0);
    g.attributes.skinWeight.setXYZW(i,.7,.3,0,0);
  }
  return m;
}

// Independent oracle. No spatial pruning, no palette or cached coordinates.
function brute(sim,p){
  const parent=sim.root.parent,tri=new T.Triangle(),q=V();
  let best=Infinity,winner;
  for(const {o,id,freeWorld} of sim.list){
    if(!o.visible)continue;
    const g=o.geometry;
    const points=Array.from({length:g.attributes.position.count},(_,i)=>freeWorld
      ? V().fromArray(freeWorld,3*i).multiplyScalar(UNIT).applyMatrix4(parent.matrixWorld)
      : o.getVertexPosition(i,V()).applyMatrix4(o.matrixWorld));
    const vertex=i=>points[g.index?g.index.getX(i):i];
    for(let i=0,n=g.index?.count??points.length;i<n;i+=3){
      tri.set(vertex(i),vertex(i+1),vertex(i+2));
      if(!(tri.getArea()>0))continue;
      tri.closestPointToPoint(p,q);
      const d=p.distanceToSquared(q);
      if(d>=best)continue;
      best=d;winner={surface:id,distance:Math.sqrt(d),point:q.clone(),normal:tri.getNormal(V())};
    }
  }
  return winner;
}

test('all 58 probes agree with exhaustive posed triangles, including unflagged deformation',()=>{
  const sim=rig(29),parent=sim.root.parent;
  parent.scale.set(1.5,.8,.9);parent.rotation.set(.17,.8,-.03);parent.position.set(1,2,-.7);
  const g=new T.PlaneGeometry(.15,.07,9,6);
  const arm=skin(g),bone=arm.skeleton.bones[1];
  add(sim,'arm',arm);arm.rotation.x=-.3;
  const faceGeo=new T.PlaneGeometry(.083,.11,7,5);
  const morph=faceGeo.attributes.position.clone();
  for(let i=0;i<morph.count;i++)morph.setZ(i,-.03);
  faceGeo.morphAttributes.position=[morph];
  const face=skin(faceGeo);face.position.x=.012;
  add(sim,'face',face);
  const cloth=new T.PlaneGeometry(.25,.13,8,4).toNonIndexed();
  const free=Float32Array.from(cloth.attributes.position.array,v=>v/UNIT);
  add(sim,'cloth',new T.Mesh(cloth),{cloth:true,freeWorld:free});
  add(sim,'attachment',new T.Mesh(g)).o.position.set(-.05,.002,.027);
  const observed=new Set();
  for(let k=0;k<8;k++){
    bone.position.set(.008*k,-.02,.04*Math.cos(k*.79));
    bone.rotation.y=.05*k;
    arm.visible=k!==4;
    face.morphTargetInfluences[0]=.13*k;
    for(let i=0;i<free.length;i+=3)free[i+2]=Math.sin(.8*k)*12-1.8;
    // No needsUpdate. Native sources and weights can be edited between reads.
    for(let i=0;i<g.attributes.position.count;i++){
      g.attributes.position.setZ(i,.002*Math.cos(i+k));
      g.attributes.skinWeight.setXYZW(i,.8-k*.08,.3+k*.07,0,0);
      g.attributes.skinIndex.setY(i,k===5?0:1);
    }
    for(const {probes} of Object.values(sim.contact15.hands))
      for(const [i,probe] of probes.entries()){
        probe.p.y=Math.cos(.3*i+k)*10;
        probe.p.z=Math.sin(i+.7*k)*13;
      }
    parent.updateMatrixWorld(true);
    const {hands}=measureTactile(sim);
    for(const hand of Object.values(hands)){
      assert.equal(hand.measured,29);
      for(const hit of hand.probes){
        const expected=brute(sim,V().fromArray(hit.probeCenter));
        observed.add(hit.surface);
        assert.equal(hit.surface,expected.surface);
        assert.ok(Math.abs(hit.centerDistanceM-expected.distance)<1e-12);
        assert.ok(V().fromArray(hit.point).distanceTo(expected.point)<1e-12);
        assert.ok(V().fromArray(hit.normal).distanceTo(expected.normal)<1e-10);
      }
    }
  }
  assert.deepEqual(observed,new Set(['cloth','face','arm','attachment']));
});

test('rejects distant skinned triangles before refitting and refits once when the surface moves in reach',()=>{
  const sim=rig(29),g=new T.PlaneGeometry(1,1),o=skin(g);
  const index=new T.InterleavedBufferAttribute(new T.InterleavedBuffer(new Uint16Array([0,0,2,0,1,0,2,0,3,0,1,0]),2),1,0);
  let reads=0;const get=index.getX.bind(index);
  index.getX=i=>{reads++;return get(i)};
  g.setIndex(index);
  add(sim,'skin',o);
  const near=add(sim,'near',new T.Mesh(new T.PlaneGeometry(1,1))).o;
  near.position.z=.03;
  for(const b of o.skeleton.bones)b.position.z=.8;
  assert.equal(measureTactile(sim).hands.left.closest.surface,'near');
  assert.equal(reads,0);
  for(const b of o.skeleton.bones)b.position.z=.002;
  const report=measureTactile(sim);
  assert.equal(report.contacts.length,58);
  assert.equal(report.hands.right.closest.surface,'skin');
  assert.equal(reads,index.count);
  for(let i=0;i<g.attributes.position.count;i++)g.attributes.position.setZ(i,1);
  assert.equal(measureTactile(sim).hands.left.closest.surface,'near');
  assert.equal(reads,index.count);
});

test('same-length index replacement in place, draw range, own-hand exclusion and seam tie order stay live',()=>{
  const sim=rig(),g=new T.BufferGeometry();
  g.setAttribute('position',new T.Float32BufferAttribute([-1,-1,.1,1,-1,.1,0,1,.1,-1,-1,0,1,-1,0,0,1,0],3));
  g.setIndex([0,1,2,3,4,5]);g.setDrawRange(0,3);
  add(sim,'first',new T.Mesh(g));
  const second=add(sim,'second',new T.Mesh(new T.PlaneGeometry(1,1)));
  second.o.position.z=.02;
  assert.equal(measureTactile(sim).hands.left.closest.surface,'second');
  g.index.array.set([3,4,5,0,1,2]);
  assert.equal(measureTactile(sim).hands.left.closest.surface,'first');
  g.setDrawRange(3,3);
  assert.equal(measureTactile(sim).hands.left.closest.surface,'second');
  g.setDrawRange(0,6);second.o.position.z=0;
  assert.equal(measureTactile(sim).hands.left.closest.surface,'first');
  sim.list[0].labels=[['Palm.L',2]];
  const {hands}=measureTactile(sim);
  assert.equal(hands.left.closest.surface,'second');
  assert.equal(hands.right.closest.surface,'first');
});
