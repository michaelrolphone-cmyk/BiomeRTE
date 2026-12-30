import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {contactOrderIdentity,exportContactOrder,importContactOrder} from '../web/textile_contact.js';
import {panel,V} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {stepClothAsync,constraints} from '../web/textile_physics.js';
import {kinematicSurfaceProjector} from '../web/textile_kinematic_surface.js';
import {LocalPhysicalDriver,physicalBytes,physicalValues,localPhysicalInput} from '../web/textile_local_trial.js';

test('binary64 codec keeps signed zero and exact views and rejects malformed state',()=>{
 const a=new Float64Array([22,-0,0,Number.MIN_VALUE,-Number.MAX_VALUE,13]).subarray(1,5);
 const s=physicalBytes(a);
 assert.equal(s,Buffer.from(a.buffer,a.byteOffset,a.byteLength).toString('base64'));
 assert.deepEqual(physicalValues(s,a.length),a);
 assert.throws(()=>physicalValues(s,a.length-1));
 assert.throws(()=>physicalValues(s+'!',a.length));
 for(const bad of [NaN,Infinity,-Infinity])assert.throws(()=>physicalValues(physicalBytes([bad]),1));
});

// The real worker dispatcher and the real renderer endpoint, using CPU
// integration in-process. This exercises ownership, not device admission.
test('local references follow committed pose across rejection, replay and negotiation',async t=>{
 const prior=process.env.TEXTILE_PHYSICAL_LOCAL;
 process.env.TEXTILE_PHYSICAL_LOCAL='1';
 t.after(()=>{if(prior===undefined)delete process.env.TEXTILE_PHYSICAL_LOCAL;else process.env.TEXTILE_PHYSICAL_LOCAL=prior;});
 const {dispatchSessionFrame:dispatch}=await import('../textile_session_worker.mjs?client-references');
 const {dispatchSessionFrame:spliced}=await import('../textile_session_worker.mjs?client-splice');
 let base,pending;
 const hash=s=>createHash('sha256').update(s).digest('hex');
 const m=panel({id:'cloth',width:.04,length:.04,pitch:.02,material:PRESETS.cotton,center:[0,.5,0]});
 const p=[V(0,.7,0),V(.04,.7,0),V(.04,.7,.04)];
 const body={p,prev:p.map(v=>v.clone()),faces:[[0,1,2]],id:'skin',material:PRESETS.cotton,
   kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{}};
 const profile={},opts={dt:1/240,profile,passes:6,gravity:0,physicalContactEachSweep:true,physicalContact:kinematicSurfaceProjector(body,constraints)};
 let id,parent,advertise=true,checks=0;
 const packets=[],finishes=[],faults=[],endpointTimes=[];
 const driver=new LocalPhysicalDriver(async q=>{
   if(q.kind==='local-physical-close')return;
   if(q.kind==='local-physical-finish'){
     endpointTimes.push(profile.endpointMs);
     const r=dispatch({kind:q.accept?'commit':'reject-local',...id,seq:q.seq,inputHash:q.inputHash,stateHash:q.stateHash});
     const ack=spliced({kind:q.accept?'commit':'reject-local',...id,seq:q.seq,inputHash:q.inputHash,stateHash:q.stateHash});
     assert.deepEqual(ack,r);
     if(q.accept){parent=r;base=pending;}
     finishes.push([q.accept,r.seq,r.stateHash]);
     return {mode:'local-physical-finished',session:q.session,accepted:q.accept,seq:r.seq,stateHash:r.stateHash};
   }
   if(q.asset){
     const asset=JSON.stringify(q.asset);
     id={protocol:'textile-session/2',epoch:q.session,kernel:'fixture',assetHash:hash(asset)};
     parent=dispatch({kind:'init',...id,asset,bodyFrame:q.previousBodyFrame});
     assert.deepEqual(spliced({kind:'init',...id,asset,bodyFrame:q.previousBodyFrame}),parent);
     base=Buffer.from(parent.checkpoint.stateBytes,'base64');
   }
   packets.push(q.input.localPhysical.skin);
   const input=JSON.stringify({...q.input,previousBodyFrame:q.previousBodyFrame,geometry:false,checkpoint:true});
   const r=dispatch({kind:'propose',...id,seq:parent.seq+1,previousHash:parent.stateHash,input,inputHash:hash(input)});
   const other=spliced({kind:'propose',...id,seq:parent.seq+1,previousHash:parent.stateHash,input,inputHash:hash(input),localSplice:1});
   const {codec,baseHash,data,offset,count,at,length}=other.stateDelta;
   assert.equal(codec,'local-splice-v1');assert.equal(baseHash,hash(base));
   assert.equal(other.checkpoint,undefined);assert.equal(count>0,parent.seq>0);
   const literal=Buffer.from(data,'base64');
   pending=Buffer.concat([literal.subarray(0,at),base.subarray(offset,offset+count),literal.subarray(at)]);
   assert.equal(pending.length,length);assert.equal(hash(pending),r.stateHash);
   assert.equal(other.stateHash,r.stateHash);assert.equal(pending.toString('base64'),r.checkpoint.stateBytes);
   assert.deepEqual(other.sensory,r.sensory);
   if(!advertise)delete r.localReferences;
   if(parent.seq&&advertise){
     const renderState=JSON.parse(pending),prior=JSON.parse(base);
     for(const [i,row] of renderState.meshes.entries()){
       assert.deepEqual(row.contactOrder,prior.meshes[i].contactOrder);
       delete row.contactOrder;row.orderParent=true;
     }
     return {mode:'local-physical-candidate',session:q.session,receipt:r,
       rendererCodec:q.rendererCodec,renderState,checkpoint:{seq:r.seq,stateHash:r.stateHash}};
   }
   return {mode:'local-physical-candidate',session:q.session,receipt:r,checkpoint:r.checkpoint};
 },r=>{if(r.mode==='local')faults.push(r.reason);});
 const run=(reject=false)=>stepClothAsync([m],[],[],[],{...opts,
   localPhysicalCandidate:(...args)=>driver.propose(...args,{roomRevision:1,physicalEpoch:1,actionId:'trial 🧵'}),
   validateEndpoint(){checks++;if(reject)throw RangeError('independent endpoint rejected');}});
 const full=localPhysicalInput([m],[],[],opts,'cold').localPhysical.skin;
 await run();
 assert.equal(JSON.stringify(packets[0]),JSON.stringify(full));
 const accepted=parent.stateHash,order=contactOrderIdentity(m);
 assert.ok(order);
 p[0].x=-0;body.sweepRevision={};
 await assert.rejects(run(true),/independent endpoint rejected/);
 assert.equal(profile.localClient.orderReuseCount,1);
 assert.equal(contactOrderIdentity(m),order);
 assert.equal(profile.endpointMs,endpointTimes[1]);
 for(const name of ['prepareMs','encodeMs','proposalRoundTripMs','decodeMs','adoptMs','rollbackOrderMs','finishRoundTripMs'])
   assert.ok(Number.isFinite(profile.localClient[name])&&profile.localClient[name]>=0,name);
 assert.deepEqual(finishes[1],[false,1,accepted]);
 assert.deepEqual(Object.keys(packets[1]),['p']);
 assert.ok(Object.is(physicalValues(packets[1].p,9)[0],-0));
 await run();
 assert.deepEqual(packets[2],packets[1]);
 assert.equal(profile.localClient.orderReuseCount,1);
 assert.equal(contactOrderIdentity(m),order);
 body.prev[0].x=-0;body.sweepRevision={};advertise=false;
 await run();
 assert.deepEqual(packets[3],{});
 await run();
 assert.deepEqual(Object.keys(packets[4]),['p','prev','order']);
 assert.deepEqual(faults,[]);
 assert.equal(checks,5);
 assert.equal(profile.endpointMs,endpointTimes[4]);
 assert.equal(parent.seq,4);
 advertise=true;
 const replaced=contactOrderIdentity(m);
 importContactOrder(m,constraints,exportContactOrder(m));
 assert.notEqual(contactOrderIdentity(m),replaced);
 await run();
 assert.equal(profile.localClient.orderReuseCount,0); // new local owner
 await run();
 assert.equal(profile.localClient.orderReuseCount,1);
 assert.deepEqual(faults,[]);
 driver.invalidate();
});

