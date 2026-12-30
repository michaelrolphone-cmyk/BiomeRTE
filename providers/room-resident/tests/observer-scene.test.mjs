import test from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import * as T from 'three';
import {
  modelNodes, observerDimensions, observerOrbitDrag, posePlayer, presentationChannel, publisher, readPose, prepareObserverMaterials,captureDemand
} from '../web/observer_scene.js';

function figure(){
  const root=new T.Group(),joint=new T.Group();
  const mesh=new T.Mesh(new T.PlaneGeometry(),new T.MeshStandardMaterial());
  // These original tests exercise ordinary TRS joints. Native manually
  // authored matrices are tested separately below.
  mesh.morphTargetInfluences=[0];
  root.add(joint);
  joint.add(mesh);
  return {root,joint,mesh,g:mesh.geometry};
}
function snapshot(root,identity='room-A',immediate=false){
  // BroadcastChannel copies a frame at postMessage time, not at render time.
  return structuredClone({...readPose(modelNodes(root)),identity,immediate});
}
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-6,`${a} differs from ${b}`);

test('observer sizes are even, bounded and 720p at either 16:9 orientation',()=>{
  assert.deepEqual(observerDimensions(9/16),[720,1280]);
  assert.deepEqual(observerDimensions(16/9),[1280,720]);
  for(const aspect of [.45,.6135,.92,1,1.372,2.5]){
    const [w,h]=observerDimensions(aspect);
    assert.equal(w%2+h%2,0);
    assert.equal(Math.max(w,h),1280);
    assert.ok(Math.abs(Math.min(w,h)-1280*Math.min(aspect,1/aspect))<=1);
  }
  assert.deepEqual(observerDimensions(.01),observerDimensions(.45));
  assert.deepEqual(observerDimensions(99),observerDimensions(2.5));
});

test('a solved pose round-trips dynamic attributes, garment triangles, morphs and world matrices',()=>{
  const f=figure(),dst=figure(),{root,joint,mesh,g}=f;
  const hair=new T.Group();hair.name='Portrait hair detail';hair.add(new T.Mesh());
  root.add(hair,new T.PerspectiveCamera());
  assert.deepEqual(modelNodes(root),[root,joint,mesh]);
  root.position.x=3;joint.position.y=2;joint.scale.setScalar(2);
  mesh.position.z=.25;mesh.isSkinnedMesh=false;
  mesh.material.color.setHex(0x345678);mesh.material.opacity=.8;
  mesh.morphTargetInfluences[0]=.625;
  g.attributes.position.setX(0,7);
  g.attributes.normal.setXYZ(0,0,1,0);
  g.attributes.uv.setXY(0,.5,.25);
  g.setAttribute('color',new T.Float32BufferAttribute(new Float32Array(12).fill(.75),3));
  for(const attr of Object.values(g.attributes))attr.needsUpdate=true;
  g.index.array.set([2,1,0]);g.index.count=3;g.index.needsUpdate=true;
  g.setDrawRange(0,3);
  const expected=structuredClone(g.attributes.position.array),packet=snapshot(root);
  // A newer solver update must not alter data already in flight.
  g.attributes.position.setX(0,42);mesh.morphTargetInfluences[0]=0;
  assert.equal(g.attributes.position.array.byteLength,expected.byteLength);
  const callbacks=[];
  const player=posePlayer(dst.root,()=>callbacks.push(dst.mesh.matrixWorld.elements[14]));
  assert.equal(player.present(1),false);
  player.accept(packet,10);assert.equal(player.present(10),true);
  assert.equal(player.present(11),false);
  assert.deepEqual(callbacks,[.5]);
  assert.deepEqual(dst.mesh.getWorldPosition(new T.Vector3()).toArray(),[3,2,.5]);
  assert.deepEqual(dst.g.attributes.position.array,expected);
  assert.notEqual(dst.g.attributes.position.array,g.attributes.position.array);
  for(const k of ['normal','uv','color'])assert.deepEqual(dst.g.attributes[k].array,g.attributes[k].array);
  assert.equal(dst.mesh.morphTargetInfluences[0],.625);
  assert.equal(dst.mesh.isSkinnedMesh,false);
  assert.equal(dst.mesh.material.opacity,.8);
  assert.equal(dst.mesh.material.color.getHex(),0x345678);
  assert.deepEqual(dst.g.drawRange,g.drawRange);
  assert.equal(dst.g.index.count,3);
  assert.deepEqual(Array.from(dst.g.index.array.slice(0,3)),[2,1,0]);
});

