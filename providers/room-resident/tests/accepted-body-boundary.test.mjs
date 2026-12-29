import test from 'node:test';import assert from 'node:assert/strict';
import {AcceptedBodyBoundary,BODY_HORIZON,JointBoundary,sameDurableParent} from '../web/accepted_body_boundary.js';
import {encodePhysicalValue,decodePhysicalValue} from '../web/host_checkpoint.js';
import {Vector3,Quaternion} from 'three';
const parent={roomRevision:'r',physicalEpoch:'e',actionId:'',clock:100,x:1,z:2,posture:'standing'};
function fixture(){const b=new AcceptedBodyBoundary();
 const state={pose:[new Vector3(1,2,3),new Quaternion()],tissue:new Float64Array([.01,-.0,.02]),material:new Float64Array([.2,.4])};
 const raw=JSON.stringify(encodePhysicalValue(state));b.remember(raw,parent,12,{hands:['parent']});return {b,state,raw};}
test('retry target is phase- and interval-identical despite fresh presentation time',()=>{
 const {b}=fixture(),a=b.target({...parent,clock:800}),retry=b.target({...parent,clock:980});
 assert.equal(a.time,12+BODY_HORIZON);assert.equal(a.state.clock,100+BODY_HORIZON);assert.deepEqual(a,retry);
 const changed=b.target({...parent,clock:1800,x:1.08,roomRevision:'new'});
 assert.equal(changed.state.x,1.08);assert.equal(changed.state.roomRevision,'new');assert.equal(changed.time,a.time);
 assert.equal(b.parent.time,12);
});
test('exact durable codec restores rejected body pose, tissue and material; only joint ACK rotates parent',()=>{
 const {b,state,raw}=fixture();state.pose[0].x=9;state.tissue[0]=.3;state.material[1]=.9;
 let restored;assert.ok(b.rollback(p=>{restored=decodePhysicalValue(JSON.parse(p.raw));}));
 assert.deepEqual(restored.pose[0].toArray(),[1,2,3]);assert.equal(restored.tissue[0],.01);assert.ok(Object.is(restored.tissue[1],-0));assert.equal(restored.material[1],.4);
 assert.equal(b.parent.raw,raw);const target=b.target({...parent,clock:900});b.remember(raw,target.state,target.time,{hands:['accepted']});
 assert.equal(b.target({...parent,clock:1500}).time,12+2*BODY_HORIZON);
});
test('active action retains admitted trajectory metadata, samples physiology on accepted horizon',()=>{
 const {b}=fixture();const active={...parent,actionId:'a',physicalElapsed:.02,clock:500,progress:.1,x:2};
 const t=b.target(active);assert.equal(t.state,active);assert.equal(t.time,12+.02);
 const next={...active,physicalElapsed:.03,clock:501,progress:.2};
 const u=b.target(next,t);assert.ok(Math.abs(u.time-(12+.03))<1e-12);assert.equal(u.state.progress,.2);
 const reconstructed={...active,wardrobeCheckpoint:{controller:{previousTime:7}}};
 assert.equal(b.target(reconstructed).time,7);
});

test('joint acknowledgement rotates only on matching durable identity, including later intermediate sequence',()=>{
 const j=new JointBoundary(),state={...parent,actionId:'a',physicalElapsed:.02};
 const wardrobe={sha256:'body',frame:{clock:state.clock,elapsed:.02}};
 const receipt={revision:state.roomRevision,physicalEpoch:state.physicalEpoch,actionId:'a',wardrobeSha:'body',
  frameClock:state.clock,frameElapsed:.02,quiltSeq:2,shopSeq:4,materialDigest:'first'};
 const args={receipt,state,wardrobe,quiltSeq:2,shopSeq:4,raw:'body',roomJournal:{},phase:12,poseAt:50};
 j.acknowledge(args);const older=j.parent;
 assert.throws(()=>j.acknowledge({...args,receipt:{...receipt,quiltSeq:3}}),/does not match/);
 assert.equal(j.parent,older);
 j.acknowledge({...args,quiltSeq:3,receipt:{...receipt,quiltSeq:3,materialDigest:'second'}});
 assert.equal(j.parent.receipt.quiltSeq,3);
 assert.equal(sameDurableParent(j.parent.receipt,older.receipt),false);
 assert.equal(sameDurableParent(j.parent.receipt,{...j.parent.receipt,revision:'new-owner'}),true);
 assert.equal(sameDurableParent(j.parent.receipt,null),false);
});
