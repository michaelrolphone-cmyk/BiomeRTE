import {contactOrderIdentity,exportContactOrder,importContactOrder,kinematicTriangleQuery} from './textile_contact.js';
import {edgesOf} from './textile_mesh.js';

/* Exact swept garment-near skin neighborhoods for interactive fitted cloth.
 * Authoritative dense skin and authored material remain intact. Immutable
 * skin patches retain original triangles; only actual swept neighborhoods
 * enter the contact/audit path. Full-fidelity and active manipulation still
 * use the existing full body solver.
 */
const plans=new WeakMap();
const bounds=()=>[Infinity,Infinity,Infinity,-Infinity,-Infinity,-Infinity];
function include(b,p){
 b[0]=Math.min(b[0],p.x);b[1]=Math.min(b[1],p.y);b[2]=Math.min(b[2],p.z);
 b[3]=Math.max(b[3],p.x);b[4]=Math.max(b[4],p.y);b[5]=Math.max(b[5],p.z);
}
function overlap(a,b){return a[0]<=b[3]&&a[1]<=b[4]&&a[2]<=b[5]&&a[3]>=b[0]&&a[4]>=b[1]&&a[5]>=b[2];}
function createPlan(skin,spacing){
 const cells=new Map();
 for(const [i,f] of skin.faces.entries()){
  const a=skin.prev[f[0]],b=skin.prev[f[1]],c=skin.prev[f[2]];
  const key=[Math.floor((a.x+b.x+c.x)/(3*spacing)),Math.floor((a.y+b.y+c.y)/(3*spacing)),Math.floor((a.z+b.z+c.z)/(3*spacing))].join(':');
  let row=cells.get(key);
  if(!row){row={id:cells.size,faces:[],vertices:new Set(),bounds:bounds()};cells.set(key,row);}
  row.faces.push(i);for(const j of f)row.vertices.add(j);
 }
 const groups=[...cells.values()];
 for(const row of groups)row.vertices=Uint32Array.from(row.vertices);
 return {skin,spacing,groups,revision:null,local:null,selected:null,orderIdentity:null,fullOrder:null};
}
function updateBounds(plan,skin){
 if(plan.skin===skin&&plan.revision!==null&&plan.revision===skin.sweepRevision)return;
 for(const row of plan.groups){
  const b=row.bounds;b[0]=b[1]=b[2]=Infinity;b[3]=b[4]=b[5]=-Infinity;
  for(const i of row.vertices){include(b,skin.p[i]);include(b,skin.prev[i]);}
 }
 plan.skin=skin;plan.revision=skin.sweepRevision??null;
}
function materialBounds(mesh,skin){
 const b=bounds();
 for(let i=0;i<mesh.p.length;i++){include(b,mesh.p[i]);include(b,mesh.prev[i]);}
 // Vertex/face collision broad phase uses half the material thickness.
 // Include both material supports plus the existing contact epsilon.
 const margin=(mesh.material.thickness+skin.material.thickness)/2+1e-8;
 for(let j=0;j<3;j++){b[j]-=margin;b[j+3]+=margin;}
 return b;
}
function ensureFullOrder(plan,skin){
 let identity=contactOrderIdentity(skin);
 if(!identity){kinematicTriangleQuery(skin);identity=contactOrderIdentity(skin);}
 if(!identity)return false;
 if(plan.orderIdentity!==identity){
  plan.fullOrder=exportContactOrder(skin);plan.orderIdentity=identity;plan.local=null;plan.selected=null;
 }
 return !!plan.fullOrder;
}
function installLocalOrder(plan,skin,local,ids){
 if(!ids.length)return;
 const full=plan.fullOrder,triMap=new Int32Array(skin.faces.length).fill(-1);
 for(const [j,i] of ids.entries())triMap[i]=j;
 const triangles=full.triangles.filter(i=>triMap[i]>=0).map(i=>triMap[i]);
 const localEdges=Array.from(edgesOf(local.faces).values(),({a,b})=>[a,b]),edgeMap=new Map(),n=skin.p.length;
 const key=(a,b)=>Math.min(a,b)*n+Math.max(a,b);
 for(const [j,[a,b]] of localEdges.entries())edgeMap.set(key(local.originalVertices[a],local.originalVertices[b]),j);
 const edges=[];
 for(const i of full.edges){const [a,b]=full.topology.edges[i],j=edgeMap.get(key(a,b));if(j!==undefined)edges.push(j);}
 if(triangles.length!==local.faces.length||edges.length!==localEdges.length)throw RangeError('Focused contact order lost actual feature');
 importContactOrder(local,{inv:local.zeroInv??=local.p.map(()=>0)},{version:1,triangles,edges,topology:{faces:local.faces,edges:localEdges}});
}
function localGeometry(plan,skin,selected){
 const ids=selected.flatMap(row=>row.faces).sort((a,b)=>a-b),map=new Map(),indices=[],faces=[];
 const vertex=i=>{
  if(!map.has(i)){map.set(i,indices.length);indices.push(i);}
  return map.get(i);
 };
 for(const i of ids)faces.push(skin.faces[i].map(vertex));
 const local={id:skin.id,material:skin.material,kinematicSurface:true,fixedSweptGeometry:true,
  faces,p:indices.map(i=>skin.p[i]),prev:indices.map(i=>skin.prev[i]),sweepRevision:skin.sweepRevision,
  originalFaces:ids,originalVertices:indices};
 installLocalOrder(plan,skin,local,ids);plan.selected=new Set(selected.map(g=>g.id));plan.local=local;return local;
}
export function focusedSkin(skin,meshes,spacing){
 if(!(spacing>0&&Number.isFinite(spacing))||!skin.faces.length||!meshes.length)return skin;
 if(!Number.isFinite(skin.material?.thickness)||meshes.some(m=>!Number.isFinite(m.material?.thickness)||m.p.length!==m.prev.length))return skin;
 let plan=plans.get(skin.faces);
 if(!plan||plan.spacing!==spacing){plan=createPlan(skin,spacing);plans.set(skin.faces,plan);}
 if(!ensureFullOrder(plan,skin))return skin;
 updateBounds(plan,skin);
 const near=meshes.map(m=>materialBounds(m,skin));
 const selected=plan.groups.filter(g=>near.some(b=>overlap(g.bounds,b)));
 // Reuse a conservative superset if nothing newly reachable entered it.
 // New actual neighborhoods rebuild only their current union.
 let local=plan.local;
 if(!local||!selected.every(g=>plan.selected.has(g.id)))local=localGeometry(plan,skin,selected);
 else{
  local.material=skin.material;local.sweepRevision=skin.sweepRevision;
  for(let j=0;j<local.originalVertices.length;j++){const i=local.originalVertices[j];local.p[j]=skin.p[i];local.prev[j]=skin.prev[i];}
 }
 return local;
}
