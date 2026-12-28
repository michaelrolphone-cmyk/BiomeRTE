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


// Owner's examination is a transient external load on enrolled tissue sites,
// not a vertex edit or a pose override. Native Mechanics.step still performs
// muscle/fat/dermis coupling, limits, damping and the ordinary surface map.
const tissueClamp=(x,a,b)=>Math.max(a,Math.min(b,x));
export function ownerDermisGrip(sim,refinedFace){
  const enrolled=new Map(sim.list.filter(it=>it.dermal&&it.map?.ix&&it.map?.w).map(it=>[it.o,it]));
  const join=new Map(),site=(i)=>v().fromArray(sim.sites,21*i);
  for(let k=0;k<(sim.dermis?.join?.length||0);k+=2){
    const a=sim.dermis.join[k],b=sim.dermis.join[k+1];
    if(!join.has(a))join.set(a,[]);if(!join.has(b))join.set(b,[]);
    join.get(a).push(b);join.get(b).push(a);
  }
  let held=null,settling=null,lastTime=performance.now(),restFrames=0;
  // The refined private facial mesh is a separate expression renderer, but
  // its authored vertex order shares the original expression surface's
  // outer-tissue map. Do not change either pack or its normal expression,
  // oral-contact, chin and gravity-dependent Dermis31 deformation.
  const original=sim.list.find(it=>it.id==='Surface_Expression|0'&&it.dermal&&it.map?.ix);
  const face=refinedFace&&original&&bindRefinedFace(refinedFace,original,sim);
  if(face)enrolled.set(refinedFace,{o:refinedFace,map:original.map,face:true});
  const dynamic=['u','v','a','shear','svel'];
  let shadow=null,faceRest=0;
  const extension=outerTissueExtension(sim,join,site);
  function startShadow(){
    if(shadow)return;
    shadow=Object.fromEntries(dynamic.map(k=>[k,sim[k].slice()]));
    faceRest=0;
  }

  function binding(id,weight=1){
    const k=id*3,j=id*21,S=sim.sites;
    const normal=v().fromArray(S,j+3).normalize();
    // Native displacement vectors live in the bind frame. Use the same
    // weighted bone transform that the native surface uses, then the
    // actual actor transform, to convert camera-plane drag into that
    // material frame without changing any joint or pose.
    const blended=new T.Matrix3();blended.elements.fill(0);
    for(let l=0;l<4;l++){
      const w=S[j+17+l];if(!w)continue;
      const m=new T.Matrix3().setFromMatrix4(new T.Matrix4().fromArray(sim.skel.boneMatrices,S[j+13+l]*16));
      for(let z=0;z<9;z++)blended.elements[z]+=m.elements[z]*w;
    }
    const toWorld=new T.Matrix3().setFromMatrix4(sim.root.matrixWorld).multiply(blended);
    return {id,index:k+2,weight,baseline:sim.u[k+2],shear:v().fromArray(sim.shear,k),normal,toWorld,
      toBind:toWorld.clone().invert(),target:v(),normalTarget:0};
  }
  function patch(seeds,radius){
    // Material adjacency, including real authored seams, gives a local
    // pressure footprint without coupling close but unrelated surfaces.
    const dist=new Map(),queue=[],done=new Set();
    for(const id of seeds){dist.set(id,0);queue.push([0,id]);}
    while(queue.length){
      queue.sort((a,b)=>b[0]-a[0]);
      const [distance,id]=queue.pop();
      if(done.has(id)||distance>=radius)continue;
      done.add(id);
      const p=site(id),neighbors=join.get(id)?.slice()||[];
      for(let j=id*18;j<id*18+18;j+=3){
        if(sim.links[j+2]>0)neighbors.push(sim.links[j]);
      }
      for(const n of neighbors){
        if(!Number.isInteger(n)||n<0||n>=sim.n||done.has(n)||n===id)continue;
        const dd=distance+p.distanceTo(site(n));
        if(dd<radius&&dd<(dist.get(n)??Infinity)){dist.set(n,dd);queue.push([dd,n]);}
      }
    }
    return [...done].map(id=>{
      const q=dist.get(id)/radius,falloff=(1-q*q)**2;
      return binding(id,falloff);
    });
  }
  const nativeStep=sim.step.bind(sim);
  sim.step=function(h){
    if(shadow){
      // Evolve an unloaded comparison through exactly the same native
      // muscle/fat/dermis integrator and current anatomical drive. The
      // difference isolates only owner's external load, including elastic
      // transfer to adjacent sites, without double-counting expressions,
      // inertial motion, gravity or overwriting the native face rig.
      const live=Object.fromEntries(dynamic.map(k=>[k,sim[k]]));
      try{for(const k of dynamic)sim[k]=shadow[k];nativeStep(h);}
      finally{for(const k of dynamic)sim[k]=live[k];}
    }
    if(held){
      for(const a of held.patch){
        // The built-in integrator represents outer tissue displacement in
        // units of 2.4 mm and naturally limits its valid constitutive range.
        // A compliant contact spring adds velocity, never writes position
        // or changes the native rest state or tissue material properties.
        const target=tissueClamp(a.baseline+a.normalTarget*a.weight,-2.64,2.64);
        const velocity=sim.v[a.index];
        sim.v[a.index]+=h*(12*(target-sim.u[a.index])-2.6*velocity)*a.weight;
        // Tangential drag drives the actual native shear oscillator, not
        // an additional rendered translation. Native constitutive limits
        // and damping remain in Mechanics.step.
        for(let d=0;d<3;d++){
          const k=a.id*3+d;
          const target=tissueClamp(a.shear.getComponent(d)+a.target.getComponent(d),-1.27,1.27);
          sim.svel[k]+=h*(18*(target-sim.shear[k])-3.2*sim.svel[k])*a.weight;
        }
      }
    }
    return nativeStep(h);
  };
  const nativeIntegrate=sim.integrate.bind(sim);
  sim.integrate=function(dt,reset){
    nativeIntegrate(dt,reset);
    extension.advance(dt);
    // Add the outer-layer elastic displacement to the native mechanics
    // packet BEFORE Mechanics.deform, native dermis depth, hand contact,
    // fabric collision and tactile measurement. No second cosmetic mesh.
    extension.inject(sim.delta);
  };
  function drop(){
    if(held){settling=held.patch;restFrames=0;extension.release();}
    held=null;
  }
  function input(command,camera,scene){
    if(command.phase==='end'){
      if(held?.id!==command.id)return false;
      drop();return true;
    }
    if(command.phase==='move'){
      if(held?.id!==command.id)return false;
      // Same perspective-correct, fixed-depth drag plane as an ordinary
      // fabric grasp. Both axes follow the pointer; selected mode controls
      // outward traction versus inward pressure, independent of direction.
      const ray=new T.Raycaster();
      ray.setFromCamera({x:command.x,y:command.y},camera);
      const aim=ray.ray.intersectPlane(held.plane,v());if(!aim)return false;
      const shift=aim.sub(held.point);
      const length=shift.length();held.requestMm=length*1000;
      const sign=held.mode==='push'?-1:1,screenDir=length>0?shift.clone().divideScalar(length):v();
      extension.move(shift,held.mode,held.strength,screenDir);
      for(const a of held.patch){
        const d=shift.clone().applyMatrix3(a.toBind).divideScalar(UNIT);
        d.addScaledVector(a.normal,-d.dot(a.normal));
        const wn=a.normal.clone().applyMatrix3(a.toWorld).normalize();
        const tangent=d.clone().applyMatrix3(a.toWorld).normalize();
        // When outward/inward load projects opposite the owner's drag
        // direction, preserve the requested screen direction by reserving
        // the native available shear for that motion. Normal pressure is
        // still present; a front-on drag can use its full native range.
        const opposed=Math.max(0,-sign*wn.dot(screenDir));
        const follow=Math.max(0,tangent.dot(screenDir));
        const shearCapacity=.83*1.27*follow;
        const allowable=opposed>1e-8?Math.min(2.64,.33*shearCapacity/opposed):2.64;
        a.normalTarget=sign*Math.min(allowable,length/(held.scale*UNIT)*.5*held.strength);
        for(let k=0;k<3;k++){
          const t=d.getComponent(k)*a.weight/.83;
          a.target.setComponent(k,t===0?0:tissueClamp(t*held.strength,-2.54,2.54));
        }
      }
      return true;
    }
    if(command.phase!=='start')return false;
    const strength=command.strength??1,mode=command.mode??'pull';
    if(!Number.isFinite(strength)||strength<=0||!['pull','push'].includes(mode))return false;
    drop();
    const meshes=[];
    scene.traverseVisible(o=>{
      const materials=[].concat(o.material||[]);
      if(!o.isMesh||!materials.some(m=>m.visible!==false&&(!m.transparent||m.opacity>.05)))return;
      if(o.isSkinnedMesh){o.boundingSphere=null;o.boundingBox=null;}
      meshes.push(o);
    });
    const ray=new T.Raycaster();
    ray.near=camera.near;ray.far=camera.far;
    ray.setFromCamera({x:command.x,y:command.y},camera);
    const hit=ray.intersectObjects(meshes,false)[0],item=enrolled.get(hit?.object);
    // A covered site and refined surfaces without an enrolled tissue map
    // are never replaced by an inferred pick beneath the visible mesh.
    if(!item||!hit.face)return false;
    const o=item.o,ids=[hit.face.a,hit.face.b,hit.face.c];
    const pts=ids.map(i=>o.localToWorld(o.getVertexPosition(i,v())));
    const bary=new T.Triangle(...pts).getBarycoord(hit.point,v());
    if(!bary)return false;
    const weights=new Map();
    ids.forEach((id,j)=>{
      for(let k=0;k<4;k++){
        const i=4*id+k,slot=item.map.ix[i],a=Math.floor(slot/3);
        if(slot%3!==2||a>=sim.n)continue;
        const w=bary.getComponent(j)*item.map.w[i]/255;
        if(w>0)weights.set(a,(weights.get(a)||0)+w);
      }
    });
    if(!weights.size)return false;
    const maximum=Math.max(...weights.values());
    const seeds=[...weights].filter(([,w])=>w>=maximum*.25).map(([id])=>id);
    const scale=sim.root.getWorldScale(v()).length()/Math.sqrt(3);
    if(!Number.isFinite(scale)||scale<=0)return false;
    const plane=new T.Plane().setFromNormalAndCoplanarPoint(camera.getWorldDirection(v()),hit.point);
    const right=v().setFromMatrixColumn(camera.matrixWorld,0).normalize();
    const up=v().setFromMatrixColumn(camera.matrixWorld,1).normalize();
    const footprint=patch(seeds,.018/(UNIT*scale));
    if(!footprint.length)return false;
    if(item.face)startShadow();
    extension.start(patch(seeds,.054/(UNIT*scale)),footprint,scale);
    const picked=[...weights].map(([id,weight])=>binding(id,weight));
    held={id:command.id,seq:command.seq,normal:0,plane,point:hit.point.clone(),right,up,mode,
      scale,patch:footprint,picked,face:!!item.face,strength,surface:{o,ids,bary:bary.toArray()},requestMm:0};
    settling=null;restFrames=0;
    return true;
  }
  function awake(){return !!(held||settling||shadow||extension.awake());}
  function checkSettling(){
    if(held||!settling)return;
    // Continue normal physical integration after release until the loaded
    // sites' velocities have settled; do not reset their current shape.
    const speed=Math.max(...settling.map(a=>Math.max(Math.abs(sim.v[a.index]),v().fromArray(sim.svel,a.id*3).length())));
    if(speed<.025)restFrames++;else restFrames=0;
    if(restFrames>12)settling=null;
  }
  function frameTime(elapsed,dt,reset){
    const now=performance.now(),wall=(now-lastTime)*.001;lastTime=now;
    if(reset){if(held)drop();shadow=null;faceRest=0;extension.reset();}
    checkSettling();
    if(shadow&&!held?.face){
      let d=0,speed=0;
      for(const id of face.sites){
        const k=id*3+2;
        d=Math.max(d,Math.abs(sim.u[k]-shadow.u[k]));
        speed=Math.max(speed,Math.abs(sim.v[k]-shadow.v[k]));
        for(let j=0;j<3;j++){const r=id*3+j;d=Math.max(d,Math.abs(sim.shear[r]-shadow.shear[r]));speed=Math.max(speed,Math.abs(sim.svel[r]-shadow.svel[r]));}
      }
      if(d<.012&&speed<.018)faceRest++;else faceRest=0;
      if(faceRest>8)shadow=null;
    }
    return !elapsed&&awake()?Math.max(dt,tissueClamp(wall,1/240,1/30)):dt;
  }
  function evidence(){
    if(!held)return null;
    const {picked,scale,id,seq}=held;
    const weight=picked.reduce((sum,a)=>sum+a.weight,0);
    const mm=picked.reduce((sum,a)=>sum+a.weight*(sim.u[a.index]-a.baseline+extension.vector(a.id).dot(a.normal)),0)/weight*UNIT*scale*1000;
    // Also measure the actual selected visible triangle, not merely the
    // requested drag or the proxy tissue force. This exposes the real
    // geometric response the owner can see.
    const {o,ids,bary}=held.surface;
    const actual=v();
    for(let j=0;j<3;j++)actual.addScaledVector(o.localToWorld(o.getVertexPosition(ids[j],v())),bary[j]);
    const visible=actual.sub(held.point);
    return {id,seq,hit:true,dermis:{normalMm:mm,dragXmm:1000*visible.dot(held.right),dragYmm:1000*visible.dot(held.up),
      surfaceMm:1000*visible.length(),requestedMm:held.requestMm,sites:held.patch.length}};
  }
  return {input,awake,frameTime,evidence,
    checkpoint(){
      const surface=held&&{...held.surface,o:[...enrolled.keys()].indexOf(held.surface.o)};
      return {held:held&&{...held,surface},settling,lastTime,restFrames,shadow,faceRest,
        extension:extension.checkpoint(),face:face?.checkpoint()};
    },
    restoreCheckpoint(row,shift){
      ({held,settling,lastTime,restFrames,shadow,faceRest}=row);
      lastTime+=shift*1000;
      if(held){
        held.surface.o=[...enrolled.keys()][held.surface.o];
        if(!held.surface.o)throw RangeError('Tissue contact surface changed');
      }
      extension.restoreCheckpoint(row.extension);face?.restoreCheckpoint(row.face);
    },
    beforeFace(){face?.restore();},
    afterFace(){if(face&&(shadow||extension.affects(face.sites)))face.apply(shadow,extension);},
    get held(){return !!held}};
}

