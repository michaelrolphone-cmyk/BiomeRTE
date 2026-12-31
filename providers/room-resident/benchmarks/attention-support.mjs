// Read one validated durable wardrobe payload on stdin. Inspect the actual
// accepted charts without advancing their clock, fitting, or logging geometry.
import {readFileSync} from 'node:fs';
import {PRESETS} from '../web/textile_presets.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {decodePhysicalValue,installCheckpointMesh} from '../web/host_checkpoint.js';
import {localResolution} from '../web/adaptive_garment.js';
import {protectedNodes,expandPatch} from '../web/physical_lod.js';
import {constraints} from '../web/textile_physics.js';
const {pattern}=decodePhysicalValue(JSON.parse(readFileSync(0,'utf8')));
const repeats=Number(process.env.ROOM_SUPPORT_REPEATS??0);
if(!Number.isSafeInteger(repeats)||repeats<0)throw RangeError('Invalid support repetition count');
const spacings=process.argv.slice(2).map(Number);
if(pattern?.format!=='wardrobe-physical/1'||!spacings.length||spacings.some(s=>!(s>0&&isFinite(s))))
  throw Error('A verified garment boundary and positive spacings are required');
for(const e of pattern.entries){
  const state=e.adaptive?.fine?.mesh??e.physical;
  const dense=assemblePattern(e.draft,state.topology.id,PRESETS[e.material]);
  installCheckpointMesh(dense,state);
  const sites=new Set(Object.values(dense.contactNodes??{}).flatMap(s=>[...s]));
  const protection={};
  for(const spacingM of spacings){
    const a={dense,m:dense,draft:e.draft,extra:new Map(),inv:constraints(dense).inv};
    const report={adaptive:[]},start=performance.now();
    const reduced=localResolution(a,{}, {mode:'adaptive',spacingM},sites,report);
    const ms=performance.now()-start;
    if(!protection.sites){
      const required=protectedNodes(dense,{},expandPatch(dense,sites),protection);
      const seams=new Set(dense.joins.flatMap(s=>s.marks.flat()));
      protection.seams={total:seams.size,additional:[...seams].filter(i=>!required.has(i)).length};
      protection.contactsByOwner=Object.fromEntries(Object.entries(dense.contactNodes??{}).map(([id,s])=>[id,s.size]));
    }
    // A stationary support recheck measures only the cost of resolution
    // selection. It cannot count as an accepted interval or a new touch.
    const reuse=[];
    if(reduced){
      for(const i of sites)if(!a.binding.retained.has(i))throw Error('Missing contact address');
      for(let i=0;i<repeats;i++){
        const prior=a.binding,check={adaptive:[]},t=performance.now();
        const ok=localResolution(a,{}, {mode:'adaptive',spacingM},sites,check);
        reuse.push({ms:performance.now()-t,reused:ok&&a.binding===prior&&check.adaptive.length===0});
        if(!ok||a.binding!==prior)break;
      }
    }
    console.log(JSON.stringify({kind:'accepted-support-only',slot:e.slot,spacingM,ms,reduced,reuse,
      denseFaces:dense.faces.length,denseNodes:dense.p.length,protected:a.lod.required.size,
      faces:a.m.faces.length,retainedContacts:sites.size,protection,velocityAdded:a.lod.required.size-protection.required,
      positionErrorM:a.positionError,
      previousErrorM:a.historyError,momentum:a.momentum,error:report.adaptive.at(-1)?.error}));
  }
}