test('the display interpolates only between solved samples and stops at the last complete pose',()=>{
  const src=figure(),dst=figure(),player=posePlayer(dst.root);
  const pose=(x,t)=>{
    src.joint.position.x=x;src.mesh.scale.setScalar(1+x);
    src.joint.rotation.y=x*Math.PI/2;
    src.mesh.morphTargetInfluences[0]=x/2;
    src.g.attributes.position.setX(0,x);src.g.attributes.position.needsUpdate=true;
    src.g.attributes.normal.setXYZ(0,x/2,0,1-x/2);src.g.attributes.normal.needsUpdate=true;
    player.accept(snapshot(src.root),t);
  };
  pose(0,100);player.present(100);
  pose(2,200);
  assert.equal(player.present(200),true);
  assert.equal(dst.joint.position.x,0);
  assert.equal(player.present(250),true);
  assert.equal(dst.joint.position.x,1);
  assert.equal(dst.mesh.scale.x,2);
  near(dst.joint.quaternion.angleTo(new T.Quaternion()),Math.PI/2);
  assert.equal(dst.mesh.morphTargetInfluences[0],.5);
  assert.equal(dst.g.attributes.position.getX(0),1);
  near(dst.g.attributes.normal.getX(0),.5);
  assert.equal(player.present(250),false);
  assert.equal(player.present(300),true);
  assert.equal(dst.g.attributes.position.getX(0),2);
  assert.equal(player.present(7000),false);
  assert.equal(dst.joint.position.x,2);
});

test('camera/outfit identity changes and active fabric edits are applied immediately',()=>{
  const src=figure(),dst=figure(),player=posePlayer(dst.root);
  for(const [t,identity,immediate] of [[10,'a',false],[60,'b',false],[90,'b',true]]){
    src.root.position.y=t;
    src.g.attributes.position.setX(0,t);src.g.attributes.position.needsUpdate=true;
    player.accept(snapshot(src.root,identity,immediate),t);
    assert.equal(player.present(t),true);
    assert.equal(dst.root.position.y,t);
    assert.equal(dst.g.attributes.position.getX(0),t);
  }
  src.joint.visible=false;
  const hidden=snapshot(src.root,'b');
  assert.deepEqual(hidden.shapes,[]);
  player.accept(hidden,120);player.present(120);
  assert.equal(dst.joint.visible,false);
  const broken=snapshot(src.root);
  broken.pose=new Float32Array(1);
  assert.throws(()=>player.accept(broken,150),/topology/i);
});

// Keep the real publisher, listener and serialization. Drive just the
// browser's channel, time and window lifecycle in a deterministic order.
function browser(t){
  let clock=100;
  const opened=[],channels=[],win=new EventTarget();
  win.open=(...args)=>opened.push(args);
  win.close=()=>{win.closed=true};
  class Channel{
    constructor(name){this.name=name;this.sent=[];channels.push(this)}
    postMessage(packet){assert.ok(!this.closed);this.sent.push(structuredClone(packet))}
    receive(data){return this.onmessage({data})}
    close(){this.closed=true}
  }
  const globals={window:win,location:new URL('http://localhost:18765/'),crypto:webcrypto,
    performance:{now:()=>clock},BroadcastChannel:Channel,sessionStorage:{getItem:()=>'fixture-render-key'}};
  for(const [name,value] of Object.entries(globals)){
    const descriptor=Object.getOwnPropertyDescriptor(globalThis,name);
    Object.defineProperty(globalThis,name,{value,configurable:true});
    t.after(()=>{if(descriptor)Object.defineProperty(globalThis,name,descriptor);else delete globalThis[name]});
  }
  return {opened,win,channels,advance:ms=>{clock+=ms}};
}

