import {test} from 'node:test';
import assert from 'node:assert/strict';
import {roomReduction,roomTextileResolution,roomTextileSteps} from '../web/room_textile_lod.js';
import {requestFullResolution} from '../web/physical_lod.js';
import {sceneSolver} from '../web/textile_view.js';
import {roomAttention} from '../web/physical_attention.js';
import {Workshop} from '../web/textile_shop.js';
import {constraints,stepCloth,binding} from '../web/textile_physics.js';
import {panel,pack,unpack,mass,V} from '../web/textile_mesh.js';
import {H,Sheet,saveDynamics,vectors,quant,capsule} from '../web/room_fabric.js';
import {PRESETS} from '../web/textile_presets.js';
import {runPhysicalAsync} from '../web/textile_async.js';

const make=(id='cloth-1')=>panel({id,width:.36,length:.36,pitch:.02,center:[0,1,0],material:PRESETS.cotton});
const adaptive={policy:{mode:'adaptive',spacingM:.06}};
const solve=sceneSolver({physicalAttention:adaptive});

test('sampling is in metres and protects only the actual working patch',()=>{
 const m=make(),coarse=roomReduction(m,[],[],adaptive);
 assert(coarse?.trial.faces.length<m.faces.length);
 assert.equal(roomReduction(m,[],[],{policy:{spacingM:.03}}),undefined);
 const i=[...coarse.residual.keys()].find(i=>Math.abs(m.p[i].x)+Math.abs(m.p[i].z)<.05);
 assert(Number.isInteger(i));
 const point=m.p[i].clone(),uv=m.uv[i];
 for(const kind of ['hand','touch','intent','construction']){
   const near=roomReduction(m,[],[],{...adaptive,points:[{kind,p:point.toArray()}]});
   assert(near.sites.includes(i));assert(near.trial.faces.length>coarse.trial.faces.length);
   assert(near.trial.faces.length<m.faces.length);
 }
 const pin=roomReduction(m,[{id:m.id,uv}],[],adaptive);
 assert(pin.sites.includes(i));
 const high=point.clone().add(V(0,.2,0)),low=point.clone().sub(V(0,.2,0));
 assert(roomReduction(m,[],[capsule('finger',low,low,.004,high,high)],adaptive).sites.includes(i));
 m.contactNodes={floor:new Set([i])};
 assert(roomReduction(m,[],[],adaptive).sites.includes(i));
 m.contactNodes={};m.p[i].y+=.01;
 assert(roomReduction(m,[],[],adaptive).sites.includes(i));
});

test('a true interval advances once across refinement, preserving classical momentum, history and topology',()=>{
 const m=make(),faces=m.faces,uv=m.uv,initialMass=mass(m);
 constraints(m);
 for(const p of m.prev)p.x-=.12*H;
 for(const t of constraints(m).tris)t.q[0]=.0003;
 m.relaxedStrain.forEach((_,j)=>{if(j%3===0)m.relaxedStrain[j]=.0003;});
 const r=solve([m],[],[],[],{});
 assert(r.checked);assert.equal(r.rejected,undefined);
 const reading=roomTextileResolution(m);
 assert(reading.faces<reading.sourceFaces);
 assert(reading.impulseErrorNs<1e-12);
 assert.equal(m.faces,faces);assert.equal(m.uv,uv);assert.equal(mass(m),initialMass);
 assert(m.p.every(p=>p.y<1&&p.y>.99));
 assert(m.relaxedStrain[0]!==.0003&&m.relaxedStrain.length===m.faces.length*3);
 assert.deepEqual(constraints(m).tris.flatMap(t=>t.q),m.relaxedStrain);
 assert.equal(new Set(m.p.map(p=>p.y.toFixed(10))).size,1);
 const release=requestFullResolution(m),control=unpack(structuredClone(pack(m)));
 solve([m],[],[],[],{});stepCloth([control],[],[],[]);
 assert.equal(roomTextileResolution(m).faces,faces.length);
 assert.deepEqual(m.p,control.p);assert.deepEqual(m.prev,control.prev);assert.deepEqual(m.relaxedStrain,control.relaxedStrain);
 release();assert(roomReduction(m,[],[],adaptive));
});

