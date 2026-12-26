// Passive tactile evidence from the native contact15 hand-pad spheres and
// current *deformed* body triangles. No pose/action-name assertions and no
// force, pain or friction is inferred from a geometric overlap.
import * as T from 'three';
const UNIT=.0024;
const v=()=>new T.Vector3();
const INF=Infinity;
const visible=o=>{
 for(let p=o;p;p=p.parent)if(!p.visible)return false;
 const m=Array.isArray(o.material)?o.material:[o.material];
 return o.isMesh&&o.geometry?.attributes?.position&&m.some(x=>x&&x.visible!==false&&(!x.transparent||x.opacity>0));
};
const flatten=(a,b)=>[Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.min(a[2],b[2]),Math.max(a[3],b[3]),Math.max(a[4],b[4]),Math.max(a[5],b[5])];
const empty=()=>[INF,INF,INF,-INF,-INF,-INF];
function include(bounds,xyz,i){
 const x=xyz[i],y=xyz[i+1],z=xyz[i+2];
 if(!Number.isFinite(x+y+z))return;
 bounds[0]=Math.min(bounds[0],x);bounds[1]=Math.min(bounds[1],y);bounds[2]=Math.min(bounds[2],z);
 bounds[3]=Math.max(bounds[3],x);bounds[4]=Math.max(bounds[4],y);bounds[5]=Math.max(bounds[5],z);
}
const outside=(bounds,p)=>{
 const x=Math.max(bounds[0]-p.x,0,p.x-bounds[3]),y=Math.max(bounds[1]-p.y,0,p.y-bounds[4]),z=Math.max(bounds[2]-p.z,0,p.z-bounds[5]);
 return x*x+y*y+z*z;
};
const topology=new WeakMap();
function structure(o){
 const geometry=o.geometry;
 const pos=geometry.attributes.position,idx=geometry.index,count=(idx?.count??pos.count)/3|0;
 let saved=topology.get(o);
 if(saved&&saved.geometry===geometry&&saved.idx===idx&&saved.count===count&&saved.n===pos.count)return saved;
 const vertex=idx?i=>idx.getX(i):i=>i;
 const indices=Uint32Array.from({length:count*3},(_,i)=>vertex(i)*3);
 // Authored triangles are contiguous per surface patch. Partition by
 // topology order, then refit every node from current world vertices:
 // a flexed arm or wrinkled garment can never use a stale bind-pose box.
 function make(a,b){
   if(b-a<=32)return {a,b,bounds:empty()};
   const m=(a+b)>>1;return {left:make(a,m),right:make(m,b),bounds:empty()};
 }
 saved={geometry,idx,count,n:pos.count,indices,tree:make(0,count),xyz:new Float64Array(pos.count*3)};
 topology.set(o,saved);return saved;
}
function refit(node,indices,xyz){
 if(node.left){refit(node.left,indices,xyz);refit(node.right,indices,xyz);node.bounds=flatten(node.left.bounds,node.right.bounds);}
 else {
   const b=empty();for(let i=node.a*3;i<node.b*3;i++)include(b,xyz,indices[i]);node.bounds=b;
 }
}
const matrix=new T.Matrix4(),temp=v();
function vertices(o,entry,solverToWorld,buf){
 const a=o.geometry.attributes.position,world=o.matrixWorld,free=entry?.freeWorld;
 // Cloth and hair are deformed in solver units, with skinning disabled on
 // their drawn mesh. Use the actual solved buffer (not rest attributes or
 // a second application of the old skeleton).
 if(free&&free.length===a.count*3&&!o.isSkinnedMesh){
   for(let i=0;i<a.count;i++)temp.fromArray(free,i*3).applyMatrix4(solverToWorld).toArray(buf,i*3);
 }else{
   // The native rig can disable isSkinnedMesh on the same object prototype.
   // Three's CPU getVertexPosition dispatches by class, unlike WebGL's
   // isSkinnedMesh flag, so call the base Mesh method for a non-skinned draw.
   const get=o.isSkinnedMesh?o.getVertexPosition:T.Mesh.prototype.getVertexPosition;
   for(let i=0;i<a.count;i++){get.call(o,i,temp).applyMatrix4(world).toArray(buf,i*3);}
 }
}
function labelFor(entry,geometry,triangle){
 let n=geometry.userData?.sourceTriangles?.[triangle]??triangle;
 for(const [name,count] of entry?.labels??[]){if(n<count)return name;n-=count;}
 return geometry.name||entry?.o?.name||null;
}
function classify(entry,o){
 return entry?.cloth?'clothing':/^Hair/i.test(entry?.k??o.name)?'hair':
    /^(Surface|Arms|Foundation|Skin|Covered)/.test(entry?.k??o.userData?.system??o.name)?'body':'body-surface';
}
function collect(sim,solverToWorld){
 const surfaces=[],entries=new Map((sim.list??[]).map(item=>[item.o,item]));
 // Meshes supplied by the enrolled model outside its original part list
 // (including its actual refined face) are included if currently visible.
 const meshes=new Set(entries.keys());sim.root?.traverseVisible(o=>{if(o.isMesh)meshes.add(o)});
 const seen=new Set();
 for(const o of meshes){
   if(!visible(o)||seen.has(o))continue;seen.add(o);
   const entry=entries.get(o),g=o.geometry,solver=structure(o);
   if(!solver.count||g.drawRange.count===0)continue;
   const xyz=solver.xyz;
   vertices(o,entry,solverToWorld,xyz);
   // Own cached refit per actual mesh instance, including shared geometry.
   refit(solver.tree,solver.indices,xyz);
   const from=Math.max(0,Math.ceil(g.drawRange.start/3)),to=Math.min(solver.count,Math.floor((g.drawRange.start+g.drawRange.count)/3));
   surfaces.push({...solver,o,entry,id:entry?.id||(o.name||o.uuid),kind:classify(entry,o),from,to});
 }
 return surfaces;
}
const a=v(),b=v(),c=v(),closest=v(),tri=new T.Triangle(),normal=v();
function nearest(surfaces,p,side,probe){
 let best=INF,hit=null;
 const handLabel=new RegExp('^(?:Palm|Finger[0-9]+|Thumb)\\.'+side+'$');
 const ownHand=s=>s.entry?.labels?.length&&s.entry.labels.every(x=>handLabel.test(x[0]));
 const connectedArm=s=>s==='Arm.'+side;
 function visit(s,node){
   if(outside(node.bounds,p)>=best)return;
   if(node.left){
     const l=outside(node.left.bounds,p),r=outside(node.right.bounds,p);
     if(l<=r){visit(s,node.left);visit(s,node.right)}else{visit(s,node.right);visit(s,node.left)}
     return;
   }
   for(let i=Math.max(node.a,s.from);i<Math.min(node.b,s.to);i++){
     if(Array.isArray(s.o.material)){
       const group=s.o.geometry.groups.find(g=>i*3>=g.start&&i*3+2<g.start+g.count);
       if(!group||!s.o.material[group.materialIndex]?.visible)continue;
     }
     const off=i*3;a.fromArray(s.xyz,s.indices[off]);b.fromArray(s.xyz,s.indices[off+1]);c.fromArray(s.xyz,s.indices[off+2]);
     if(!(tri.set(a,b,c).getArea()>0))continue;
     tri.closestPointToPoint(p,closest);const ds=p.distanceToSquared(closest);
     if(!Number.isFinite(ds)||ds>=best)continue;
     const label=labelFor(s.entry,s.o.geometry,i);
     // A sensor is inside its own hand; that continuous skin is not an
     // external tactile receiver. Keep the adjacent arm measurable and
     // explicitly identify that anatomical relationship as ambiguous.
     if(handLabel.test(label||''))continue;
     best=ds;tri.getNormal(normal);
     hit={surface:s.id,mesh:s.o.name||s.o.uuid,part:s.entry?.k??s.o.userData?.system??null,
       label,kind:s.kind,triangle:i,point:closest.toArray(),normal:normal.toArray(),adjacentAnatomy:connectedArm(label)};
   }
 }
 const candidates=surfaces.filter(s=>!ownHand(s)&&!String(s.o.name||s.id).includes('Surface_Hand'+side)).sort((a,b)=>outside(a.tree.bounds,p)-outside(b.tree.bounds,p));
 for(const s of candidates)visit(s,s.tree);
 return hit?{...hit,centerDistanceM:Math.sqrt(best),clearanceM:Math.sqrt(best)-probe.radius}:null;
}
function probeList(sim,modelParent,side){
 const hand=sim.contact15?.hands?.[side],out=[];
 if(!hand?.probes)return out;
 const scale=modelParent.getWorldScale(v());
 // Native pad spheres use solver units; the normal actor transform is a
 // uniform scale. In case someone uses a non-uniform actor, expose the full
 // radii range as uncertainty rather than claiming an exact sphere contact.
 const scales=[Math.abs(scale.x),Math.abs(scale.y),Math.abs(scale.z)],low=Math.min(...scales),high=Math.max(...scales);
 for(const [i,p] of hand.probes.entries()){
   if(!p.p?.isVector3||!Number.isFinite(p.r)||p.r<=0||!Number.isFinite(p.p.lengthSq()))continue;
   const center=modelParent.localToWorld(p.p.clone().multiplyScalar(UNIT));
   out.push({index:i,region:p.name??'probe'+i,tip:!!p.tip,center,radius:p.r*UNIT*(low+high)/2,
       radiusRange:[p.r*UNIT*low,p.r*UNIT*high]});
 }
 return out;
}
function frameFor(joints,surface){
 // A geometric receiver-facing reference is useful for a touch on a front
 // or rear patch. It does not infer anatomical labels when the source has
 // none: the reported mesh, triangle, XYZ and normal stay authoritative.
 const chest=joints?.Chest;
 if(!chest?.worldToLocal)return null;
 const p=chest.worldToLocal(v().fromArray(surface.point));
 return p.toArray();
}
export function measureTactile(sim,joints=sim?.joints,modelParent=sim?.root?.parent){
 if(!sim?.root||!modelParent||!sim.contact15)return {status:'unavailable',reason:'no enrolled solved contact probes'};
 modelParent.updateWorldMatrix(true,true);
 const probes={L:probeList(sim,modelParent,'L'),R:probeList(sim,modelParent,'R')};
 if(!probes.L.length&&!probes.R.length)return {status:'unavailable',reason:'no measured hand probes'};
 matrix.copy(modelParent.matrixWorld).multiply(new T.Matrix4().makeScale(UNIT,UNIT,UNIT));
 const surfaces=collect(sim,matrix),hands={},contacts=[];
 if(!surfaces.length)return {status:'unavailable',reason:'no visible deformed receiver geometry'};
 for(const side of ['L','R']){
   const regions={},all=[];
   for(const p of probes[side]){
     const hit=nearest(surfaces,p.center,side,p);if(!hit)continue;
     const clear=hit.clearanceM;
     const normalSideM=p.center.clone().sub(v().fromArray(hit.point)).dot(v().fromArray(hit.normal));
     const result={...hit,normalSideM,probe:p.index,receiverRelativeToChest:frameFor(joints,hit),tip:p.tip,probeCenter:p.center.toArray(),radiusM:p.radius,
       clearanceRangeM:[hit.centerDistanceM-p.radiusRange[1],hit.centerDistanceM-p.radiusRange[0]],
       status:hit.centerDistanceM<=p.radiusRange[0]?'proxy-overlap':hit.centerDistanceM>p.radiusRange[1]?'clear':'uncertain-overlap'};
     const region=regions[p.region]??={probeCount:0,overlapCount:0,closest:null,tip:null};
     region.probeCount++;
     if(result.status!=='clear')region.overlapCount++;
     if(!region.closest||clear<region.closest.clearanceM)region.closest=result;
     if(p.tip&&(!region.tip||clear<region.tip.clearanceM))region.tip=result;
     all.push({region:p.region,...result});
   }
   const name=side==='L'?'left':'right',measured=all.length;
   all.sort((a,b)=>a.clearanceM-b.clearanceM);
   const overlaps=all.filter(v=>v.status!=='clear');
   hands[name]={status:measured?'measured':'unavailable',probeCount:probes[side].length,measured,regions,closest:all[0]??null,overlapCount:overlaps.length,probes:all};
   contacts.push(...overlaps.map(v=>({hand:name,...v})));
 }
 return {status:'measured',method:'native contact15 spheres against deformed visible triangles',unit:'metres',
   limitations:['proxy geometry, not force or pressure','own continuous hand skin excluded','nearest visible mesh; covered-skin and connected-arm contacts may be ambiguous','triangle-normal sidedness is measured, not a closed-volume inside/outside test'],
   surfaces:surfaces.length,hands,contacts,force:null};
}