// Native Mechanics has a deliberately small linearized vibration range
// (u ±2.64, shear ±1.27 design units). Larger manual examination loads
// require a continuum outer-shell mode instead of increasing those caps.
// This is a damped, strain-stiffening elastic shell on the actual native
// material graph, supported by the deeper tissue and anchored at its
// undeformed neighboring mesh. It is not a render-position multiplier.
function outerTissueExtension(sim,seams,site){
  const nodes=new Map(),zero=v();
  let contact=false;
  const finiteProduct=(a,b)=>a===0?0:Math.sign(a)*Math.min(Number.MAX_VALUE/1024,Math.abs(a)*b);
  function start(support,footprint,scale){
    const weights=new Map(footprint.map(a=>[a.id,a.weight]));
    for(const n of nodes.values()){n.grip=0;n.goal.set(0,0,0);}
    for(const a of support){
      const k=a.id,q=k*21,neighbors=new Map();
      for(let j=k*18;j<k*18+18;j+=3)if(sim.links[j+2]>0)neighbors.set(sim.links[j],sim.links[j+2]);
      for(const id of seams.get(k)||[])neighbors.set(id,Math.max(neighbors.get(id)||0,1));
      let mean=0,sum=0;
      for(const [id,w] of neighbors)if(id!==k){mean+=site(k).distanceTo(site(id))*w;sum+=w;}
      // Link spacing and measured dermis depth define the local strain
      // scale (not a maximum travel). Larger loading progressively stiffens.
      const depth=sim.dermis.depth[k]/(UNIT*1000);
      // Skin can recruit neighboring tissue into a pinch/fold over
      // the connected contact footprint. Its deformation length is
      // therefore physical contact diameter, not individual fine mesh
      // edge spacing (which erroneously makes fine meshes too stiff).
      const contactDiameter=.036/(UNIT*scale);
      const backing=Math.max(0,Math.min(1,sim.sites[q+7]));
      const strainLength=Math.max(mean/(sum||1)*2,depth,contactDiameter*(1-.35*backing));
      const n=nodes.get(k)||{x:v(),equil:v(),goal:v()};
      Object.assign(n,a,{neighbors:[...neighbors].filter(([id])=>id!==k),grip:weights.get(k)||0,
        support:sim.firmness*(.8+1.4*sim.sites[q+7]),length:Math.max(strainLength,1e-6),
        depth:Math.max(0,depth),scale});
      nodes.set(k,n);
    }
    contact=true;
  }
  function move(shift,mode,strength,screenDir){
    const sign=mode==='push'?-1:1;
    for(const n of nodes.values()){
      if(!n.grip)continue;
      const desired=shift.clone().applyMatrix3(n.toBind).divideScalar(UNIT);
      const rawNormal=desired.dot(n.normal);
      desired.addScaledVector(n.normal,-rawNormal);
      const tangentLength=desired.length();
      const wn=n.normal.clone().applyMatrix3(n.toWorld).normalize();
      const td=desired.clone().applyMatrix3(n.toWorld).normalize();
      const opposed=Math.max(0,-sign*wn.dot(screenDir));
      const follow=Math.max(0,td.dot(screenDir));
      // Don't let the depth force reverse the visible direction of drag.
      // Compression also cannot cross the actual dermal backing surface.
      let normal=shift.length()/(n.scale*UNIT)*.5;
      if(opposed>1e-8)normal=Math.min(normal,.33*tangentLength*follow/opposed);
      for(let k=0;k<3;k++)desired.setComponent(k,finiteProduct(desired.getComponent(k),strength));
      const loadedNormal=finiteProduct(normal,strength);
      if(sign<0)normal=Math.min(loadedNormal,n.depth);else normal=loadedNormal;
      n.goal.copy(desired).addScaledVector(n.normal,sign*normal);
    }
  }
  function release(){contact=false;for(const n of nodes.values()){n.grip=0;n.goal.set(0,0,0);}}
  function reset(){nodes.clear();contact=false;}
  function vector(id){return nodes.get(id)?.x||zero;}
  // Implicit scalar radial constitutive solve: a linear membrane/foundation
  // term plus exponential strain hardening, F = k*d*exp((d/L)^2).
  // Bisection in logarithmic force space stays finite for large strengths.
  function radial(rhs,linear,foundation,length){
    if(!(rhs>0))return 0;
    const hi0=rhs/linear,ratio=rhs/(foundation*length);
    let lo=0,hi=Math.min(hi0,length*Math.sqrt(Math.max(1,Math.log1p(ratio)+1)));
    const logR=Math.log(rhs);
    for(let i=0;i<18;i++){
      const d=(lo+hi)/2,z=(d/length)**2;
      const logF=Math.log(d)+Math.log(foundation)+z+Math.log1p((linear/foundation-1)*Math.exp(-z));
      if(logF>logR)hi=d;else lo=d;
    }
    return (lo+hi)/2;
  }
  function advance(dt){
    if(!nodes.size)return;
    const stiffness=sim.firmness,alpha=1-Math.exp(-Math.max(0,dt)*18/Math.max(.2,sim.damping));
    // Solve current load and neighboring membrane stresses together. Nodes
    // outside the active material graph retain native support; all nodes
    // in the graph relax through the same spring/dashpot after release.
    for(let pass=0;pass<5;pass++)for(const n of nodes.values()){
      const grip=contact?n.grip*24:0,rhs=n.goal.clone().multiplyScalar(grip);
      let linear=n.support+grip;
      for(const [id,w] of n.neighbors){
        const k=stiffness*3*w;linear+=k;
        const neighbor=nodes.get(id);if(neighbor)rhs.addScaledVector(neighbor.equil,k);
      }
      const length=Math.hypot(rhs.x,rhs.y,rhs.z);
      if(length>0){n.equil.copy(rhs).multiplyScalar(radial(length,linear,n.support,n.length)/length);}
      else n.equil.set(0,0,0);
      const normal=n.equil.dot(n.normal);
      if(normal< -n.depth)n.equil.addScaledVector(n.normal,-n.depth-normal);
    }
    let max=0;
    for(const n of nodes.values()){n.x.lerp(n.equil,alpha);max=Math.max(max,n.x.length(),n.equil.length());}
    if(!contact&&max<.003)reset();
  }
  function inject(delta){
    for(const n of nodes.values()){
      const i=n.id*9+6;
      delta[i]+=UNIT*n.x.x;delta[i+1]+=UNIT*n.x.y;delta[i+2]+=UNIT*n.x.z;
    }
  }
  return {start,move,release,reset,vector,advance,inject,awake:()=>nodes.size>0,affects:sites=>[...nodes.keys()].some(id=>sites.has(id)),
    checkpoint:()=>({nodes,contact}),
    restoreCheckpoint(row){
      nodes.clear();contact=row.contact;
      for(const [k,v] of row.nodes)nodes.set(k,v);
    }};
}

