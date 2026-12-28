// Read one validated durable wardrobe payload on stdin. Inspect the actual
// accepted charts without advancing their clock, fitting, or logging geometry.
import {readFileSync} from 'node:fs';
import {PRESETS} from '../web/textile_presets.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {decodePhysicalValue,installCheckpointMesh} from '../web/host_checkpoint.js';
import {localResolution} from '../web/adaptive_garment.js';
import {constraints} from '../web/textile_physics.js';
const {pattern}=decodePhysicalValue(JSON.parse(readFileSync(0,'utf8')));
const spacings=process.argv.slice(2).map(Number);
if(pattern?.format!=='wardrobe-physical/1'||!spacings.length||spacings.some(s=>!(s>0&&isFinite(s))))
  throw Error('A verified garment boundary and positive spacings are required');
for(const e of pattern.entries){
  const state=e.adaptive?.fine?.mesh??e.physical;
  const dense=assemblePattern(e.draft,state.topology.id,PRESETS[e.material]);
  installCheckpointMesh(dense,state);
  const sites=new Set(Object.values(dense.contactNodes??{}).flatMap(s=>[...s]));
  for(const spacingM of spacings){
    const a={dense,m:dense,draft:e.draft,extra:new Map(),inv:constraints(dense).inv};
    const report={adaptive:[]},start=performance.now();
    const reduced=localResolution(a,{}, {mode:'adaptive',spacingM},sites,report);
    const ms=performance.now()-start;
    console.log(JSON.stringify({kind:'accepted-support-only',slot:e.slot,spacingM,ms,reduced,
      denseFaces:dense.faces.length,denseNodes:dense.p.length,protected:a.lod.required.size,
      faces:a.m.faces.length,retainedContacts:sites.size,positionErrorM:a.positionError,
      previousErrorM:a.historyError,momentum:a.momentum,error:report.adaptive.at(-1)?.error}));
  }
}
