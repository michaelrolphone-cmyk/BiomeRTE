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
const outside=(box,p)=>{
 const x=Math.max(box[0]-p.x,0,p.x-box[3]),y=Math.max(box[1]-p.y,0,p.y-box[4]),z=Math.max(box[2]-p.z,0,p.z-box[5]);
 return x*x+y*y+z*z;
};
const matrix=new T.Matrix4(),units=new T.Matrix4().makeScale(UNIT,UNIT,UNIT);
const topology=new WeakMap(),palettes=new WeakMap();
const empty=()=>[INF,INF,INF,-INF,-INF,-INF];
function bounds(b,x,y,z,X,Y,Z){
 b[0]=x;b[1]=y;b[2]=z;b[3]=X;b[4]=Y;b[5]=Z;
}
function expand(b,x,y,z){
 if(x<b[0])b[0]=x;if(x>b[3])b[3]=x;
 if(y<b[1])b[1]=y;if(y>b[4])b[4]=y;
 if(z<b[2])b[2]=z;if(z>b[5])b[5]=z;
}
// An affine transform has its extrema at the corners of the input box.
// Keep the arithmetic order of Vector3.applyMatrix4, including translations.
function transformBox(b,m){
 const e=m.elements;
 if(e[3]!==0||e[7]!==0||e[11]!==0||e[15]!==1)return false;
 const [x,y,z,X,Y,Z]=b;
 for(let i=0;i<3;i++){
   const a=e[i],c=e[i+4],d=e[i+8],t=e[i+12];
   b[i]=a*(a<0?X:x)+c*(c<0?Y:y)+d*(d<0?Z:z)+t;
   b[i+3]=a*(a<0?x:X)+c*(c<0?y:Y)+d*(d<0?z:Z)+t;
   if(!Number.isFinite(b[i]+b[i+3]))return false;
 }
 return true;
}