// Transfer the continuously integrated native outer-tissue displacement
// into the separately refined face. Only enroll packs which retain the
// originating vertex order, verified against the actual rest surface.
// The face stores native design-space coordinates (one unit = 2.4 mm);
// native mapped displacements are expressed in metres at this scale.
function bindRefinedFace(mesh,original,sim){
  const geo=mesh.geometry,pos=geo.attributes.position,norm=geo.attributes.normal;
  const source=original.source,map=original.map;
  if(!pos||!norm||!source||pos.count*3!==source.length||map.ix.length!==pos.count*4)return null;
  let close=0;const sites=new Set();
  for(let i=0;i<pos.count;i++){
    const d=Math.hypot(pos.getX(i)-source[i*3]/UNIT,pos.getY(i)-source[i*3+1]/UNIT,pos.getZ(i)-source[i*3+2]/UNIT);
    if(d<6.5)close++;
    for(let k=0;k<4;k++){
      const slot=map.ix[4*i+k],id=Math.floor(slot/3);
      if(slot%3!==2||id>=sim.n||sim.skel.bones[sim.sites[id*21+13]]?.name!=='Head')return null;
      if(map.w[4*i+k])sites.add(id);
    }
  }
  if(close/pos.count<.9||!sites.size)return null;
  const base=pos.array.slice(),baseNormals=norm.array.slice(),ix=map.ix,w=map.w;
  let active=false;
  function restore(){
    if(!active)return;
    pos.array.set(base);norm.array.set(baseNormals);
    pos.needsUpdate=norm.needsUpdate=true;geo.boundingBox=geo.boundingSphere=null;active=false;
  }
  function apply(unloaded,extension){
    base.set(pos.array);baseNormals.set(norm.array);
    const a=pos.array,m=map.amp/255,S=sim.sites;
    for(let i=0;i<pos.count;i++){
      let x=0,y=0,z=0;
      for(let j=0;j<4;j++){
        const k=4*i+j,id=Math.floor(ix[k]/3),q=id*21;
        const d=unloaded?(sim.u[id*3+2]-unloaded.u[id*3+2])*m*w[k]:0,a=id*3,h=.83*m*w[k];
        const e=extension.vector(id),w0=m*w[k];
        x+=S[q+3]*d+(unloaded?h*(sim.shear[a]-unloaded.shear[a]):0)+w0*e.x;
        y+=S[q+4]*d+(unloaded?h*(sim.shear[a+1]-unloaded.shear[a+1]):0)+w0*e.y;
        z+=S[q+5]*d+(unloaded?h*(sim.shear[a+2]-unloaded.shear[a+2]):0)+w0*e.z;
      }
      a[3*i]+=x;a[3*i+1]+=y;a[3*i+2]+=z;
    }
    pos.needsUpdate=true;geo.computeVertexNormals();geo.boundingBox=geo.boundingSphere=null;active=true;
  }
  return {restore,apply,sites,
    checkpoint:()=>active?{base,baseNormals}:null,
    restoreCheckpoint(row){
      active=!!row;
      if(row){base.set(row.base);baseNormals.set(row.baseNormals);}
    }};
}