test('off-grid quilt support survives reduction and exact checkpoint recovery',()=>{
 const q=new Sheet(),uv=[.49,.43],point=q.at(uv);
 assert(q.grab(uv,point));q.prepare([],point);
 const h=q.handles[0],fine=binding([q.mesh],h),policy={mode:'adaptive',spacingM:.25};
 const coarse=roomReduction(q.mesh,[h],[],{policy});
 assert(coarse);assert.equal(h.binding.f.length,4);
 const remapped={...h,binding:{...h.binding,f:h.binding.f.map(i=>coarse.index[i])}};
 assert.deepEqual(binding([coarse.trial],remapped).p,fine.p);
 const r=q.step([],point,sceneSolver({physicalAttention:{policy}}));
 assert(r.checked);assert(roomTextileResolution(q.mesh).faces<q.faces.length);
 assert(Number.isFinite(q.handles[0].forceEstimateN));
 const receipt=saveDynamics(q.mesh);
 const recovered=new Sheet(vectors(quant(q.p)),vectors(quant(q.prev)),q.material,null,receipt);
 assert.deepEqual(saveDynamics(recovered.mesh),receipt);
 assert.deepEqual(recovered.at(uv),q.at(uv));
});

test('cut lips and stitches remain distinct while distant material can stay coarse',()=>{
 const a=make(),b=make('cloth-2');
 for(const row of [b.p,b.prev])for(const p of row)p.y+=.003;
 const shop=new Workshop({pieces:[pack(a),pack(b)],serial:3,seq:0,tools:[],holds:{},events:[],seams:[]});
 const point=V(0,1,0);
 assert(shop.stitch({id:'needle-3',thread:2},point));
 const seam=shop.seams[0],before=shop.point(seam.a),kg=shop.meshes.reduce((s,m)=>s+mass(m),0);
 assert(shop.slice(V(-.22,1,.086),V(.04,1,.086),.007));
 assert.equal(shop.seams.length,1);assert(shop.point(seam.a).distanceTo(before)<1e-12);
 const blade={id:'scissors-1',kind:'scissors',p:[-.06,1,.086],yaw:0,press:.8};
 const hints=roomAttention({physicalLOD:adaptive.policy},{},{...shop,tools:[blade]});
 for(const m of shop.meshes){
   const p=roomReduction(m,[seam.a,seam.b],[],hints);
   assert(p?.trial.faces.length<m.faces.length);
   const duplicate=m.uv.map((u,i)=>m.uv.some((v,j)=>j!==i&&u[0]===v[0]&&u[1]===v[1])?i:null).filter(i=>i!==null);
   assert(duplicate.length);assert(duplicate.every(i=>p.sites.includes(i)));
 }
 assert(Math.abs(kg-shop.meshes.reduce((s,m)=>s+mass(m),0))<1e-12);
});

test('failed trial, full retry and asynchronous cancellation cannot publish a partial owner update',async()=>{
 const m=make(),before=copyState(m);let attempts=0;
 function copyState(m){constraints(m);return JSON.stringify([m.p,m.prev,m.relaxedStrain,m.contacts]);}
 const localPhysicalCandidate=async rows=>{
   if(!attempts++){
     assert(rows[0].faces.length<m.faces.length);
     assert.equal(copyState(m),before);
     throw Object.assign(new RangeError('Physical rejection'),{detail:{ids:[m.id]}});
   }
   assert.equal(rows[0],m);throw new DOMException('superseded','AbortError');
 };
 await assert.rejects(runPhysicalAsync(roomTextileSteps([m],[],[],[],{localPhysicalCandidate},adaptive)),{name:'AbortError'});
 assert.equal(attempts,2);assert.equal(copyState(m),before);
 assert.equal(roomTextileResolution(m),undefined);
});