test('publisher keeps a single in-flight snapshot and resumes with the newest pose after acknowledgement',t=>{
  const {channels,opened,advance}=browser(t);
  const src=figure(),send=publisher();
  const state={observer:{id:'cam'},brain:{},appearance:{},playSetup:{},portraitVersions:[],motionLearning:{}};
  assert.equal(send.publish(src,{},'a'),false);
  assert.equal(channels.length,0);
  assert.equal(send.publish(src,state,'a'),false);
  const [channel]=channels;
  assert.equal(opened.length,1);
  assert.equal(opened[0][0].search,'');
  assert.match(opened[0][2],/noopener/);
  channel.receive({ready:true});
  assert.equal(send.publish(src,state,'a'),false);
  channel.receive({painted:true});
  assert.deepEqual(channel.sent[0].state,{observer:{id:'cam'}});
  for(let x=1;x<=20;x++){
    src.root.position.x=x;
    assert.equal(send.publish(src,state,'a'),true);
  }
  assert.equal(channel.sent.length,1);
  assert.equal(channel.sent[0].pose[0],0);
  channel.receive({ack:true});send.publish(src,state,'a');
  assert.equal(channel.sent.length,2);
  assert.equal(channel.sent[1].pose[0],20);
  advance(6500);
  assert.equal(send.publish(src,state,'a'),false);
  assert.equal(channel.closed,true);
  assert.deepEqual(channel.sent.at(-1),{stop:true});
  send.stop();
});

test('presentation acknowledges only accepted frames and closes on an invalid frame',async t=>{
  const {channels,win}=browser(t);
  let closed=0,poses=0;
  const end=presentationChannel('fixture',packet=>{
    if(!packet.valid)throw Error('invalid pose');
    poses++;
  },()=>closed++);
  t.after(end);
  const [channel]=channels;
  assert.deepEqual(channel.sent,[{ready:true}]);
  await channel.receive({valid:true});
  assert.equal(poses,1);assert.deepEqual(channel.sent.at(-1),{ack:true});
  await channel.receive({valid:false});
  assert.deepEqual(channel.sent.at(-1),{error:'invalid pose'});
  assert.equal(channel.closed,true);assert.equal(win.closed,true);assert.equal(closed,1);
  end();assert.equal(closed,1);
});

test('manual affine nodes preserve their actual native face transform and exact endpoints',()=>{
  const src=new T.Group(),dst=new T.Group(),a=new T.Group(),b=new T.Group();
  src.add(a);dst.add(b);a.matrixAutoUpdate=b.matrixAutoUpdate=false;
  const set=(x,turn)=>{a.matrix.compose(new T.Vector3(x,1.3,.2),new T.Quaternion().setFromAxisAngle(new T.Vector3(0,1,0),turn),new T.Vector3(.0024,.0024,.0024));a.matrixWorldNeedsUpdate=true;src.updateMatrixWorld(true)};
  const player=posePlayer(dst);set(0,.2);const packet=structuredClone({...readPose(modelNodes(src)),identity:'native'});
  assert.equal(packet.manual.length,1);
  assert.deepEqual(a.position.toArray(),[0,0,0]);player.accept(packet,0);player.present(0);
  assert.deepEqual(b.matrix.elements,a.matrix.elements);
  set(.3,.6);player.accept(structuredClone({...readPose(modelNodes(src)),identity:'native'}),100);player.present(150);
  assert.ok(Math.abs(b.matrix.elements[12]-.15)<1e-9);player.present(200);
  assert.deepEqual(b.matrix.elements,a.matrix.elements);
  // Sheared authored matrix is passed through without an invented lossy decomposition.
  a.matrix.elements[4]=.004;a.matrixWorldNeedsUpdate=true;player.accept(structuredClone({...readPose(modelNodes(src)),identity:'native'}),300);player.present(350);
  assert.deepEqual(b.matrix.elements,a.matrix.elements);
});

