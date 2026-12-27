// Import a fitted native sewn branch into actual paired shell panels and
// preserve the independent authored waist and its explicit material ties.
// No garment name, fixed leg chart pitch, or inferred anatomical seam.
import {Triangle,Vector3} from 'three';
import {buildGroup,reconstructPairedFitted,authoredPiece,coarsenSewnChart,bindSewnChart} from './wardrobe_textiles.js';
const unit=.0024,V=(...a)=>new Vector3(...a);
const point=(m,i)=>({id:m.id,binding:{f:[i],w:[1]}});
function ringSection(g,a,material,identity){
 const parts=g.parts.filter(p=>p.start===a.first);
 if(parts.length!==1||parts[0].i!==0)return null;
 const part=parts[0],it=part.mesh.it,geo=it.o.geometry,index=geo.userData.garmentPattern??geo.index.array,source=it.fitOriginalSource??it.source;
 let first=0,at=0,count=null;
 for(const [,n,v] of it.labels){if(first===part.begin&&v===part.count){count=n;break;}at+=3*n;first+=v;}
 if(count===null)return null;
 const stride=index[at+2]-first,rows=part.count/stride,columns=count===2*(rows-1)*stride?stride:stride-1;
 if(!(Number.isInteger(rows)&&rows>1&&columns>=3&&count===2*(rows-1)*columns))return null;
 const p=Array.from({length:part.count},(_,i)=>V().fromArray(source,3*(first+i))),pattern={faces:[],uv:p.map((_,i)=>[i%stride,Math.floor(i/stride)]),periodU:columns};
 for(let r=1;r<rows;r++)for(let c=0;c<columns;c++){
   const k=(c+1)%columns,x=(r-1)*stride+c,y=(r-1)*stride+k,z=r*stride+c,w=r*stride+k;
   pattern.faces.push([x,y,z],[z,y,w]);
 }
 const panel={pattern,used:new Set(pattern.faces.flat())},coarse=coarsenSewnChart(panel,p,part.s.sites.length,material.thickness);
 // Preserve the actual closed circumference even when the native render
 // duplicates a UV edge vertex. Both authored addresses bind to it.
 for(let i=0;i<p.length;i++)panel.used.add(i);
 const dense=bindSewnChart(panel,p,coarse),piece=authoredPiece(identity+'/section/'+a.first,material,coarse.sites.map(i=>p[i]),coarse,coarse.sites.map(i=>V().fromArray(geo.attributes.position.array,3*(first+i))));
 Object.assign(piece,{first:a.first,n:a.n,slot:a.slot,ring:{part,p,pattern,coarse,dense,rows,stride,columns}});
 return piece;
}
export function referenceBoundaryAttachment(section,targets){
 const {m,ring}=section,{coarse,rows}=ring,tri=new Triangle(),near=V(),w=V();
 const edges=[0,rows-1].map(r=>coarse.uv.map((q,i)=>q[1]===r?i:null).filter(i=>i!==null));
 const options=edges.map(edge=>edge.map(i=>{
   const at=m.referenceP[i];let best=null,distance=Infinity;
   for(const target of targets)for(const f of target.faces){
     tri.set(...f.map(k=>target.referenceP[k])).closestPointToPoint(at,near);
     const value=at.distanceToSquared(near);
     if(value>=distance||!tri.getBarycoord(near,w))continue;
     const weights=w.toArray().map(x=>Math.max(0,x)),sum=weights.reduce((a,b)=>a+b,0);
     if(!sum)continue;distance=value;best={a:point(m,i),b:{id:target.id,binding:{f:f.slice(),w:weights.map(x=>x/sum)}},slack:Math.sqrt(value)};
   }
   if(!best)throw RangeError('Missing adjacent authored seam surface');
   return best;
 }));
 const mean=rows=>rows.reduce((sum,r)=>sum+r.slack,0)/rows.length;
 if(options.some(rows=>!rows.length))throw RangeError('Missing ring boundary');
 const edge=mean(options[0])<=mean(options[1])?0:1,links=options[edge];
 return {links,evidence:{first:section.first,boundary:edge,count:links.length,meanM:mean(links),maxM:Math.max(...links.map(l=>l.slack)),otherMeanM:mean(options[1-edge])}};
}
export function fittedLowerConstruction(id,g,weave,material,identity){
 const pairs=reconstructPairedFitted(g,material,{identity});
 if(pairs.length!==1)return null;
 const pair=pairs[0],sectionStarts=new Set(pair.charts.map(c=>c.part.start));
 const original=buildGroup(id,g.p,weave,{upper:()=>false,identity:{bottom:identity,top:identity},material:{bottom:material,top:material}});
 if(!original)return null;
 const remaining=original.articles.filter(a=>!sectionStarts.has(a.first)).map(a=>ringSection(g,a,material,identity)??a);
 const pieces=[...pair.pieces,...remaining],bindings=new Map(),removed=new Set(),trimSeams=[],trimEvidence=[];
 for(const [side,ch] of pair.charts.entries()){
   const part=ch.part,m=pair.pieces[side].m,trimSites=new Set();
   for(const [k,site] of part.s.sites.entries()){
     const i=site-part.i;
     if(!Number.isInteger(i))throw RangeError('Unrecognized authored fitted site address');
     if(i<0||i>=ch.p.length){trimSites.add(k);continue;}
     const row=pair.dense[side].bindings.get(i),native=part.start+k;
     if(!row){removed.add(native);continue;}
     bindings.set(native,{point:{id:m.id,binding:{f:row.f.slice(),w:row.weights.slice()}},mesh:m,side,vertex:i});
   }
   if(trimSites.size){
     // Native source sections may include a separately authored cuff or
     // binding before the main chart. Preserve its real sparse faces and
     // boundary proxies, not a guessed extrapolation of the leg opening.
     const a=original.articles.find(q=>q.first===part.start),old=a.m;
     const faces=old.faces.filter(f=>f.some(k=>trimSites.has(k))&&f.every(k=>trimSites.has(k)||bindings.has(part.start+k)));
     const used=[...new Set(faces.flat())].sort((a,b)=>a-b),indices=new Map(used.map((k,i)=>[k,i]));
     if([...trimSites].some(k=>!indices.has(k)))throw RangeError('Authored trim site lacks retained material face');
     const piece=authoredPiece(identity+'/trim/'+part.start,material,used.map(k=>old.referenceP[k]),{faces:faces.map(f=>f.map(k=>indices.get(k))),uv:used.map(k=>old.uv[k]),periodU:old.periodU},used.map(k=>old.p[k]));
     pieces.push(piece);
     for(const [i,k] of used.entries()){
       const native=part.start+k;
       if(trimSites.has(k))bindings.set(native,{point:point(piece.m,i),mesh:piece.m,side:null,vertex:i});
       else trimSeams.push({a:point(piece.m,i),b:bindings.get(native).point,slack:0});
     }
     trimEvidence.push({section:part.start,trimSites:trimSites.size,faces:faces.length,boundaryProxies:used.length-trimSites.size});
   }
 }
 for(const a of remaining)for(let i=0;i<a.n;i++){
   if(a.ring){
     const vertex=a.ring.part.s.sites[i],row=a.ring.dense.bindings.get(vertex);
     if(!row)throw RangeError('Unbound authored ring vertex');
     bindings.set(a.first+i,{point:{id:a.m.id,binding:{f:row.f.slice(),w:row.weights.slice()}},mesh:a.m,side:null,vertex,section:a});
   }else bindings.set(a.first+i,{point:point(a.m,i),mesh:a.m,side:null,vertex:i});
 }
 const meshes=pieces.map(a=>a.m),seams=pair.seams.concat(trimSeams),evidence={trimEvidence,waistAttachment:[],nativeTies:0,occludedInteriorTies:0,retainedBySection:remaining.map(a=>({first:a.first,n:a.n})),replacedLegTies:0};
 const seen=new Set();
 for(let j=0;j<g.edges.length;j+=4){
   const u=g.edges[j]/3,v=g.edges[j+1]/3;
   const a=bindings.get(u),b=bindings.get(v);
   if(!a||!b){
     if(removed.has(u)||removed.has(v)){evidence.occludedInteriorTies++;continue;}
     throw RangeError('Unbound authored fitted material tie');
   }
   if(a.mesh===b.mesh)continue;
   if(a.side!=null&&b.side!=null){evidence.replacedLegTies++;continue;}
   const key=u<v?u+':'+v:v+':'+u;
   if(seen.has(key))continue;
   const slack=g.edges[j+2]*unit;
   if(!Number.isFinite(slack)||slack<0)throw RangeError('Invalid native fitted rest tie');
   // The native assembler's cross-sheet edges are a synthetic global
   // proximity spring graph, not cut/sew evidence. Retain only its
   // indication that the two actual source sections are associated.
   seen.add(key);evidence.nativeTies++;
 }
 for(const a of remaining)if(a.ring){
   const related=[...seen].some(key=>key.split(':').some(i=>+i>=a.first&&+i<a.first+a.n));
   if(!related)continue;
   const attached=referenceBoundaryAttachment(a,pair.pieces.map(p=>p.m));
   seams.push(...attached.links);evidence.waistAttachment.push(attached.evidence);
 }
 // Existing true explicit joins involving an independent retained section
 // stay connected through actual native interpolation addresses.
 function address(array,index){
   const v=index/3,part=g.parts.find(p=>(p.mesh.it.freeWorld===array||p.mesh.xyz===array)&&v>=p.begin&&v<p.begin+p.count);
   if(!part)return null;
   if(sectionStarts.has(part.start)){
     const side=pair.charts.findIndex(c=>c.part.start===part.start),ch=pair.charts[side];
     const row=part===ch.part?pair.dense[side].bindings.get(v-ch.first):null;
     if(!row)return null;
     return {id:pair.pieces[side].m.id,binding:{f:row.f.slice(),w:row.weights.slice()}};
   }
   const section=remaining.find(a=>a.first===part.start),m=section?.m;
   if(!m)return null;
   if(section.ring){
     const row=section.ring.dense.bindings.get(part.i+v-part.begin);
     return row?{id:m.id,binding:{f:row.f.slice(),w:row.weights.slice()}}:null;
   }
   const at=4*(part.i+v-part.begin),f=Array.from(part.s.ix.slice(at,at+4)),w=Array.from(part.s.weights.slice(at,at+4)),sum=w.reduce((a,b)=>a+b,0);
   return sum?{id:m.id,binding:{f,w:w.map(q=>q/sum)}}:null;
 }
 let nativeJoins=0;
 for(const [x,i,y,j] of g.joins){
   const a=address(x,i),b=address(y,j);
   if(!a||!b||a.id===b.id)continue;
   if(pair.pieces.some(p=>p.m.id===a.id)&&pair.pieces.some(p=>p.m.id===b.id))continue;
   seams.push({a,b,slack:0});nativeJoins++;
 }
 // These are connected articles in a single sewn garment, and their
 // authored overlapping seam reference clearance is not a new collision.
 // Distinct charts retain separate material coordinates.
 const parent=new Map(meshes.map(m=>[m.id,m.id]));
 const root=id=>{while(parent.get(id)!==id)id=parent.get(id);return id;};
 for(const {a,b} of seams){if(!parent.has(a.id)||!parent.has(b.id))continue;parent.set(root(b.id),root(a.id));}
 for(const m of meshes){m.root=identity+'/'+root(m.id);m.materialChart=m.id;}
 evidence.nativeJoins=nativeJoins;
 evidence.unresolvedSections=remaining.filter(a=>!a.ring).map(a=>a.first);
 const nativePosition=i=>{
   const b=bindings.get(i);if(!b)return null;
   if(b.side!=null){
     const row=pair.dense[b.side].bindings.get(b.vertex),[a,c,d]=row.f.map(k=>b.mesh.p[k]),e=V().subVectors(c,a),q=V().subVectors(d,a);
     return a.clone().multiplyScalar(row.weights[0]).addScaledVector(c,row.weights[1]).addScaledVector(d,row.weights[2]).addScaledVector(e,row.detail[0]).addScaledVector(q,row.detail[1]).addScaledVector(e.clone().cross(q).normalize(),row.detail[2]);
   }
   if(b.section?.ring){
     const row=b.section.ring.dense.bindings.get(b.vertex),[a,c,d]=row.f.map(k=>b.mesh.p[k]),e=V().subVectors(c,a),q=V().subVectors(d,a);
     return a.clone().multiplyScalar(row.weights[0]).addScaledVector(c,row.weights[1]).addScaledVector(d,row.weights[2]).addScaledVector(e,row.detail[0]).addScaledVector(q,row.detail[1]).addScaledVector(e.clone().cross(q).normalize(),row.detail[2]);
   }
   return b.mesh.p[b.vertex].clone();
 };
 return {id,g,pair,pieces,meshes,seams,bindings,removed,remaining,evidence,nativePosition,original};
}
