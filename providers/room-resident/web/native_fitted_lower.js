import {materialSample} from './textile_attachment_geometry.js';
// Import a fitted native sewn branch into actual paired shell panels and
// preserve the independent authored waist and its explicit material ties.
// No garment name, fixed leg chart pitch, or inferred anatomical seam.
import {Triangle,Vector3} from 'three';
import {materialPointGradient} from './textile_bound_contact.js';
import {buildGroup,reconstructPairedFitted,authoredPiece,bindSewnChart} from './wardrobe_textiles.js';
const unit=.0024,V=(...a)=>new Vector3(...a);
const point=(m,i)=>({id:m.id,binding:{f:[i],w:[1]}});
function ringSection(g,a,material,identity,position){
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
 const panel={pattern,used:new Set(pattern.faces.flat())};
 // A narrow closed band cannot keep every dense boundary as a physical
 // node while eliminating almost all interior rows: that creates long
 // thin membrane triangles. Use the native physical sample *area pitch*
 // and the actual source dimensions to build a regular ring metric. The
 // dense original boundary remains an exact interpolated material address.
 const area=pattern.faces.reduce((sum,[a,b,c])=>sum+V().subVectors(p[b],p[a]).cross(V().subVectors(p[c],p[a])).length()*.5,0);
 let circumference=0,height=0;
 for(let r=0;r<rows;r++)for(let c=0;c<columns;c++)circumference+=p[r*stride+c].distanceTo(p[r*stride+(c+1)%columns])/rows;
 for(let c=0;c<columns;c++)for(let r=1;r<rows;r++)height+=p[r*stride+c].distanceTo(p[(r-1)*stride+c])/columns;
 const pitch=Math.sqrt(area/part.s.sites.length);
 if(!(pitch>0&&circumference>0&&height>0))throw RangeError('Degenerate authored ring metric');
 const physicalColumns=Math.min(columns,Math.max(3,Math.ceil(circumference/pitch))),physicalRows=Math.min(rows,Math.max(2,Math.ceil(height/pitch)+1));
 const cols=Array.from({length:physicalColumns},(_,i)=>Math.floor(i*columns/physicalColumns)),rr=Array.from({length:physicalRows},(_,i)=>Math.round(i*(rows-1)/(physicalRows-1)));
 const sites=rr.flatMap(r=>cols.map(c=>r*stride+c)),faces=[];
 for(let r=1;r<physicalRows;r++)for(let c=0;c<physicalColumns;c++){
   const n=(c+1)%physicalColumns,a=(r-1)*physicalColumns+c,b=(r-1)*physicalColumns+n,z=r*physicalColumns+c,w=r*physicalColumns+n;
   faces.push([a,b,z],[z,b,w]);
 }
 const coarse={sites,faces,uv:sites.map(i=>pattern.uv[i]),periodU:columns,pitch,physicalColumns,physicalRows};
 // Preserve the actual closed circumference even when the native render
 // duplicates a UV edge vertex. Both authored addresses bind to it.
 for(let i=0;i<p.length;i++)panel.used.add(i);
 const dense=bindSewnChart(panel,p,coarse),piece=authoredPiece(identity+'/section/'+a.first,material,coarse.sites.map(i=>p[i]),coarse,coarse.sites.map(i=>position(it,first+i)));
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
 return {links,evidence:{first:section.first,boundary:edge,count:links.length,meanM:mean(links),maxM:Math.max(...links.map(l=>l.slack)),otherMeanM:mean(options[1-edge]),physicalRows:coarse.physicalRows,physicalColumns:coarse.physicalColumns,pitchM:coarse.pitch}};
}
export function fittedLowerConstruction(id,g,weave,material,identity,{position=(it,i)=>V().fromArray(it.o.geometry.attributes.position.array,3*i)}={}){
 const pairs=reconstructPairedFitted(g,material,{identity,position});
 if(pairs.length!==1)return null;
 const pair=pairs[0],sectionStarts=new Set(pair.charts.map(c=>c.part.start));
 const original=buildGroup(id,g.p,weave,{upper:()=>false,identity:{bottom:identity,top:identity},material:{bottom:material,top:material}});
 if(!original)return null;
 const remaining=original.articles.filter(a=>!sectionStarts.has(a.first)).map(a=>ringSection(g,a,material,identity,position)??a);
 const pieces=[...pair.pieces,...remaining],bindings=new Map(),removed=new Set(),trimSeams=[],trimEvidence=[];
 for(const [side,ch] of pair.charts.entries()){
   const part=ch.part,m=pair.pieces[side].m,trimSites=new Set();
   for(const [k,site] of part.s.sites.entries()){
     const i=site-part.i;
     if(!Number.isInteger(i))throw RangeError('Unrecognized authored fitted site address');
     if(i<0||i>=ch.p.length){trimSites.add(k);continue;}
     const row=pair.dense[side].bindings.get(i),native=part.start+k;
     if(!row){removed.add(native);continue;}
     bindings.set(native,{point:{id:m.id,binding:{f:row.f.slice(),w:row.weights.slice(),samples:[materialSample(row)]}},mesh:m,side,vertex:i});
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
     bindings.set(a.first+i,{point:{id:a.m.id,binding:{f:row.f.slice(),w:row.weights.slice(),samples:[materialSample(row)]}},mesh:a.m,side:null,vertex,section:a});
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
     return {id:pair.pieces[side].m.id,binding:{f:row.f.slice(),w:row.weights.slice(),samples:[materialSample(row)]}};
   }
   const section=remaining.find(a=>a.first===part.start),m=section?.m;
   if(!m)return null;
   if(section.ring){
     const row=section.ring.dense.bindings.get(part.i+v-part.begin);
     return row?{id:m.id,binding:{f:row.f.slice(),w:row.weights.slice(),samples:[materialSample(row)]}}:null;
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
 const nativePosition=(i,positions=null)=>{
   const b=bindings.get(i);if(!b)return null;const p=positions?.get(b.mesh)??b.mesh.p;
   if(b.side!=null){
     const row=pair.dense[b.side].bindings.get(b.vertex),[a,c,d]=row.f.map(k=>p[k]),e=V().subVectors(c,a),q=V().subVectors(d,a);
     return a.clone().multiplyScalar(row.weights[0]).addScaledVector(c,row.weights[1]).addScaledVector(d,row.weights[2]).addScaledVector(e,row.detail[0]).addScaledVector(q,row.detail[1]).addScaledVector(e.clone().cross(q).normalize(),row.detail[2]);
   }
   if(b.section?.ring){
     const row=b.section.ring.dense.bindings.get(b.vertex),[a,c,d]=row.f.map(k=>p[k]),e=V().subVectors(c,a),q=V().subVectors(d,a);
     return a.clone().multiplyScalar(row.weights[0]).addScaledVector(c,row.weights[1]).addScaledVector(d,row.weights[2]).addScaledVector(e,row.detail[0]).addScaledVector(q,row.detail[1]).addScaledVector(e.clone().cross(q).normalize(),row.detail[2]);
   }
   return p[b.vertex].clone();
 };
 // Reconstruct the exact visible dense topology and its physical
 // displacement. Original trim stencils use their native actual site
 // addresses. Missing nonzero source weights are reported, never hidden.
 const recipes=new Map();
 for(const part of g.parts){
   const it=part.mesh.it;if(recipes.has(it))continue;
   const geo=it.o.geometry,original=Array.from(geo.userData.garmentPattern??geo.index.array),vertices=geo.attributes.position.count;
   const q={it,original,faces:[],labels:[],reference:Array.from({length:vertices},(_,i)=>position(it,i)),parts:g.parts.filter(p=>p.mesh.it===it)};
   let first=0,at=0;
   for(const [label,count,n] of it.labels){
     const side=pair.charts.findIndex(c=>c.it===it&&c.first===first&&c.p.length===n);
     const section=remaining.find(a=>a.ring?.part.mesh.it===it&&a.ring.part.begin===first&&a.ring.part.count===n);
     const faces=side>=0?pair.sewn.panels[side].pattern.faces:section?section.ring.pattern.faces:null;
     if(faces){for(const f of faces)q.faces.push(...f.map(i=>i+first));q.labels.push([label,faces.length,n]);}
     else {q.faces.push(...original.slice(at,at+3*count));q.labels.push([label,count,n]);}
     first+=n;at+=3*count;
   }
   recipes.set(it,q);
 }
 const nativeInitial=new Map([...bindings.keys()].map(i=>[i,nativePosition(i)]));
 const denseOutput=(positions=null)=>{
   const current=new Map([...bindings.keys()].map(i=>[i,nativePosition(i,positions)])),surfaces=[];
   for(const r of recipes.values()){
     const p=r.reference.map(v=>v.clone()),written=new Set(),missing=[];
     for(const [side,ch] of pair.charts.entries())if(ch.it===r.it)pair.dense[side].draw(positions?.get(pair.pieces[side].m)??pair.pieces[side].m.p,(i,q)=>{p[ch.first+i].copy(q);written.add(ch.first+i);});
     for(const a of remaining)if(a.ring?.part.mesh.it===r.it)a.ring.dense.draw(positions?.get(a.m)??a.m.p,(i,q)=>{const k=a.ring.part.begin+i;p[k].copy(q);written.add(k);});
     for(const part of r.parts)for(let i=0;i<part.count;i++){
       const k=part.begin+i;if(written.has(k))continue;
       if(pair.charts.some(ch=>ch.part===part))continue; // removed inner panel faces are no longer physical
       for(let j=4*(part.i+i);j<4*(part.i+i+1);j++){
         const w=part.s.weights[j];if(!w)continue;
         const native=part.start+part.s.ix[j],q=current.get(native),old=nativeInitial.get(native);
         if(!q||!old){missing.push({vertex:k,native,weight:w});continue;}
         p[k].addScaledVector(V().subVectors(q,old),w);
       }
       written.add(k);
     }
     surfaces.push({it:r.it,p,faces:r.faces,labels:r.labels,missing,original:r.original});
   }
   return surfaces;
 };
 const offsets=new Map();let start=0;
 for(const m of meshes){offsets.set(m,start);start+=m.p.length;}
 const accumulate=(dst,src,w=1)=>{for(const [i,v] of src){if(!dst.has(i))dst.set(i,V());dst.get(i).addScaledVector(v,w);}return dst;};
 const virtual=(m,row,direction)=>new Map([...materialPointGradient(row,m.p,direction)].map(([i,v])=>[offsets.get(m)+i,v]));
 const nativeGradient=(i,direction)=>{
   const b=bindings.get(i);if(!b)throw RangeError('Unbound authored fitted trim address');
   if(b.side!=null)return virtual(b.mesh,pair.dense[b.side].bindings.get(b.vertex),direction);
   if(b.section?.ring)return virtual(b.mesh,b.section.ring.dense.bindings.get(b.vertex),direction);
   return new Map([[offsets.get(b.mesh)+b.vertex,direction.clone()]]);
 };
 function gradient(it,i,direction){
   for(const [side,ch] of pair.charts.entries())if(ch.it===it&&i>=ch.first&&i<ch.first+ch.p.length){
     const row=pair.dense[side].bindings.get(i-ch.first);
     if(!row)throw RangeError('Removed inner material has no contact address');
     return virtual(pair.pieces[side].m,row,direction);
   }
   for(const a of remaining)if(a.ring?.part.mesh.it===it&&i>=a.ring.part.begin&&i<a.ring.part.begin+a.ring.part.count)return virtual(a.m,a.ring.dense.bindings.get(i-a.ring.part.begin),direction);
   const part=recipes.get(it).parts.find(p=>i>=p.begin&&i<p.begin+p.count);
   if(!part)throw RangeError('Missing fitted material section');
   const row=new Map();
   for(let j=4*(part.i+i-part.begin);j<4*(part.i+i-part.begin+1);j++)if(part.s.weights[j])accumulate(row,nativeGradient(part.start+part.s.ix[j],direction),part.s.weights[j]);
   return row;
 }
 // Evaluate one exact virtual material address without rebuilding
 // the dense mesh. A local implicit trial may substitute only its moved
 // physical node, preserving the actual previous material point.
 function rowValue(mesh,row,override){
   const [a,b,c]=row.f.map(k=>override?.m===mesh&&override.i===k?override.p:mesh.p[k]),e=V().subVectors(b,a),q=V().subVectors(c,a);
   return a.clone().multiplyScalar(row.weights[0]).addScaledVector(b,row.weights[1]).addScaledVector(c,row.weights[2]).addScaledVector(e,row.detail[0]).addScaledVector(q,row.detail[1]).addScaledVector(e.clone().cross(q).normalize(),row.detail[2]);
 }
 function nativeValue(i,override){
   const b=bindings.get(i);if(!b)throw RangeError('Unbound authored fitted trim address');
   if(b.side!=null)return rowValue(b.mesh,pair.dense[b.side].bindings.get(b.vertex),override);
   if(b.section?.ring)return rowValue(b.mesh,b.section.ring.dense.bindings.get(b.vertex),override);
   return (override?.m===b.mesh&&override.i===b.vertex?override.p:b.mesh.p[b.vertex]).clone();
 }
 function densePoint(it,i,override){
   for(const [side,ch] of pair.charts.entries())if(ch.it===it&&i>=ch.first&&i<ch.first+ch.p.length){const row=pair.dense[side].bindings.get(i-ch.first);if(!row)throw RangeError('Removed inner material has no contact address');return rowValue(pair.pieces[side].m,row,override);}
   for(const a of remaining)if(a.ring?.part.mesh.it===it&&i>=a.ring.part.begin&&i<a.ring.part.begin+a.ring.part.count)return rowValue(a.m,a.ring.dense.bindings.get(i-a.ring.part.begin),override);
   const recipe=recipes.get(it),part=recipe.parts.find(p=>i>=p.begin&&i<p.begin+p.count),q=recipe.reference[i].clone();
   if(!part)throw RangeError('Missing fitted material section');
   for(let j=4*(part.i+i-part.begin);j<4*(part.i+i-part.begin+1);j++)if(part.s.weights[j]){const native=part.start+part.s.ix[j];q.addScaledVector(nativeValue(native,override).sub(nativeInitial.get(native)),part.s.weights[j]);}
   return q;
 }
 const globalNodes=meshes.flatMap(m=>m.p.map((_,i)=>({m,i})));
 let influence=new Map(meshes.map(m=>[m,m.p.map(()=>[])]));
 // The exact continuous sweep still queries every actual dense face.
 // Its current contacts define the active constraints for the next
 // expensive local element trial, just as a nonlinear active-set solve.
 // Nonactive points are not dropped from physics or collision admission.
 function activateContactRows(rows){
   influence=new Map(meshes.map(m=>[m,m.p.map(()=>[])]));const active=new Map();
   for(const row of rows)for(const ref of row.sources??[]){if(!active.has(ref.it))active.set(ref.it,new Set());active.get(ref.it).add(ref.i);}
   for(const [it,indices] of active)for(const i of indices){
     const support=new Set();
     for(const axis of [V(1,0,0),V(0,1,0),V(0,0,1)])for(const k of gradient(it,i,axis).keys())support.add(k);
     for(const k of support){const {m,i:node}=globalNodes[k];influence.get(m)[node].push({it,i});}
   }
 }
 function projectDenseNode(m,i,p,old,skin){
   const start=p.clone(),global=offsets.get(m)+i;
   for(const ref of influence.get(m)[i]){
     const q=densePoint(ref.it,ref.i),prev=densePoint(ref.it,ref.i,{m,i,p:old}),intended=q.clone();
     if(!skin.project(q,prev,false))continue;
     const delta=q.sub(intended),depth=delta.length();if(!(depth>1e-12))continue;
     const g=gradient(ref.it,ref.i,delta.divideScalar(depth)).get(global),mass=g?.lengthSq()??0;
     if(mass>1e-20)p.addScaledVector(g,depth/mass);
   }
   return !p.equals(start);
 }
 function contactSurfaces(previous){
   return denseOutput().map(q=>{
     const r=recipes.get(q.it),old=previous.find(p=>p.it===q.it);
     if(q.missing.length||!old)throw RangeError('Incomplete fitted dense material contact address');
     let surface=r.contact;
     if(!surface){
       const used=[...new Set(q.faces)].sort((a,b)=>a-b),map=new Map(used.map((i,k)=>[i,k])),faces=[];
       for(let i=0;i<q.faces.length;i+=3)faces.push(q.faces.slice(i,i+3).map(k=>map.get(k)));
       surface=r.contact={id:id+'/dense/'+q.it.id,it:q.it,material,p:used.map(()=>V()),prev:used.map(()=>V()),faces,used,gradient:(i,n)=>gradient(q.it,i,n)};
     }
     for(const [k,i] of surface.used.entries()){surface.p[k].copy(q.p[i]);surface.prev[k].copy(old.p[i]);}
     return surface;
   });
 }
 return {id,g,pair,pieces,meshes,seams,bindings,removed,remaining,evidence,nativePosition,original,recipes,denseOutput,contactSurfaces,gradient,densePoint,projectDenseNode,activateContactRows};
}

// Place real open lower material rows around their actual corresponding
// limbs, then the independent closed waist around the combined support.
// This is initial unilateral contact only, not a permanent correspondence.
export function supportFittedConstruction(result,sim,supportRing,dt){
 const {pair,remaining}=result,items=new Set(result.recipes.keys()),unit=.0024;
 const surface=[[],[]];let offset=0;
 for(const [it,n] of sim.fabric.base){
   let first=0;
   for(const [label,,count] of it.labels??[]){
     const side=/^(?:Skin|Covered|Pelvic foundation|Foot contour)\.([LR])(?: upper)?$/.exec(label);
     if(side)for(let i=first;i<first+count;i++){const k=12*(offset+i),B=sim.fabric.B;surface[side[1]==='L'?0:1].push([B[k],B[k+1],B[k+2]]);}
     first+=count;
   }offset+=n;
 }
 if(surface.some(s=>!s.length))return null;
 const dense=pair.charts.map((ch,side)=>{
   const m=pair.pieces[side].m,p=ch.p.map(v=>v.clone());
   pair.dense[side].draw(m.p,(i,q)=>p[i].copy(q));
   return p;
 });
 const score=pair.charts.map((ch,side)=>surface.map(points=>{
   let total=0,n=0;
   for(let r=0;r<=pair.sewn.split;r++){
     const q=V();for(let c=0;c<ch.columns;c++)q.add(dense[side][r*ch.stride+c]);q.divideScalar(ch.columns*unit);
     let y=Infinity,d=Infinity;for(const p of points){const h=Math.abs(p[1]-q.y),x=(p[0]-q.x)**2+(p[2]-q.z)**2;if(h<y){y=h;d=x;}else if(h===y)d=Math.min(d,x);}
     total+=d;n++;
   }return total/n;
 }));
 const association=score[0][0]+score[1][1]<=score[0][1]+score[1][0]?[1,2]:[2,1],world={...sim,list:sim.list.filter(it=>!items.has(it))};
 const layer=[];
 for(const [side,ch] of pair.charts.entries()){
   const piece=pair.pieces[side],m=piece.m,p=Float64Array.from(dense[side].flatMap(v=>v.clone().divideScalar(unit).toArray())),rest=Float64Array.from(ch.p.flatMap(v=>v.clone().divideScalar(unit).toArray())),velocity=new Float64Array(p.length);
   supportRing(world,p,velocity,rest,(r,c)=>3*(r*ch.stride+c),pair.sewn.split+1,ch.columns,0,m.material.thickness/unit,true,association[side]);
   for(const [i,k] of pair.coarse[side].sites.entries())if(Math.floor(k/ch.stride)<=pair.sewn.split){m.p[i].fromArray(p,3*k).multiplyScalar(unit);m.prev[i].copy(m.p[i]);}
   const samples=[];pair.dense[side].draw(m.p,(i,q)=>samples.push(...q.clone().divideScalar(unit).toArray()));
   layer.push({...ch.it,garmentSupport:Float64Array.from(samples)});
 }
 for(const a of remaining)if(a.ring){
   const m=a.m,{physicalRows,physicalColumns}=a.ring.coarse,p=Float64Array.from(m.p.flatMap(v=>v.clone().divideScalar(unit).toArray())),rest=Float64Array.from(m.referenceP.flatMap(v=>v.clone().divideScalar(unit).toArray())),velocity=new Float64Array(p.length);
   supportRing({...world,list:[...world.list,...layer]},p,velocity,rest,(r,c)=>3*(r*physicalColumns+c),physicalRows,physicalColumns,0,m.material.thickness/unit,true);
   for(let i=0;i<m.p.length;i++){m.p[i].fromArray(p,3*i).multiplyScalar(unit);m.prev[i].copy(m.p[i]);}
 }
 return {association,rows:pair.sewn.split+1};
}