// A view-only curve on real lit skin. This uniform is zero for every
// normal/capture render; no geometry, texture, light or persistent material
// parameter is modified and the original skin shader still supplies the
// actual normal, cast shadows, material and illumination.
export function dermisInspection(model,list){
  // Owner selected body-only inspection: head and face retain their
  // authored shading. Exclude any shared facial material as well.
  const materials=new Set(),excluded=new Set();
  for(const item of list){
    if(!item.dermal||!item.map?.ix)continue;
    const target=/^Surface_(Head|Expression)\|/.test(item.id)?excluded:materials;
    for(const m of [].concat(item.o.material||[]))target.add(m);
  }
  model.traverse(o=>{
    if(o.isMesh&&o.material?.name==='Silk face.png')excluded.add(o.material);
  });
  for(const m of excluded)materials.delete(m);
  const slots=[];
  for(const mat of materials){
    if(!mat?.isMeshStandardMaterial&&!mat?.isMeshPhysicalMaterial&&!mat?.isMeshPhongMaterial)continue;
    const slot={value:0},prior=mat.onBeforeCompile,key=mat.customProgramCacheKey?.();
    mat.onBeforeCompile=function(shader,renderer){
      prior?.call(this,shader,renderer);
      // Three and existing native extensions expose outgoingLight prior to
      // color management. Contrast follows actual lit geometry, also when
      // shadows move. Avoid changing shared scene lights or other surfaces.
      shader.uniforms.roomDermisContrast=slot;
      shader.fragmentShader='uniform float roomDermisContrast;\n'+shader.fragmentShader;
      if(shader.fragmentShader.includes('#include <opaque_fragment>')){
        shader.fragmentShader=shader.fragmentShader.replace('#include <opaque_fragment>',`
          if(roomDermisContrast>0.5){
            float skinL=max(0.001,dot(outgoingLight,vec3(.2126,.7152,.0722)));
            float skinContrast=clamp(pow(skinL/.22,.85),.12,2.0);
            outgoingLight*=skinContrast;
          }
          #include <opaque_fragment>
        `);
      }
    };
    // Use the prior key independently of this wrapper's source.
    mat.customProgramCacheKey=()=>String(key??'')+'|room-dermis-inspection-v1';
    mat.needsUpdate=true;slots.push(slot);
  }
  return (enabled,paint)=>{
    if(!enabled)return paint();
    const before=slots.map(s=>s.value);
    try{for(const slot of slots)slot.value=1;return paint();}
    finally{slots.forEach((slot,i)=>slot.value=before[i]);}
  };
}
