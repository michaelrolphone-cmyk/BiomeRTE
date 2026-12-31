// Actual local IPC numerical session, using the original moving skin
// projector and explicit caller accept/reject. Neutral physical assets only.
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
import {Vector3} from 'three';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth} from '../web/textile_physics.js';
import {kinematicSurfaceProjector,bindOrientedClosedSkin} from '../web/textile_kinematic_surface.js';
import {localPhysicalAsset,localPhysicalInput,physicalBytes} from '../web/textile_local_trial.js';
const V=(...v)=>new Vector3(...v),dt=1/240;
function sample(){
 const n=4,p=[],uv=[],faces=[];
 for(let j=0;j<=n;j++)for(let i=0;i<=n;i++){p.push([(i-2)*.015,.5,(j-2)*.015]);uv.push([i*.015,j*.015]);if(i&&j){const k=j*(n+1)+i;faces.push([k-n-2,k-1,k],[k-n-2,k,k-n-1]);}}
 const m=assemblePattern({panels:[{id:'cloth',p,uv,faces,material:'cotton'}],seams:[]},'worn',PRESETS.cotton);m.stepSeconds=dt;m.refinement=2;m.refinementPhase=1;return m;
}
function body(y,oldY,signed){
 const p=[V(0,y,0),V(-.003,y+.008,.003),V(.003,y+.008,.003),V(0,y+.008,-.004)],prev=p.map(v=>v.clone().add(V(0,oldY-y,0)));
 let faces=[[0,1,2],[0,2,3],[0,3,1],[1,3,2]];
 if(faces.reduce((v,[a,b,c])=>v+p[a].dot(V().crossVectors(p[b],p[c])),0)<0)faces=faces.map(f=>[f[0],f[2],f[1]]);
 const m={p,prev,faces,id:'moving-native-skin',material:PRESETS.cotton,kinematicSurface:true,fixedSweptGeometry:true,sweepRevision:{}};
 return signed?bindOrientedClosedSkin(m):m;
}
export function callbackFixture(signed=false){
const m=sample(),surface=body(.5001,.5005,signed),opts={dt,passes:6,gravity:0,preferIterations:true,physicalContactEachSweep:true,physicalContact:kinematicSurfaceProjector(surface,constraints)};
const asset=localPhysicalAsset([m],[],opts),input=localPhysicalInput([m],[],[],opts,'body-1'),initial=physicalBytes(m.p.flatMap(x=>x.toArray()));
const reference=stepCloth([m],[],[],[],opts);assert.ok(reference.checked&&m.contactNodes['moving-native-skin']?.size>0);
return {asset,input,initial,reference:{p:physicalBytes(m.p.flatMap(x=>x.toArray())),report:reference,contactNodes:m.contactNodes['moving-native-skin'].size,contacts:Object.keys(m.contacts),forceN:m.contactEstimate.forceN,workJ:reference.workBoundJ},signed};
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href)console.log(JSON.stringify(callbackFixture(process.argv.includes('--signed'))));
