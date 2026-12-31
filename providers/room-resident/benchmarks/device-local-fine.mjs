// Same actual dense constitutive history reference as device-fine.mjs.
// The numerical host carries the genuine compact accepted endpoints,
// while this independent original CPU replay verifies the fine result.
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {reduceDraft,denseBinding,installConstitutiveHistory} from '../web/adaptive_garment.js';
import {constraints,stepCloth,acceptedMaterialSubsteps} from '../web/textile_physics.js';
import {softContacts} from '../web/textile_contact.js';
import {localPhysicalAsset,localPhysicalInput,physicalBytes} from '../web/textile_local_trial.js';
const dt=1/240;
function panel(id,offset){
 const n=8,p=[],uv=[],faces=[];
 for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){p.push([offset+x*.01,.5+y*.01,0]);uv.push([x*.01,y*.01]);}
 for(let y=0;y<n;y++)for(let x=0;x<n;x++){const a=y*(n+1)+x,b=a+1,c=a+n+1,d=c+1;faces.push([a,b,d],[a,d,c]);}
 return {id,p,uv,faces,material:'cotton'};
}
export function fineFixture(){
const draft={panels:[panel('a',0),panel('b',.08)],seams:[{name:'seam',a:['a',Array.from({length:9},(_,i)=>8+9*i)],b:['b',Array.from({length:9},(_,i)=>9*i)]}]};
const r=reduceDraft(draft,PRESETS.cotton,.5),m=assemblePattern(r.draft,'sample',PRESETS.cotton),binding=denseBinding(draft,r,m,PRESETS.cotton);
const dense=assemblePattern(draft,m.id,PRESETS.cotton);constraints(dense);
const initial=dense.relaxedStrain.map((_,i)=>.0001*Math.sin(i));installConstitutiveHistory(dense,initial);
m.stepSeconds=dt;m.refinement=2;m.refinementPhase=1;
softContacts([m],constraints,dt,null,{},null,true);
const opts={dt,gravity:0,captureMaterialSubsteps:new Set([m.id]),deviceFineHistory:new Map([[m.id,binding.deviceHistoryDescriptor(dense)]]),compactDeviceFineHistory:true};
const asset=localPhysicalAsset([m],m.links,opts),input=localPhysicalInput([m],[],[],opts,'body-1'),p0=physicalBytes(m.p.flatMap(v=>v.toArray()));
const reference=stepCloth([m],[],m.links,[],{...opts,compactDeviceFineHistory:false});
const rows=reference[acceptedMaterialSubsteps];assert.ok(rows.length>=4);
const fine=binding.advanceHistory(dense,rows.map(r=>({seconds:r.seconds,p:r.rows[0].p})));
assert.deepEqual(dense.relaxedStrain,initial);
return {asset,input,initial:p0,reference:{p:physicalBytes(m.p.flatMap(x=>x.toArray())),report:reference,fine:physicalBytes(fine),fineInitial:physicalBytes(initial)}};
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href)console.log(JSON.stringify(fineFixture()));
