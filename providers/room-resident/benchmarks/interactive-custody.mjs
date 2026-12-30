import fs from 'node:fs';
import {gzipSync} from 'node:zlib';
import {performance} from 'node:perf_hooks';
import assert from 'node:assert/strict';
import {decodePhysicalValue,encodePhysicalValue,interactivePatternAnchor,mergeInteractivePattern,installCheckpointMesh} from '../web/host_checkpoint.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {PRESETS} from '../web/textile_presets.js';
import {restoreAdaptive,updateAcceptedDense} from '../web/adaptive_garment.js';
const t=performance.now(),raw=fs.readFileSync(process.argv[2]),original=decodePhysicalValue(JSON.parse(raw)),full=original.pattern;
assert.equal(full.report.quality,'interactive-position');
const anchor=interactivePatternAnchor(full);
const index=new Map(Array.from(full.addresses,(k,i)=>[k,i]));
const priorAddresses=Uint32Array.from(full.prior.keys());
const shared=full.prior.size===index.size&&[...full.prior].every(([k,v])=>{
 const q=full.positions[index.get(k)];return q&&Object.is(v.x,q.x)&&Object.is(v.y,q.y)&&Object.is(v.z,q.z);
});
const patch={format:'wardrobe-interactive-pattern/1',signature:full.signature,version:full.version,report:full.report,positions:full.positions,previous:full.previous,...(shared?{priorAddresses}:{prior:full.prior}),
 entries:full.entries.map(e=>({physical:e.physical,links:e.links,adaptive:{lod:e.adaptive.lod,extra:e.adaptive.extra,contactActive:e.adaptive.contactActive,refineRoom:e.adaptive.refineRoom},world:e.world}))};
const aStart=performance.now(),anchorBlob=JSON.stringify(encodePhysicalValue(anchor)),az=gzipSync(anchorBlob,{level:1}),anchorMs=performance.now()-aStart;
const pStart=performance.now(),patchBlob=JSON.stringify(encodePhysicalValue({...original,pattern:patch})),pz=gzipSync(patchBlob,{level:1}),patchMs=performance.now()-pStart;
const restored=mergeInteractivePattern(decodePhysicalValue(JSON.parse(anchorBlob)),decodePhysicalValue(JSON.parse(patchBlob)).pattern);
assert.deepEqual([...restored.prior.keys()],[...full.prior.keys()]);
for(const [k,v] of restored.prior)assert.deepEqual(v.toArray(),full.prior.get(k).toArray());
const results=[];
function copyLinks(links,saved){
 assert.equal(links.length,saved.length);for(const [i,link] of links.entries())for(const k of ['forceEstimateN','slipM','strain']){
 if(saved[i][k]===undefined)delete link[k];else link[k]=saved[i][k];}
}
for(const [i,e] of restored.entries.entries()){
 const dense=assemblePattern(e.draft,e.physical.topology.id,PRESETS[e.material]);
 dense.fitAxes=e.adaptive.fine.mesh.values.fitAxes;dense.anchored=false;
 const a={dense,draft:e.draft};
 restoreAdaptive(a,e.adaptive,installCheckpointMesh,copyLinks);copyLinks(a.m.links,e.links);installCheckpointMesh(a.m,e.physical);updateAcceptedDense(a);
 let max=0,prev=0;
 for(let k=0;k<a.dense.p.length;k++){
  max=Math.max(max,a.dense.p[k].distanceTo(full.entries[i].adaptive.fine.mesh.values.p[k]));
  prev=Math.max(prev,a.dense.prev[k].distanceTo(full.entries[i].adaptive.fine.mesh.values.prev[k]));
 }
 assert.equal(max,0);assert.equal(prev,0);
 for(let j=0;j<a.m.p.length;j++){
  assert.deepEqual(a.m.p[j].toArray(),full.entries[i].physical.values.p[j].toArray());
  assert.deepEqual(a.m.prev[j].toArray(),full.entries[i].physical.values.prev[j].toArray());
 }
 results.push({coarse:a.m.p.length,dense:a.dense.p.length,max,prev});
}
console.log(JSON.stringify({actual:true,shared,originalRaw:raw.length,anchorRaw:anchorBlob.length,anchorPacked:az.length,patchRaw:patchBlob.length,patchPacked:pz.length,anchorMs,patchMs,elapsedMs:performance.now()-t,results}));