test('staged body order is checked once and materialized exactly on CPU consumption',async()=>{
 const {stageKinematicOrder,deviceSurfaceFor}=await import('../web/textile_kinematic_surface.js');
 const {kinematicTriangleQuery,exportContactOrder}=await import('../web/textile_contact.js');
 const p=[V(0,.7,0),V(.04,.7,0),V(.04,.7,.04),V(0,.7,.04)];
 const body={p,prev:p.map(v=>v.clone()),faces:[[0,1,2],[0,2,3]],id:'surface',material:PRESETS.cotton,
    kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{}};
 const original={...body};
 kinematicTriangleQuery(original);
 const order=exportContactOrder(original);
 for(const corrupt of [
   q=>q.edges[0]=q.edges[1],q=>q.topology.edges[0].reverse(),q=>q.topology.edges.pop(),
   q=>q.triangles.reverse().pop(),q=>q.topology.faces[1][0]=1,q=>q.edges[0]=.5
 ]){
   const q=structuredClone(order);corrupt(q);
   assert.throws(()=>stageKinematicOrder(body,q));
 }
 const token=stageKinematicOrder(body,order);
 const project=kinematicSurfaceProjector(body,constraints);
 const cloth=panel({id:'cloth',width:.04,length:.04,pitch:.02,material:PRESETS.cotton,center:[0,.5,0]});
 const desc=deviceSurfaceFor(project,0,1,cloth,true);
 assert.equal(desc.identity,token);
 assert.deepEqual(desc.order,order);
 assert.equal(exportContactOrder(body),null);
 cloth.contactEstimate={forceN:0};
 assert.equal(project([cloth],1/240,0,1),0);
 assert.deepEqual(exportContactOrder(body),order);
});

