// The contact and release sequence from device-skin, measured here with
// strict local work and crossing checks. An invalid frame stops the run.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {auditOutfit} from '../web/outfit-audit.js';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth,setVariationalDevice} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {kinematicSurfaceProjector,bindOrientedClosedSkin} from '../web/textile_kinematic_surface.js';
import {shellEnergy} from '../web/textile_shell.js';
import {variationalDevice} from '../textile_gpu.mjs';
const dt=1/240,V=(...v)=>new Vector3(...v);
function sample(){
 const n=4,p=[],uv=[],faces=[];
 for(let j=0;j<=n;j++)for(let i=0;i<=n;i++){
   p.push([(i-2)*.015,.5,(j-2)*.015]);uv.push([i*.015,j*.015]);
   if(i&&j){const k=j*(n+1)+i;faces.push([k-n-2,k-1,k],[k-n-2,k,k-n-1]);}
 }
 const m=assemblePattern({panels:[{id:'cloth',p,uv,faces,material:'cotton'}],seams:[]},'worn',PRESETS.cotton);m.stepSeconds=dt;
 softContacts([m],constraints,dt,null,{},null,true);return m;
}
// A tetrahedral skin patch with consistently outward closed orientation,
// moving across the physical contact margin. Its tiny tip can hit a
// cloth-face interior without any cloth vertex touching the body.
function body(y,oldY,signed){
 const p=[V(.004,y,-.004),V(.001,y+.008,-.001),V(.007,y+.008,-.001),V(.004,y+.008,-.008)];
 const prev=p.map(v=>v.clone().add(V(0,oldY-y,0)));
 let faces=[[0,1,2],[0,2,3],[0,3,1],[1,3,2]];
 if(faces.reduce((v,[a,b,c])=>v+p[a].dot(V().crossVectors(p[b],p[c])),0)<0)faces=faces.map(f=>[f[0],f[2],f[1]]);
 const m={p,prev,faces,id:'moving-native-skin',material:PRESETS.cotton,kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{}};
 return signed?bindOrientedClosedSkin(m):m;
}
function physicalState(m){
 const {membraneJ,bendingJ,kineticJ}=shellEnergy(constraints(m),m.stepSeconds);
 const energyJ=membraneJ+bendingJ+kineticJ; // zero gravity
 const nodes=[...(m.contactNodes?.['moving-native-skin']??[])];
 const forceN=m.contactEstimate?.forceN??0;
 const hash=createHash('sha256');
 for(const a of [m.p,m.prev])hash.update(new Float64Array(a.flatMap(v=>v.toArray())));
 hash.update(new Float64Array([...m.relaxedStrain,m.stepSeconds,forceN,...nodes]));
 return {digest:hash.digest('hex'),nodes,forceN,energyJ,membraneJ,bendingJ,kineticJ};
}
const backend=await variationalDevice();
assert.ok(backend);setVariationalDevice(backend);
const sequences=[];
for(const signed of [false,true])for(const every of [false,true]){
 const m=sample(),frames=[];
 // A revised chart schedules self checks every pass. The original
 // chart checks the middle and last passes and can reuse only proven inert self checks.
 if(every)m.revision=1;
 for(const [y,oldY] of [[.5001,.5005],[.50015,.5001],[.5007,.50015]]){
   const skin=body(y,oldY,signed),before=physicalState(m),stats={...backend.stats};
   const triangles=skin.faces.map(f=>f.map(i=>skin.p[i].toArray()));
   const rejected=new Error('Unqualified physical interval');
   let verdict,state,raw,accepted=false;
   const begin=performance.now();
   try{
     stepCloth([m],[],m.links,[],{dt,passes:6,gravity:0,preferIterations:true,
       physicalContact:kinematicSurfaceProjector(skin,constraints),physicalContactEachSweep:true,
       validateEndpoint(result){
         verdict=result;
         const {body,self,between}=auditOutfit([m],m.links,triangles);
         raw=body+self+between;state=physicalState(m);
         if(!result.checked||result.unresolvedJ>0||raw)throw rejected;
       }});
     accepted=true;
   }catch(error){
     if(error!==rejected)throw error;
   }
   const elapsedMs=performance.now()-begin;
   if(!accepted)assert.deepEqual(physicalState(m),before);
   const delta=k=>(backend.stats[k]??0)-(stats[k]??0);
   assert.ok(verdict.nativeOuter&&delta('nativeOuterProposals')===1);
   assert.equal(delta('faults')+delta('fallbacks'),0);
   const netJ=state.energyJ-before.energyJ-verdict.workBoundJ;
   const host=process.env.TEXTILE_NATIVE_HOST_PROFILE==='1'?backend.profile()?.nativeHost:undefined;
   frames.push({accepted,elapsedMs,host,netJ,raw,state,unresolvedJ:verdict.unresolvedJ,substeps:verdict.substeps,
                workBoundJ:verdict.workBoundJ,sweeps:delta('nativeOuterSweeps'),trials:delta('attempts')});
   if(!accepted)break;
 }
 sequences.push({signed,every,frames});
}
setVariationalDevice(null);
console.log(JSON.stringify({dt,sequences}));