test('actual custom numeric shader values follow native poses but renderer uniforms and textures stay local',()=>{
  function actor(){
    const root=new T.Group(),m=new T.MeshStandardMaterial(),o=new T.Mesh(new T.PlaneGeometry(),m);
    const lids=new Float32Array([0,0,0,0]),gaze=new T.Matrix3(),map=new T.Texture();
    m.onBeforeCompile=shader=>Object.assign(shader.uniforms,{lids:{value:lids},gaze:{value:gaze},customTexture:{value:map}});
    root.add(o);const key=m.customProgramCacheKey(),shader={uniforms:{rendererOwned:{value:77}}};
    prepareObserverMaterials(root,{compile(){m.onBeforeCompile(shader,this)}},null,null);
    assert.equal(m.customProgramCacheKey(),key);
    return {root,m,lids,gaze,map,shader};
  }
  const a=actor(),b=actor(),player=posePlayer(b.root);
  a.lids.set([1,2,3,4]);a.gaze.set(0,1,0,-1,0,0,0,0,1);
  let packet=snapshot(a.root);const uniforms=packet.shapes[0].uniforms;
  assert.deepEqual(Object.keys(uniforms).sort(),['gaze','lids']);
  player.accept(packet,100);player.present(100);
  assert.deepEqual([...b.lids],[...a.lids]);assert.deepEqual(b.gaze.elements,a.gaze.elements);
  assert.equal(b.shader.uniforms.rendererOwned.value,77);assert.equal(b.shader.uniforms.customTexture.value,b.map);
  a.lids.set([5,6,7,8]);player.accept(snapshot(a.root),200);player.present(250);
  assert.deepEqual([...b.lids],[3,4,5,6]);player.present(300);assert.deepEqual([...b.lids],[5,6,7,8]);
  // Newly compiled program variants must receive the same actual uniform state.
  const shader={uniforms:{rendererOwned:{value:17}}};b.m.onBeforeCompile(shader,{});
  assert.deepEqual([...shader.uniforms.lids.value],[5,6,7,8]);
  assert.equal(shader.uniforms.rendererOwned.value,17);
});

test('five CSS pixels move smoothly and both poles reverse without accumulated dead zones',()=>{
 for(const [w,h] of [[360,640],[640,360],[400,260],[1280,720]]){
  const aspect=Math.max(.45,Math.min(2.5,w/h));
  for(const lens of ['room','follow']){
   const a=observerOrbitDrag(0,0,5,5,w,h,lens,aspect);
   near(a.yaw,-10*Math.PI/w);near(a.pitch,5*Math.PI/h);
   const top=observerOrbitDrag(a.yaw,a.pitch,0,10000,w,h,lens,aspect);
   const bottom=observerOrbitDrag(a.yaw,a.pitch,0,-10000,w,h,lens,aspect);
   near(observerOrbitDrag(top.yaw,top.pitch,0,-5,w,h,lens,aspect).pitch,top.pitch-5*Math.PI/h);
   near(observerOrbitDrag(bottom.yaw,bottom.pitch,0,5,w,h,lens,aspect).pitch,bottom.pitch+5*Math.PI/h);
   assert.deepEqual(observerOrbitDrag(a.yaw,a.pitch,5,5,0,0,lens,aspect),a);
  }
 }
});

test('hosted camera activation follows independent demand and releases an idle display',t=>{
  const {channels,opened,advance}=browser(t),src=figure();
  const send=publisher({resident:true,onDemand:true});
  const idle={execution:{frame:1}},active={...idle,observer:{id:'active'}};
  assert.deepEqual(captureDemand(active),{eyes:false,phone:false});
  assert.deepEqual(captureDemand({execution:{eyeDemand:true}}),{eyes:true,phone:false});
  assert.deepEqual(captureDemand({motor:{},recording:{}}),{eyes:true,phone:true});
  assert.deepEqual(captureDemand({shutter:true}),{eyes:false,phone:true});
  assert.equal(send.publish(null,idle,'room'),false);
  assert.equal(opened.length,0);
  assert.equal(send.publish(src,active,'room'),false);
  channels[0].receive({ready:true});
  assert.equal(channels[0].sent.length,1);
  send.publish(null,idle,'room');
  assert.equal(channels[0].sent.length,1);
  advance(8100);send.publish(null,idle,'room');
  assert.equal(channels[0].closed,true);
  send.publish(src,active,'room');
  assert.equal(channels.length,2);
  send.stop();
});

test('resident presentation retains exactly the latest completed pose during cold start and backpressure',t=>{
  const {channels,opened}=browser(t);
  const src=figure(),send=publisher({resident:true});
  const emit=n=>{src.root.position.x=n;send.publish(src,{execution:{frame:n}},'room');};
  emit(1);emit(2);
  const [channel]=channels;
  assert.match(opened[0][0].hash,/resident=1/);
  src.root.position.x=99;
  channel.receive({ready:true});
  assert.equal(channel.sent[0].pose[0],2);
  assert.equal(channel.sent[0].immediate,true);
  emit(3);emit(4);
  assert.equal(channel.sent.length,1);
  channel.receive({ack:true});
  assert.equal(channel.sent.length,2);
  assert.equal(channel.sent[1].state.execution.frame,4);
  send.stop();
});

