// Real renderer-side callback and existing asynchronous integrator,
// talking to a private test data plane on this same machine.
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepClothAsync,stepCloth} from '../web/textile_physics.js';
import {kinematicSurfaceProjector,bindOrientedClosedSkin} from '../web/textile_kinematic_surface.js';
import {kinematicSurfaceContacts,softContacts} from '../web/textile_contact.js';
import {auditOutfit} from '../web/outfit-audit.js';
import {surfaceTriangles} from '../web/pattern-sections.js';
import {LocalPhysicalDriver,physicalBytes} from '../web/textile_local_trial.js';
const V=(...v)=>new Vector3(...v),dt=1/240;
function sample(){
 const n=4,p=[],uv=[],faces=[];
 for(let j=0;j<=n;j++)for(let i=0;i<=n;i++){p.push([(i-2)*.015,.5,(j-2)*.015]);uv.push([i*.015,j*.015]);if(i&&j){const k=j*(n+1)+i;faces.push([k-n-2,k-1,k],[k-n-2,k,k-n-1]);}}
 const m=assemblePattern({panels:[{id:'cloth',p,uv,faces,material:'cotton'}],seams:[]},'worn',PRESETS.cotton);m.stepSeconds=dt;m.refinement=2;m.refinementPhase=1;return m;
}
function body(y,oldY){
 const p=[V(0,y,0),V(-.003,y+.008,.003),V(.003,y+.008,.003),V(0,y+.008,-.004)],prev=p.map(v=>v.clone().add(V(0,oldY-y,0)));
 let faces=[[0,1,2],[0,2,3],[0,3,1],[1,3,2]];
 if(faces.reduce((v,[a,b,c])=>v+p[a].dot(V().crossVectors(p[b],p[c])),0)<0)faces=faces.map(f=>[f[0],f[2],f[1]]);
 return bindOrientedClosedSkin({p,prev,faces,id:'moving-native-skin',material:PRESETS.cotton,kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{}});
}
const events=[],state={roomRevision:'neutral-room',physicalEpoch:'neutral-epoch',actionId:'actual-neutral-step'};
if(process.env.LOCAL_PHYSICAL_ELAPSED)state.physicalElapsed=Number(process.env.LOCAL_PHYSICAL_ELAPSED);
const driver=new LocalPhysicalDriver(q=>fetch(process.env.LOCAL_PHYSICAL_FIXTURE,{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer '+(process.env.LOCAL_PHYSICAL_AUTH??'neutral-local-fixture')},body:JSON.stringify(q)}).then(r=>r.json()),r=>events.push(r));
const m=sample(),ref=sample(),initial=physicalBytes(m.p.flatMap(p=>p.toArray())),s=body(.5001,.5005);
const opts={dt,passes:6,gravity:0,preferIterations:true,physicalContactEachSweep:true,physicalContact:kinematicSurfaceProjector(s,constraints)};
let callbacks=0;
const localPhysicalCandidate=(...args)=>driver.propose(...args,state);
await assert.rejects(()=>stepClothAsync([m],[],[],[],{...opts,localPhysicalCandidate,validateEndpoint(){callbacks++;throw RangeError('actual renderer endpoint rejected');}}),/actual renderer endpoint rejected/);
assert.equal(callbacks,1);assert.equal(physicalBytes(m.p.flatMap(p=>p.toArray())),initial);
const nativeStart=performance.now();const r=await stepClothAsync([m],[],[],[],{...opts,localPhysicalCandidate,validateEndpoint(report){
 callbacks++;assert.ok(report.checked&&m.contactNodes['moving-native-skin']?.size>0);
}});
const nativeWallMs=performance.now()-nativeStart,cpuStart=performance.now();const reference=stepCloth([ref],[],[],[],{...opts,physicalContact:kinematicSurfaceProjector(body(.5001,.5005),constraints)});
const cpuWallMs=performance.now()-cpuStart;const error=Math.max(...m.p.map((v,i)=>v.distanceTo(ref.p[i])));assert.ok(error<=1e-12);assert.equal(r.substeps,reference.substeps);
const historyError=Math.max(...m.relaxedStrain.map((v,i)=>Math.abs(v-ref.relaxedStrain[i])));
const previousError=Math.max(...m.prev.map((v,i)=>v.distanceTo(ref.prev[i])));assert.ok(historyError<=1e-12&&previousError<=1e-12);
assert.deepEqual(Object.entries(m.contactNodes),Object.entries(ref.contactNodes));assert.ok(Math.abs(m.contactEstimate.forceN-ref.contactEstimate.forceN)<=1e-10);
const audit=auditOutfit([m],[],surfaceTriangles(s)),witness=rows=>({count:rows.filter(x=>x.depth>0).length,maxM:rows.reduce((v,x)=>Math.max(v,x.depth),0)});
const signed=witness(kinematicSurfaceContacts([m],constraints,s,dt,{collectOnly:true}).witnesses),referenceSigned=witness(kinematicSurfaceContacts([ref],constraints,body(.5001,.5005),dt,{collectOnly:true}).witnesses);
const cloth=witness(softContacts([m],constraints,dt,null,{},null,true).witnesses),referenceCloth=witness(softContacts([ref],constraints,dt,null,{},null,true).witnesses);
assert.deepEqual(signed,referenceSigned);assert.deepEqual(cloth,referenceCloth);assert.equal(audit.body+audit.self+audit.between,0);
assert.equal(callbacks,2);assert.ok(events.some(e=>e.mode==='local-device'),JSON.stringify(events));
driver.invalidate();
console.log(JSON.stringify({accepted:1,rejected:1,callbacks,geometryError:error,historyError,previousError,audit,signed,referenceSigned,cloth,referenceCloth,nativeWallMs,cpuWallMs,acceptedSeconds:dt,force:m.contactEstimate.forceN,events}));
