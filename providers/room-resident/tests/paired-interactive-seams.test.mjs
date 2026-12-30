import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {PRESETS} from '../web/textile_presets.js';
import {assemblePattern} from '../web/sewn-pattern.js';
import {reduceDraft,denseBinding,checkpointAdaptive,restoreAdaptive} from '../web/adaptive_garment.js';
import {checkpointMesh} from '../web/host_checkpoint.js';
const panel=(id,offset)=>{const n=10,p=[],uv=[],faces=[];for(let y=0;y<=n;y++)for(let x=0;x<=n;x++){p.push([offset+x*.01,y*.01,0]);uv.push([x*.01,y*.01]);}for(let y=0;y<n;y++)for(let x=0;x<n;x++){const a=y*(n+1)+x,b=a+1,c=a+n+1,d=c+1;faces.push([a,b,d],[a,d,c]);}return {id,p,uv,faces,material:'cotton'};};
test('paired straight material seams condense only in physical interactive representation and retain every authored dense weld',()=>{
 const draft={panels:[panel('a',0),panel('b',.1)],seams:[{name:'joined',a:['a',Array.from({length:11},(_,i)=>10+11*i)],b:['b',Array.from({length:11},(_,i)=>11*i)]}]};
 const material=PRESETS.cotton,areas=new Map([['a',.01],['b',.01]]),resolution={interactive:true,areas,spacingM:.06};
 const old=reduceDraft(draft,material,1,new Map(),{areas,spacingM:.06});
 const reduced=reduceDraft(draft,material,1,new Map([['a',new Set([65])]]),resolution);
 const lengths=reduced.draft.seams[0];assert.ok(lengths.a[1].length<11);assert.equal(lengths.a[1].length,lengths.b[1].length);
 const mesh=assemblePattern(reduced.draft,'garment',material),binding=denseBinding(draft,reduced,mesh,material);
 assert.equal(binding.dense.faces.length,400);assert.ok(mesh.faces.length<old.draft.panels.reduce((n,p)=>n+p.faces.length,0));assert.ok(binding.evidence.maxInitialDisplacementM<1e-12);
 // Active seam address and its paired side both survive, even after independent chart contraction.
 const a=reduced.charts.get('a').coarse,b=reduced.charts.get('b').coarse;
 assert.ok(a.sites.includes(65));assert.ok(b.sites.includes(55));
 for(let i=0;i<mesh.p.length;i++){mesh.p[i].z=.002*Math.sin(i);mesh.prev[i].z=mesh.p[i].z-.0001;}
 assert.equal(binding.update(false).sharedJoinErrorM,0);
 // Durable rebind derives the same paired subset from the exact retained charts.
 const row=checkpointAdaptive({m:mesh,dense:binding.dense,draft,binding,extra:new Map()},checkpointMesh);
 const restored={draft,dense:assemblePattern(draft,'garment',material)};restoreAdaptive(restored,row,()=>{},()=>{});
 assert.equal(restored.m.faces.length,mesh.faces.length);
 for(let i=0;i<mesh.p.length;i++){restored.m.p[i].copy(mesh.p[i]);restored.m.prev[i].copy(mesh.prev[i]);}
 restored.binding.update(false);
 assert.deepEqual(restored.binding.dense.p,binding.dense.p);assert.deepEqual(restored.binding.dense.prev,binding.dense.prev);
});

import {bindSewnChart} from '../web/wardrobe_textiles.js';
test('uncovered authored material addresses are identified together, never extrapolated',()=>{
 const uv=[[0,0],[1,0],[0,1],[1,1],[.9,.9]],reference=uv.map(([x,y])=>new Vector3(x,y,0));
 const panel={pattern:{uv,faces:[[0,1,2],[1,3,4],[2,4,3]]},used:new Set([0,1,2,3,4])};
 const coarse={uv:uv.slice(0,3),sites:[0,1,2],faces:[[0,1,2]]};
 assert.throws(()=>bindSewnChart(panel,reference,coarse),e=>e instanceof RangeError&&e.materialAddresses.length===2&&e.materialAddresses.includes(3)&&e.materialAddresses.includes(4));
});