import {mountSolvedGeometry} from '../web/solved_geometry.js';
test('sewn surface on an enrolled SkinnedMesh renders and raycasts without a second skin pass',()=>{
  const source=new T.SkinnedMesh(new T.BoxGeometry(),new T.MeshStandardMaterial());
  const copy=new T.SkinnedMesh(new T.BoxGeometry(),new T.MeshStandardMaterial());
  const original=source.geometry,dest=copy.geometry,read=source.getVertexPosition;
  const plane=new T.PlaneGeometry(2,2,2,2);
  const unmount=mountSolvedGeometry(source,plane);
  const player=posePlayer(copy);
  function send(now){
    player.accept(structuredClone({...readPose(modelNodes(source)),immediate:true}),now);
    player.present(now);
  }
  send(1);
  for(const m of [source,copy]){
    assert.equal(m.isSkinnedMesh,false);
    assert.deepEqual(m.geometry.index.array,plane.index.array);
    assert.deepEqual(m.getVertexPosition(0,new T.Vector3()).toArray(),[-1,1,0]);
    const ray=new T.Raycaster(new T.Vector3(.1,.2,2),new T.Vector3(0,0,-1));
    assert.equal(ray.intersectObject(m)[0].distance,2);
  }
  unmount();send(2);
  assert.equal(source.geometry,original);
  assert.equal(copy.geometry,dest);
  for(const m of [source,copy]){
    assert.equal(m.getVertexPosition,read);
    assert.equal(m.isSkinnedMesh,true);
  }
});

test('local accepted pose waiter clears on explicit presentation stop instead of blocking physical work',async t=>{
  const {channels}=browser(t),src=figure(),send=publisher({resident:true,localSession:'local'});
  send.publish(src,{clock:1},'room');const pending=send.waitForPose();send.stop();assert.equal(await pending,false);
});

test('long synchronous local work allows queued presentation events to run before expiring a healthy child',async t=>{
  const {channels,advance}=browser(t),src=figure(),send=publisher({resident:true,localSession:'local'});
  send.publish(src,{clock:1},'room');const [channel]=channels;
  channel.receive({ready:true});channel.receive({ack:true});channel.receive({painted:true});
  advance(65000);
  assert.equal(send.publish(src,{clock:2},'room'),true);
  const pending=send.waitForPose();
  assert.equal(channels.length,1);assert.equal(channel.sent[1].state.clock,2);
  channel.receive({alive:true});channel.receive({ack:true});
  assert.equal(await pending,true);send.stop();
});

test('appended accepted dense replacement maps to its enrolled logical mesh and restores authored surface',()=>{
 const make=()=>{const root=new T.Group(),mesh=new T.SkinnedMesh(new T.BoxGeometry(),new T.MeshStandardMaterial());
   mesh.name='authored garment';root.add(mesh);return {root,mesh}};
 const a=make(),b=make(),sourceOriginal=a.mesh.geometry,destOriginal=b.mesh.geometry;
 const dense=new T.PlaneGeometry(2,2,12,8),view=new T.Mesh(dense,a.mesh.material.clone());
 view.name=a.mesh.name;view.visible=true;a.root.add(view);a.mesh.visible=false;
 const sourceNodes=modelNodes(a.root),childNodes=modelNodes(b.root);
 assert.equal(sourceNodes.length,childNodes.length);assert.equal(sourceNodes[1],view);
 const frame=structuredClone({...readPose(sourceNodes),identity:'same',immediate:true});
 assert.equal(frame.shapes[0].solved,true);
 const player=posePlayer(b.root);player.accept(frame,1);player.present(2);
 assert.equal(b.mesh.isSkinnedMesh,false);assert.deepEqual(b.mesh.geometry.attributes.position.array,dense.attributes.position.array);
 assert.deepEqual(b.mesh.geometry.index.array,dense.index.array);
 assert.deepEqual(b.mesh.getVertexPosition(0,new T.Vector3()).toArray(),Array.from(dense.attributes.position.array.slice(0,3)));
 a.root.remove(view);a.mesh.visible=true;
 player.accept(structuredClone({...readPose(modelNodes(a.root)),identity:'same',immediate:true}),3);player.present(4);
 assert.equal(b.mesh.isSkinnedMesh,true);assert.equal(b.mesh.geometry,destOriginal);assert.equal(a.mesh.geometry,sourceOriginal);
});