function surface(o){
 let s=topology.get(o);
 if(!s){
   s={o,broad:empty(),ready:false};
   topology.set(o,s);
 }
 return s;
}
// Cache only storage and partition shape. The same index attribute can be
// rewritten in place when a garment exposes a different set of triangles.
function partition(a,b){
 const node={a,b,bounds:empty()};
 if(b-a>32){
   const m=(a+b)>>1;
   node.left=partition(a,m);node.right=partition(m,b);
 }
 return node;
}
function refit(node,idx,xyz){
 const box=node.bounds;
 if(node.left){
   refit(node.left,idx,xyz);refit(node.right,idx,xyz);
   const l=node.left.bounds,r=node.right.bounds;
   for(let i=0;i<3;i++){box[i]=Math.min(l[i],r[i]);box[i+3]=Math.max(l[i+3],r[i+3]);}
 }else{
   bounds(box,INF,INF,INF,-INF,-INF,-INF);
   for(let i=node.a*3,end=node.b*3;i<end;i++){
     const j=(idx?idx[i]:i)*3,x=xyz[j],y=xyz[j+1],z=xyz[j+2];
     if(Number.isFinite(x+y+z))expand(box,x,y,z);
   }
 }
}
const temp=v(),base=v(),offset=v(),delta=v();
// Three's applyBoneTransform multiplies the bone by its inverse for each
// nonzero weight of each vertex. Factor that invariant out of the loop,
// retaining Float64 arithmetic and the order of all four contributions.
function paletteFor(o,seen){
 if(!o.isSkinnedMesh||o.getVertexPosition!==T.SkinnedMesh.prototype.getVertexPosition||
    o.applyBoneTransform!==T.SkinnedMesh.prototype.applyBoneTransform)return null;
 const {skinIndex,skinWeight}=o.geometry.attributes,skel=o.skeleton;
 if(!skel||!packed(skinIndex,4)||!packed(skinWeight,4))return null;
 let palette=palettes.get(skel);
 if(!palette)palettes.set(skel,palette=[]);
 if(!seen.has(skel)){
   for(let i=0;i<skel.bones.length;i++){
     if(skel.bones[i]) (palette[i]??=new T.Matrix4()).multiplyMatrices(skel.bones[i].matrixWorld,skel.boneInverses[i]);
     else palette[i]=null;
   }
   seen.add(skel);
 }
 return palette;
}
function packed(a,size){
 return a?.itemSize===size&&!a.normalized&&!a.isInterleavedBufferAttribute&&!a.isFloat16BufferAttribute&&a.array;
}
// This is a fresh bound on the currently solved buffer, never a rest-pose
// sphere. Include even unused vertices here. Extra candidates are safe.
function directBounds(box,src,world){
 let x=INF,y=INF,z=INF,X=-INF,Y=-INF,Z=-INF;
 for(let i=0;i<src.length;i+=3){
   const a=src[i],b=src[i+1],c=src[i+2];
   if(a<x)x=a;if(a>X)X=a;if(b<y)y=b;if(b>Y)Y=b;if(c<z)z=c;if(c>Z)Z=c;
 }
 bounds(box,x,y,z,X,Y,Z);
 return transformBox(box,world);
}
// The pose changes much more often than skin weights or source geometry.
// Check values, not only attribute.version: the solver writes buffers in place.
function sameValues(a,b){
 if(!b||a.length!==b.length)return false;
 for(let i=0,n=a.length;i<n;i++)if(a[i]!==b[i])return false;
 return true;
}
function snapshot(a,b){
 if(!b||a.constructor!==b.constructor||a.length!==b.length)return a.slice();
 b.set(a);return b;
}
function bindBounds(s,index,weight){
 const {src,palette}=s;
 if(s.boundValid&&sameValues(src,s.positions)&&sameValues(index,s.joints)&&sameValues(weight,s.weights))return true;
 s.boundValid=false;
 const boxes=s.boxes??=[],used=s.used??=[];
 for(const i of used)bounds(boxes[i],INF,INF,INF,-INF,-INF,-INF);
 used.length=0;
 let lo=INF,hi=0;
 for(let i=0,j=0;i<src.length;i+=3,j+=4){
   let sum=0;
   for(let k=j;k<j+4;k++){
     const w=weight[k];if(w===0)continue;
     if(!(w>0))return false;
     const bone=index[k];
     if(!palette[bone])return false;
     let b=boxes[bone];
     if(!b)boxes[bone]=b=empty();
     if(b[0]===INF)used.push(bone);
     expand(b,src[i],src[i+1],src[i+2]);
     sum+=w;
   }
   if(sum<lo)lo=sum;if(sum>hi)hi=sum;
 }
 if(!used.length)return false;
 s.lo=lo;s.hi=hi;
 s.positions=snapshot(src,s.positions);
 s.joints=snapshot(index,s.joints);
 s.weights=snapshot(weight,s.weights);
 s.boundValid=true;
 return true;
}
// For nonnegative skin weights a posed vertex lies within the union's
// enclosing box, scaled by its actual weight sum. Allow unnormalised sums,
// and fall back to a full search for unsupported geometry or transforms.
function skinBounds(s,g){
 if(!bindBounds(s,g.attributes.skinIndex.array,g.attributes.skinWeight.array))return false;
 const {lo,hi,palette,o,broad}=s,b=empty();
 bounds(broad,INF,INF,INF,-INF,-INF,-INF);
 for(const bone of s.used){
   const local=s.boxes[bone];
   for(let i=0;i<6;i++)b[i]=local[i];
   if(!palette[bone]||!transformBox(b,o.bindMatrix)||!transformBox(b,palette[bone]))return false;
   expand(broad,b[0],b[1],b[2]);expand(broad,b[3],b[4],b[5]);
 }
 for(let i=0;i<3;i++){
   const l=broad[i],h=broad[i+3];
   // Outward rounding for up to four multiplies and additions.
   const pad=32*Number.EPSILON*Math.max(1,Math.abs(l),Math.abs(h))*Math.max(hi,1);
   broad[i]=l*(l<0?hi:lo)-pad;broad[i+3]=h*(h>0?hi:lo)+pad;
 }
 return transformBox(broad,o.bindMatrixInverse)&&transformBox(broad,o.matrixWorld);
}
function prepare(s){
 const {o,entry,broad}=s,g=o.geometry,pos=g.attributes.position;
 const free=entry?.freeWorld;
 const solved=free&&free.length===pos.count*3&&!o.isSkinnedMesh;
 s.world=solved?matrix:o.matrixWorld;
 s.src=solved?free:packed(pos,3);
 s.morph=[];
 if(!solved&&g.morphAttributes.position&&o.morphTargetInfluences){
   g.morphAttributes.position.forEach((attr,i)=>{
     const w=o.morphTargetInfluences[i];
     if(w!==0)s.morph.push([attr,w]);
   });
 }
 let bounded=false;
 if(s.src&&!s.morph.length){
   if(!o.isSkinnedMesh)bounded=directBounds(broad,s.src,s.world);
   else if(s.palette)bounded=skinBounds(s,g);
 }
 if(!bounded)bounds(broad,-INF,-INF,-INF,INF,INF,INF);
 s.ready=false;
}
// Three.js applies skinning by class, even for a solved cloth surface
// whose isSkinnedMesh has been disabled. Read the solved buffer directly
// or apply just the currently active morph targets to the source mesh.
function localPosition(s,i,target){
 const g=s.o.geometry;
 if(s.src)target.fromArray(s.src,3*i);else target.fromBufferAttribute(g.attributes.position,i);
 if(s.morph.length){
   delta.set(0,0,0);
   for(let k=0;k<s.morph.length;k++){
     offset.fromBufferAttribute(s.morph[k][0],i);
     if(!g.morphTargetsRelative)offset.sub(target);
     delta.addScaledVector(offset,s.morph[k][1]);
   }
   target.add(delta);
 }
 return target;
}
function vertices(s){
 const {o,world,xyz,palette}=s,attr=o.geometry.attributes,n=attr.position.count;
 if(!palette){
   if(s.src&&!o.isSkinnedMesh&&!s.morph.length){
     for(let i=0;i<xyz.length;i+=3)temp.fromArray(s.src,i).applyMatrix4(world).toArray(xyz,i);
     return;
   }
   for(let i=0;i<n;i++){
     if(o.isSkinnedMesh)o.getVertexPosition(i,temp);
     else localPosition(s,i,temp);
     temp.applyMatrix4(world).toArray(xyz,i*3);
   }
   return;
 }
 const weights=attr.skinWeight.array,indices=attr.skinIndex.array,raw=!s.morph.length&&s.src;
 for(let i=0;i<n;i++){
   if(raw)base.fromArray(raw,i*3);
   else localPosition(s,i,base);
   base.applyMatrix4(o.bindMatrix);
   let x=0,y=0,z=0;
   for(let k=i*4,end=k+4;k<end;k++){
     const w=weights[k];
     if(w!==0){
       offset.copy(base).applyMatrix4(palette[indices[k]]);
       x+=offset.x*w;y+=offset.y*w;z+=offset.z*w;
     }
   }
   temp.set(x,y,z).applyMatrix4(o.bindMatrixInverse).applyMatrix4(world).toArray(xyz,i*3);
 }
}
// Refit only on first demand in this measurement. Both hands and every
// pad then read the same posed coordinates, without a second skinning pass.
function refine(s){
 if(s.ready)return;
 const g=s.o.geometry,n=g.attributes.position.count*3,idx=g.index;
 if(!s.xyz||s.xyz.length!==n)s.xyz=new Float64Array(n);
 if(!s.tree||s.tree.b!==s.count)s.tree=partition(0,s.count);
 s.idx=idx?packed(idx,1):null;
 if(idx&&!s.idx){
   if(s.scratch?.length!==idx.count)s.scratch=new Uint32Array(idx.count);
   s.idx=s.scratch;
   for(let i=0;i<idx.count;i++)s.idx[i]=idx.getX(i);
 }
 vertices(s);
 refit(s.tree,s.idx,s.xyz);
 s.ready=true;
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
function collect(sim,external){
 const surfaces=[],entries=new Map((sim.list??[]).map(item=>[item.o,item]));
 // Meshes supplied by the enrolled model outside its original part list
 // (including its actual refined face) are included if currently visible.
 const meshes=new Set(entries.keys());sim.root?.traverseVisible(o=>{if(o.isMesh)meshes.add(o)});
 external?.traverseVisible(o=>{if(o.isMesh)meshes.add(o)});
 const seen=new Set();
 for(const o of meshes){
   if(!visible(o))continue;
   const g=o.geometry,count=Math.floor((g.index?.count??g.attributes.position.count)/3);
   if(!count||g.drawRange.count===0)continue;
   const entry=entries.get(o),s=surface(o);
   s.entry=entry;s.count=count;s.id=o.userData?.textileId||entry?.id||o.name||o.uuid;
   s.kind=o.userData?.textileId?'textile':o.userData?.workshop?o.userData.system:classify(entry,o);
   s.from=Math.max(0,Math.ceil(g.drawRange.start/3));
   s.to=Math.min(count,Math.floor((g.drawRange.start+g.drawRange.count)/3));
   s.palette=paletteFor(o,seen);
   prepare(s);
   s.rank=surfaces.length;
   surfaces.push(s);
 }
 return surfaces;
}
const a=v(),b=v(),c=v(),closest=v(),tri=new T.Triangle(),normal=v();
function nearest(surfaces,p,side,probe){
 let best=INF,hit=null,winner=null,preferTie=false;
 const handLabel=new RegExp('^(?:Palm|Finger[0-9]+|Thumb)\\.'+side+'$');
 const ownHand=s=>s.entry?.labels?.length&&s.entry.labels.every(x=>handLabel.test(x[0]));
 const connectedArm=s=>s==='Arm.'+side;
 function visit(s,node){
   const distance=outside(node.bounds,p);
   if(distance>best||(distance===best&&!preferTie))return;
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
     const off=i*3,idx=s.idx;
     a.fromArray(s.xyz,3*(idx?idx[off]:off));
     b.fromArray(s.xyz,3*(idx?idx[off+1]:off+1));
     c.fromArray(s.xyz,3*(idx?idx[off+2]:off+2));
     if(!(tri.set(a,b,c).getArea()>0))continue;
     tri.closestPointToPoint(p,closest);const ds=p.distanceToSquared(closest);
     if(!Number.isFinite(ds)||ds>best||(ds===best&&!preferTie))continue;
     const label=labelFor(s.entry,s.o.geometry,i);
     // A sensor is inside its own hand; that continuous skin is not an
     // external tactile receiver. Keep the adjacent arm measurable and
     // explicitly identify that anatomical relationship as ambiguous.
     if(handLabel.test(label||''))continue;
     best=ds;winner=s;preferTie=false;tri.getNormal(normal);
     hit={surface:s.id,mesh:s.o.name||s.o.uuid,part:s.entry?.k??s.o.userData?.system??null,
       label,kind:s.kind,triangle:i,point:closest.toArray(),normal:normal.toArray(),adjacentAnatomy:connectedArm(label)};
   }
 }
 const candidates=[];
 for(const s of surfaces){
   if(ownHand(s)||String(s.o.name||s.id).includes('Surface_Hand'+side))continue;
   s.lower=outside(s.broad,p);candidates.push(s);
 }
 candidates.sort((a,b)=>a.lower-b.lower);
 for(const s of candidates){
   if(s.lower>best)break;
   refine(s);
   // Preserve the former exact-box traversal order for equidistant seams.
   if(winner){
     const prev=outside(winner.tree.bounds,p),next=outside(s.tree.bounds,p);
     preferTie=next<prev||(next===prev&&s.rank<winner.rank);
   }
   visit(s,s.tree);
 }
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
export function measureTactile(sim,joints=sim?.joints,modelParent=sim?.root?.parent,external){
 if(!sim?.root||!modelParent||!sim.contact15)return {status:'unavailable',reason:'no enrolled solved contact probes'};
 modelParent.updateWorldMatrix(true,true);
 const probes={L:probeList(sim,modelParent,'L'),R:probeList(sim,modelParent,'R')};
 if(!probes.L.length&&!probes.R.length)return {status:'unavailable',reason:'no measured hand probes'};
 matrix.copy(modelParent.matrixWorld).multiply(units);
 const surfaces=collect(sim,external),hands={},contacts=[];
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