test('retaining checked identical contact order refreshes actual sweep candidates',async()=>{
 const {softContacts,exportContactOrder,importContactOrder,contactOrderIdentity,retainContactOrder}=await import('../web/textile_contact.js');
 const make=()=>[panel({id:'a',width:.06,length:.06,pitch:.015,material:PRESETS.cotton,center:[0,.5,0]}),panel({id:'b',width:.06,length:.06,pitch:.015,material:PRESETS.cotton,center:[0,.504,0]})];
 const a=make(),b=make();
 for(const pair of [a,b])softContacts(pair,constraints,1/240,null,{},null,true);
 const ids=a.map(contactOrderIdentity);assert.ok(ids.every(Boolean));
 const orders=a.map(exportContactOrder);assert.deepEqual(orders,b.map(exportContactOrder));
 for(const [i,m] of a.entries())assert.ok(retainContactOrder(m,ids[i]));
 for(const [i,m] of b.entries())importContactOrder(m,constraints,orders[i]);
 for(const pair of [a,b])for(const v of pair[1].p)v.y-=.004;
 const check=pair=>softContacts(pair,constraints,1/240,null,{},null,true).witnesses.map(w=>({a:w.a.id,b:w.b.id,depth:w.depth,ids:w.ids}));
 assert.deepEqual(check(a),check(b));assert.ok(check(a).length>0);
 assert.deepEqual(a.map(exportContactOrder),b.map(exportContactOrder));
 assert.equal(retainContactOrder(a[0],Symbol()),false);
});

test('superseded actual owner never falls through to local physical replay',async()=>{
 const m=panel({id:'owner-race',width:.04,length:.04,pitch:.02,material:PRESETS.cotton,center:[0,.5,0]});
 const positions=m.p.map(v=>v.toArray()),previous=m.prev.map(v=>v.toArray());let checked=0;const receipts=[];
 const driver=new LocalPhysicalDriver(async()=>({mode:'superseded',reason:'Physical owner superseded (actionId)'}),r=>receipts.push(r));
 await assert.rejects(stepClothAsync([m],[],[],[],{dt:1/240,
   localPhysicalCandidate:(...args)=>driver.propose(...args,{roomRevision:1,physicalEpoch:1,actionId:'old'}),
   validateEndpoint(){checked++;}}),e=>e.name==='AbortError');
 assert.equal(checked,0);assert.deepEqual(m.p.map(v=>v.toArray()),positions);assert.deepEqual(m.prev.map(v=>v.toArray()),previous);
 assert.deepEqual(receipts,[{mode:'superseded',reason:'Physical owner superseded (actionId)'}]);
});

test('native numerical exhaustion owns rollback and never replays browser substeps',async()=>{
 const m=panel({id:'numerical-exhaustion',width:.04,length:.04,pitch:.02,material:PRESETS.cotton,center:[0,.5,0]});
 const positions=m.p.map(v=>v.toArray()),previous=m.prev.map(v=>v.toArray());let checked=0,calls=0;const receipts=[];
 const detail={nativeOuterRejected:true,gain:1e-4,unresolvedJ:2e-4},numerical={nativeOuterRejected:3};
 const driver=new LocalPhysicalDriver(async()=>{calls++;return {mode:'numerical-rejected',reason:'Unresolved cloth energy',detail,numerical};},r=>receipts.push(r));
 await assert.rejects(stepClothAsync([m],[],[],[],{dt:1/240,
   localPhysicalCandidate:(...args)=>driver.propose(...args,{roomRevision:1,physicalEpoch:1,actionId:'physical'}),
   validateEndpoint(){checked++;}}),e=>e.physicalNumericalRejected&&e.detail.gain===detail.gain);
 assert.equal(calls,1);assert.equal(checked,0);assert.deepEqual(m.p.map(v=>v.toArray()),positions);assert.deepEqual(m.prev.map(v=>v.toArray()),previous);
 assert.deepEqual(receipts,[{mode:'numerical-rejected',reason:'Unresolved cloth energy',numerical}]);
});