test('resident uses exact accepted eye basis without owner demand or double parenting',async()=>{
  const {installEyeBasis,residentEyeExposure}=await import('../web/observer_scene.js');
  const head=new T.Group(),native=new T.PerspectiveCamera(79,9/16,.045,40);
  head.position.set(1.3,1.47,-.8);head.rotation.set(.14,-1.06,.28);
  head.add(native);native.position.set(.03,.08,.02);native.rotation.x=.05;
  native.updateWorldMatrix(true,false);
  const basis={matrix:native.matrixWorld.toArray(),fov:native.fov,near:native.near,far:native.far};
  const source={id:'pose',clock:123,cameraBases:{eyes:basis}};
  const pose={bodyClock:123,captureSource:source,materialPending:true};
  const state={roomRevision:'rev',portraitDigest:'portrait',clock:123};
  const response={demand:null,outfit:'top',revision:'rev',portraitDigest:'portrait'};
  const exposure=residentEyeExposure(pose,state,response,'portrait','top');
  assert.equal(exposure.pending,true);
  const view=installEyeBasis(new T.PerspectiveCamera(),exposure.camera);
  assert.deepEqual(view.matrixWorld,native.matrixWorld);
  assert.deepEqual(view.projectionMatrix,native.projectionMatrix);
  head.position.x+=1;
  native.updateWorldMatrix(true,false);
  assert.notDeepEqual(view.matrixWorld,native.matrixWorld);
  for(const patch of [{revision:'other'},{outfit:'other'},{portraitDigest:'other'},{eyeSourceId:'pose'}])
    assert.equal(residentEyeExposure(pose,state,{...response,...patch},'portrait','top'),null);
  assert.equal(residentEyeExposure({...pose,bodyClock:121},state,response,'portrait','top'),null);
});

test('only recent successful uploads of this local camera suppress fallback',t=>{
  const {channels,advance}=browser(t),src=figure();
  const send=publisher({resident:true,localSession:'local'});
  const a={observer:{id:'one'}},b={observer:{id:'two'}};
  assert.equal(send.publish(src,a,'room'),false);
  const [channel]=channels;channel.receive({ready:true});channel.receive({ack:true});
  assert.equal(send.paintedFor(a.observer),false);
  channel.receive({painted:true,generation:'one'});
  assert.equal(send.publish(src,a,'room'),true);
  assert.equal(send.publish(src,b,'room'),false);
  advance(4100);channel.receive({alive:true});
  assert.equal(send.publish(src,a,'room'),false);
  channel.receive({painted:true,generation:'two'});
  assert.equal(send.paintedFor(b.observer),true);
  send.stop();
});

test('frozen accepted pose remains unchanged while archive uploads and cannot supersede a newer publication',t=>{
  const {channels}=browser(t),src=figure(),send=publisher({resident:true,localSession:'fixture'});
  const state={clock:12,roomRevision:'r',physicalEpoch:'e',observer:{id:'cam'}},source={id:'original',clock:12,roomRevision:'r'};
  send.start();const [channel]=channels;channel.receive({ready:true});
  src.root.position.x=2;
  const frozen=send.freezePose(src,state,'body',true,null,{poseAt:1,poseClock:12,captureSource:{id:'original',clock:12,archiving:true}});
  assert.ok(frozen);assert.equal(channel.sent.length,0);
  src.root.position.x=99;state.clock=13;
  assert.equal(send.publishFrozen(frozen,{...source,id:'wrong'}),false);assert.equal(channel.sent.length,0);
  send.publishFrozen(frozen,source);
  assert.equal(channel.sent[0].pose[0],2);assert.equal(channel.sent[0].state.clock,12);
  assert.equal(channel.sent[0].acceptedPose.captureSource.archiving,undefined);channel.receive({ack:true});
  const older=send.freezePose(src,{...state,clock:13},'body',true,null,{poseAt:2,poseClock:13,captureSource:{id:'older',clock:13,archiving:true}});
  send.publish(src,{...state,clock:13},'body',true,null,{poseAt:3,poseClock:13,captureSource:{id:'newer',clock:13}});
  channel.receive({ack:true});
  assert.equal(send.publishFrozen(older,{id:'older',clock:13,roomRevision:'r'}),false);
  assert.equal(channel.sent.filter(x=>x.acceptedPose).length,2);
  send.stop();
});
