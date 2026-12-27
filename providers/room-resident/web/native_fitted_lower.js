import {staticSelfIntersections} from './textile_static_contact.js';
import {embedPairedSewnCharts} from './textile_sewn_embedding.js';
import {materialSample,materialAttachmentPoint} from './textile_attachment_geometry.js';
// Import a fitted native sewn branch into actual paired shell panels and
// preserve the independent authored waist and its explicit material ties.
// No garment name, fixed leg chart pitch, or inferred anatomical seam.
import {Triangle,Vector3} from 'three';
import {materialPointGradient} from './textile_bound_contact.js';
import {buildGroup,reconstructPairedFitted,authoredPiece,bindSewnChart} from './wardrobe_textiles.js';
const unit=.0024,V=(...a)=>new Vector3(...a),meanVectors=points=>points.reduce((q,p)=>q.add(p),V()).divideScalar(points.length);
const point=(m,i)=>({id:m.id,binding:{f:[i],w:[1]}});
function ringSection(g,a,material,identity,position){
 const parts=g.parts.filter(p=>p.start===a.first);
 if(parts.length!==1||parts[0].i!==0)return null;
 return authoredRingSection(parts[0],a,material,identity,position,parts[0].s.sites.length);
}
function authoredRingSection(part,a,material,identity,position,siteCount,{preserveCrossSection=false,fullResolution=false}={}){
 const it=part.mesh.it,geo=it.o.geometry,index=geo.userData.garmentPattern??geo.index.array,source=it.fitOriginalSource??it.source;
 let first=0,at=0,count=null;
 for(const [,n,v] of it.labels){if(first===part.begin&&v===part.count){count=n;break;}at+=3*n;first+=v;}
 if(count===null)return null;
 const actual=[];for(let i=at;i<at+3*count;i+=3)actual.push(Array.from(index.slice(i,i+3),k=>k-first));
 // A ring's topology, not triangle ordering, establishes its chart.
 // Authored meshes may emit all first cell triangles before the second,
 // reverse winding, or duplicate the periodic display edge.
 let shape=null;
 for(let stride=3;stride<=part.count/2;stride++)if(part.count%stride===0){
   const rows=part.count/stride;
   for(const columns of [stride,stride-1])if(columns>=3&&count===2*(rows-1)*columns){
     const cells=new Map();let valid=true;
     for(const face of actual){
       const rr=face.map(i=>Math.floor(i/stride)),cc=face.map(i=>i%stride===columns?0:i%stride);
       if(face.some(i=>i<0||i>=part.count)||Math.max(...rr)-Math.min(...rr)!==1||new Set(cc).size!==2){valid=false;break;}
       const [x,y]=[...new Set(cc)],c=(x+1)%columns===y?x:(y+1)%columns===x?y:-1;
       if(c<0){valid=false;break;}const key=Math.min(...rr)+":"+c;cells.set(key,(cells.get(key)??0)+1);
     }
     if(valid&&cells.size===(rows-1)*columns&&[...cells.values()].every(n=>n===2)){shape={stride,rows,columns};break;}
   }
   if(shape)break;
 }
 if(!shape)return null;
 const {stride,rows,columns}=shape,p=Array.from({length:part.count},(_,i)=>V().fromArray(source,3*(first+i)));
 const pattern={faces:actual.map(face=>face.map(i=>i%stride===columns?i-columns:i)),uv:p.map((_,i)=>[i%stride,Math.floor(i/stride)]),periodU:columns};
 const signedArea=face=>{const [a,b,c]=face.map(i=>pattern.uv[i]),u=x=>{let d=x-a[0];if(d>columns/2)d-=columns;if(d<-columns/2)d+=columns;return d;};return u(b[0])*(c[1]-a[1])-u(c[0])*(b[1]-a[1]);};
 const orientation=Math.sign(pattern.faces.reduce((sum,face)=>sum+signedArea(face),0));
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
 const pitch=Math.sqrt(area/siteCount);
 if(!(pitch>0&&circumference>0&&height>0))throw RangeError('Degenerate authored ring metric');
 const physicalColumns=fullResolution?columns:Math.min(columns,Math.max(3,Math.ceil(circumference/pitch))),physicalRows=preserveCrossSection?rows:Math.min(rows,Math.max(2,Math.ceil(height/pitch)+1));
 const cols=Array.from({length:physicalColumns},(_,i)=>Math.floor(i*columns/physicalColumns)),rr=Array.from({length:physicalRows},(_,i)=>Math.round(i*(rows-1)/(physicalRows-1)));
 const sites=rr.flatMap(r=>cols.map(c=>r*stride+c)),faces=[];
 for(let r=1;r<physicalRows;r++)for(let c=0;c<physicalColumns;c++){
   const n=(c+1)%physicalColumns,a=(r-1)*physicalColumns+c,b=(r-1)*physicalColumns+n,z=r*physicalColumns+c,w=r*physicalColumns+n;
   faces.push(...(orientation<0?[[a,z,b],[z,w,b]]:[[a,b,z],[z,b,w]]));
 }
 if(fullResolution&&physicalRows===rows&&physicalColumns===columns){
   const address=new Map(sites.map((i,j)=>[i,j]));
   // The authored dense ring may use a different cell diagonal.
   // Full resolution means the exact same native material triangles,
   // not an independently retessellated visual approximation.
   faces.splice(0,faces.length,...pattern.faces.map(f=>f.map(i=>address.get(i))));
 }
 const coarse={sites,faces,uv:sites.map(i=>pattern.uv[i]),periodU:columns,pitch,physicalColumns,physicalRows};
 // Preserve the actual closed circumference even when the native render
 // duplicates a UV edge vertex. Both authored addresses bind to it.
 for(let i=0;i<p.length;i++)panel.used.add(i);
 const dense=bindSewnChart(panel,p,coarse),piece=authoredPiece(a.id??identity+'/section/'+a.first,material,coarse.sites.map(i=>p[i]),coarse,coarse.sites.map(i=>position(it,first+i)));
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
// Attach a real authored closed section along the closest reference
// boundary of its associated actual dense sheet. The generated stitch
// retains the source distance and the full interpolated material address;
// no legacy proxy face bridges the two layers.
export function referenceDenseBoundaryAttachment(section,target){
 const {m,ring}=section,{chart,pattern,dense}=target,tri=new Triangle(),near=V(),w=V();
 const centres=Array.from({length:chart.rows},(_,r)=>chart.p.slice(r*chart.stride,r*chart.stride+chart.columns).reduce((p,v)=>p.add(v),V()).divideScalar(chart.columns));

 const edges=[0,ring.rows-1].map(r=>ring.coarse.uv.map((q,i)=>q[1]===r?i:null).filter(i=>i!==null));
 const options=edges.map(edge=>edge.map(i=>{
   const at=m.referenceP[i];let best=null,distance=Infinity;
   for(const f of pattern.faces){
     tri.set(...f.map(k=>chart.p[k])).closestPointToPoint(at,near);const d=at.distanceToSquared(near);
     if(d>=distance||!tri.getBarycoord(near,w))continue;
     const weights=w.toArray().map(x=>Math.max(0,x)),sum=weights.reduce((a,b)=>a+b,0);if(!sum)continue;
     const coeff=new Map(),samples=[];
     for(let j=0;j<3;j++)if(weights[j]){
       const row=dense.bindings.get(f[j]);if(!row)throw RangeError('Missing authored dense attachment');
       const weight=weights[j]/sum;samples.push(materialSample(row,weight));
       for(let k=0;k<row.f.length;k++)coeff.set(row.f[k],(coeff.get(row.f[k])??0)+row.weights[k]*weight);
     }
     const f2=[...coeff.keys()],centre=centres.reduce((p,c)=>Math.abs(c.y-near.y)<Math.abs(p.y-near.y)?c:p),radial=near.clone().sub(centre);radial.y=0;
     const normal=tri.getNormal(V());if(normal.dot(radial)<0)normal.negate();
     distance=d;best={a:point(m,i),b:{id:target.m.id,binding:{f:f2,w:f2.map(k=>coeff.get(k)),samples}},slack:Math.sqrt(d),referenceSide:at.clone().sub(near).dot(normal)};
   }
   if(!best)throw RangeError('Unresolved authored dense attachment boundary');
   return best;
 }));
 const counts=new Map(),adj=new Map();
 for(const f of pattern.faces)for(let i=0;i<3;i++){const a=f[i],b=f[(i+1)%3],key=Math.min(a,b)+":"+Math.max(a,b),row=counts.get(key)??{a,b,n:0};row.n++;counts.set(key,row);}
 for(const {a,b,n} of counts.values())if(n===1){if(!adj.has(a))adj.set(a,[]);if(!adj.has(b))adj.set(b,[]);adj.get(a).push(b);adj.get(b).push(a);}
 const seen=new Set(),loops=[],closed=[];
 for(const i of adj.keys())if(!seen.has(i)){const vertices=[i];seen.add(i);for(let k=0;k<vertices.length;k++)for(const j of adj.get(vertices[k]))if(!seen.has(j)){vertices.push(j);seen.add(j);}
   const ids=new Set(vertices),edges2=[...counts.values()].filter(e=>e.n===1&&ids.has(e.a)&&ids.has(e.b));
   const distances=edges.map(edge=>edge.map(i=>{let best=Infinity;for(const {a,b} of edges2){const p=chart.p[a],d=chart.p[b].clone().sub(p),q=m.referenceP[i].clone().sub(p),t=Math.max(0,Math.min(1,q.dot(d)/(d.lengthSq()||1)));best=Math.min(best,q.addScaledVector(d,-t).length());}return best;}));
   const row={vertices:vertices.length,closed:vertices.every(v=>adj.get(v).length===2),distances:distances.map(a=>({mean:a.reduce((x,y)=>x+y,0)/a.length,max:Math.max(...a)}))};
   loops.push(row);if(row.closed){
     const order=[vertices[0]];let prior=-1,at=vertices[0];for(;;){const next=adj.get(at).find(v=>v!==prior);if(next===order[0])break;order.push(next);prior=at;at=next;}
     closed.push({row,edges:edges2,order});
   }
 }

 const mean=rows=>rows.reduce((sum,r)=>sum+r.slack,0)/rows.length;
 let boundary=mean(options[0])<=mean(options[1])?0:1,links=options[boundary],boundaryMatch=null,correspondence=null;
 // An associated closed layer may continue a real open material edge.
 // Compare boundary-to-boundary evidence rather than selecting an
 // arbitrary interior face simply because a folded layer overlaps it.
 // The alternative closed opening remains a separate physical choice.
 for(const loop of closed)for(let r=0;r<2;r++){
   const candidate=loop.row.distances[r].mean;
   if(!boundaryMatch||candidate<boundaryMatch.mean)boundaryMatch={loop,boundary:r,mean:candidate};
 }
 if(boundaryMatch){
   boundary=boundaryMatch.boundary;
   const sourceIds=edges[boundary],source=sourceIds.map(i=>m.referenceP[i]),parentIds=boundaryMatch.loop.order,parent=parentIds.map(i=>chart.p[i]);
   const arc=p=>{const a=[0];for(let i=1;i<p.length;i++)a.push(a.at(-1)+p[i].distanceTo(p[i-1]));const total=a.at(-1)+p[0].distanceTo(p.at(-1));return {a:a.map(v=>v/total),total};};
   const sourceArc=arc(source),parentArc=arc(parent),at=t=>{
     t=(t%1+1)%1;let i=parentArc.a.findIndex((x,j)=>j+1===parent.length||t<parentArc.a[j+1]);if(i<0)i=parent.length-1;
     const j=(i+1)%parent.length,k=(t-parentArc.a[i])/((j?parentArc.a[j]:1)-parentArc.a[i]||1);
     return {i,j,k,p:parent[i].clone().lerp(parent[j],k)};
   };
   let best=null;for(const sense of [-1,1])for(const phase of parentArc.a){
     let cost=0;for(let i=0;i<source.length;i++)cost+=source[i].distanceToSquared(at(phase+sense*sourceArc.a[i]).p);
     if(!best||cost<best.cost)best={sense,phase,cost};
   }
   // Where both real open boundary charts have the same number of
   // material intervals, pair their cyclic topology directly. Independent
   // arclength vertices on different parent edges produce two unequal
   // chord paths despite matching each stitch point. A one-to-one sewn
   // edge correspondence keeps the whole piecewise linear seam shared.
   let discrete=null;
   if(source.length===parent.length)for(const sense of [-1,1])for(let phase=0;phase<parent.length;phase++){
     let cost=0;for(let i=0;i<source.length;i++)cost+=source[i].distanceToSquared(parent[(phase+sense*i+parent.length)%parent.length]);
     if(!discrete||cost<discrete.cost)discrete={sense,phase,cost};
   }
   correspondence={source:source.length,parent:parent.length,continuousRmsM:Math.sqrt(best.cost/source.length),discreteRmsM:discrete?Math.sqrt(discrete.cost/source.length):null,mode:discrete?'matched-boundary-edges':'arclength'};
   links=sourceIds.map((i,n)=>{
     const j=discrete?(discrete.phase+discrete.sense*n+parent.length)%parent.length:null;
     const q=discrete?{i:j,j:(j+1)%parent.length,k:0,p:parent[j]}:at(best.phase+best.sense*sourceArc.a[n]),coeff=new Map(),samples=[];
     for(const [v,weight] of [[parentIds[q.i],1-q.k],[parentIds[q.j],q.k]])if(weight){const row=dense.bindings.get(v);if(!row)throw RangeError('Missing real open seam address');samples.push(materialSample(row,weight));for(let k=0;k<row.f.length;k++)coeff.set(row.f[k],(coeff.get(row.f[k])??0)+row.weights[k]*weight);}
     const f=[...coeff.keys()];return {a:point(m,i),b:{id:target.m.id,binding:{f,w:f.map(k=>coeff.get(k)),samples}},slack:0,boundaryJoin:true,authoredGapM:m.referenceP[i].distanceTo(q.p)};
   });
 }
 const values=options.flat().map(q=>q.referenceSide),outside=values.filter(v=>v>0).length,inside=values.filter(v=>v<0).length;
 return {links,evidence:{boundary,count:links.length,meanM:mean(links),maxM:Math.max(...links.map(l=>l.slack)),otherMeanM:mean(options[1-boundary]),layerSide:{outside,inside,meanM:values.reduce((a,b)=>a+b,0)/values.length},boundaryLoops:loops,correspondence,openBoundary:boundaryMatch&&{vertices:boundaryMatch.loop.row.vertices,meanM:boundaryMatch.mean,maxM:Math.max(...links.map(l=>l.authoredGapM))}},outside:outside>inside};
}
export function fittedLowerConstruction(id,g,weave,material,identity,{position=(it,i)=>V().fromArray(it.o.geometry.attributes.position.array,3*i),assembled=null,fullResolution=false,fullFold=fullResolution,refinement=null}={}){
 const pairs=reconstructPairedFitted(g,material,{identity,position,assembled,fullResolution,refinement});
 if(pairs.length!==1)return null;
 const pair=pairs[0],sectionStarts=new Set(pair.charts.map(c=>c.part.start));
 const original=buildGroup(id,g.p,weave,{upper:()=>false,identity:{bottom:identity,top:identity},material:{bottom:material,top:material}});
 if(!original)return null;
 const remaining=original.articles.filter(a=>!sectionStarts.has(a.first)).map(a=>ringSection(g,a,material,identity,position)??a);
 const pieces=[...pair.pieces,...remaining],attached=[],bindings=new Map(),removed=new Set(),trimSeams=[],trimEvidence=[];
 for(const [side,ch] of pair.charts.entries()){
   const part=ch.part,m=pair.pieces[side].m,trimSites=new Set();
   for(const [k,site] of part.s.sites.entries()){
     const i=site-part.i;
     if(!Number.isInteger(i))throw RangeError('Unrecognized authored fitted site address');
     if(i<0||i>=(ch.sourceCount??ch.p.length)){trimSites.add(k);continue;}
     const row=pair.dense[side].bindings.get(i),native=part.start+k;
     if(!row){removed.add(native);continue;}
     bindings.set(native,{point:{id:m.id,binding:{f:row.f.slice(),w:row.weights.slice(),samples:[materialSample(row)]}},mesh:m,side,vertex:i});
   }
   if(trimSites.size){
     // A second authored chart sharing a native sampling section is a
     // real material layer. Recover its actual topology instead of
     // inheriting the old dominant-weight sparse proxy triangles.
     const bounds=g.parts.filter(p=>p.start===part.start&&p!==part);
     const accounted=new Set();
     for(const other of bounds){
       const sites=[...trimSites].filter(k=>part.s.sites[k]>=other.i&&part.s.sites[k]<other.i+other.count);
       if(!sites.length)continue;
       const section=authoredRingSection(other,{first:part.start,n:sites.length,slot:'bottom',id:identity+'/attached/'+part.start+'/'+other.i},material,identity,position,sites.length,{preserveCrossSection:true,fullResolution:fullFold});
       if(!section)throw RangeError('Unresolved authored attached material topology');
       pieces.push(section);attached.push(section);
       for(const k of sites){
         accounted.add(k);const vertex=part.s.sites[k]-other.i,row=section.ring.dense.bindings.get(vertex);
         if(!row)throw RangeError('Unbound authored attached material site');
         bindings.set(part.start+k,{point:{id:section.m.id,binding:{f:row.f.slice(),w:row.weights.slice(),samples:[materialSample(row)]}},mesh:section.m,side:null,vertex,section});
       }
       const seam=referenceDenseBoundaryAttachment(section,{m,chart:ch,pattern:pair.sewn.panels[side].pattern,dense:pair.dense[side]});
       trimSeams.push(...seam.links);section.supportParent=m.id;section.exteriorLayer=seam.outside;
       trimEvidence.push({section:part.start,trimSites:sites.length,faces:section.m.faces.length,physicalNodes:section.m.p.length,seam:seam.evidence,sourceFaces:section.ring.pattern.faces.length});
     }
     if(accounted.size!==trimSites.size)throw RangeError('Unresolved authored attached material sites');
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
   const extra=attached.find(a=>a.ring.part===part);
   if(extra){const row=extra.ring.dense.bindings.get(v-part.begin);return row?{id:extra.m.id,binding:{f:row.f.slice(),w:row.weights.slice(),samples:[materialSample(row)]}}:null;}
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
     const side=pair.charts.findIndex(c=>c.it===it&&c.first===first&&(c.sourceCount??c.p.length)===n);
     const section=[...remaining,...attached].find(a=>a.ring?.part.mesh.it===it&&a.ring.part.begin===first&&a.ring.part.count===n);
     const chart=side>=0?pair.charts[side]:null;
     const faces=side>=0?pair.sewn.panels[side].pattern.faces:section?section.ring.pattern.faces:null;
     if(chart?.refinement){q.refined??=[];for(const row of chart.refinement.newSites){
       if(chart.renderSites.get(row.i)==null){const address=q.reference.length-first;q.reference.push(chart.refinement.positions[row.i].clone());chart.renderSites.set(row.i,address);chart.renderSource.set(address,row.i);}
       q.refined.push({i:first+chart.renderSites.get(row.i),edge:row.edge.map(i=>first+i),t:row.t,reference:chart.p[row.i]});
     }}
     if(faces){for(const f of faces)q.faces.push(...f.map(i=>first+(chart?.renderSites?.get(i)??i)));q.labels.push([label,faces.length,n]);}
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
     for(const [side,ch] of pair.charts.entries())if(ch.it===r.it)pair.dense[side].draw(positions?.get(pair.pieces[side].m)??pair.pieces[side].m.p,(i,q)=>{const k=ch.first+(ch.renderSites?.get(i)??i);p[k].copy(q);written.add(k);});
     for(const a of [...remaining,...attached])if(a.ring?.part.mesh.it===r.it)a.ring.dense.draw(positions?.get(a.m)??a.m.p,(i,q)=>{const k=a.ring.part.begin+i;p[k].copy(q);written.add(k);});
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
   for(const [side,ch] of pair.charts.entries())if(ch.it===it&&(ch.renderSource?ch.renderSource.has(i-ch.first):i>=ch.first&&i<ch.first+(ch.sourceCount??ch.p.length))){
     const row=pair.dense[side].bindings.get(ch.renderSource?.get(i-ch.first)??i-ch.first);
     if(!row)throw RangeError('Removed inner material has no contact address');
     return virtual(pair.pieces[side].m,row,direction);
   }
   for(const a of [...remaining,...attached])if(a.ring?.part.mesh.it===it&&i>=a.ring.part.begin&&i<a.ring.part.begin+a.ring.part.count)return virtual(a.m,a.ring.dense.bindings.get(i-a.ring.part.begin),direction);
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
   for(const [side,ch] of pair.charts.entries())if(ch.it===it&&(ch.renderSource?ch.renderSource.has(i-ch.first):i>=ch.first&&i<ch.first+(ch.sourceCount??ch.p.length))){const row=pair.dense[side].bindings.get(ch.renderSource?.get(i-ch.first)??i-ch.first);if(!row)throw RangeError('Removed inner material has no contact address');return rowValue(pair.pieces[side].m,row,override);}
   for(const a of [...remaining,...attached])if(a.ring?.part.mesh.it===it&&i>=a.ring.part.begin&&i<a.ring.part.begin+a.ring.part.count)return rowValue(a.m,a.ring.dense.bindings.get(i-a.ring.part.begin),override);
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
       const source=q.it.fitOriginalSource??q.it.source;
       surface=r.contact={id:id+'/dense/'+q.it.id,it:q.it,material,p:used.map(()=>V()),prev:used.map(()=>V()),reference:used.map(i=>r.refined?.find(q=>q.i===i)?.reference.clone()??V().fromArray(source,3*i)),faces,used,gradient:(i,n)=>gradient(q.it,i,n)};
     }
     for(const [k,i] of surface.used.entries()){surface.p[k].copy(q.p[i]);surface.prev[k].copy(old.p[i]);}
     return surface;
   });
 }
 return {id,g,pair,pieces,meshes,seams,assembledInput:assembled,bindings,removed,remaining,attached,evidence,nativePosition,original,recipes,denseOutput,contactSurfaces,gradient,densePoint,projectDenseNode,activateContactRows};
}

// Initial cloth placement transports attached material from its actual
// sewn reference addresses. The scalar weighted graph Laplacian gives
// the unique minimum-displacement-gradient extension of measured
// boundary translations. No body target or persistent anchor is stored.
export function transportAttachedMaterial(m,known){
 const adjacency=m.p.map(()=>new Map());
 for(const f of m.faces)for(let i=0;i<3;i++){
   const a=f[i],b=f[(i+1)%3],distance=m.referenceP[a].distanceTo(m.referenceP[b]);
   if(distance>0&&Number.isFinite(distance)){adjacency[a].set(b,1/distance);adjacency[b].set(a,1/distance);}
 }
 const component=new Set(known.keys()),queue=[...component];
 for(let i=0;i<queue.length;i++)for(const j of adjacency[queue[i]].keys())if(!component.has(j)){component.add(j);queue.push(j);}
 const free=[...component].filter(i=>!known.has(i)),at=new Map(free.map((i,j)=>[i,j])),n=free.length;
 const L=Array.from({length:n},()=>new Float64Array(n)),rhs=free.map(()=>V());
 for(const [j,i] of free.entries())for(const [k,w] of adjacency[i]){
   L[j][j]+=w;if(known.has(k))rhs[j].addScaledVector(known.get(k),w);else L[j][at.get(k)]-=w;
 }
 // Cholesky of the positive Dirichlet energy, with actual nonnegative
 // edge metric only. A disconnected unaddressed component is untouched.
 for(let i=0;i<n;i++)for(let j=0;j<=i;j++){
   let q=L[i][j];for(let k=0;k<j;k++)q-=L[i][k]*L[j][k];
   if(i===j){if(!(q>0))throw RangeError('Singular attached material placement');L[i][j]=Math.sqrt(q);}
   else L[i][j]=q/L[j][j];
 }
 for(let i=0;i<n;i++){for(let j=0;j<i;j++)rhs[i].addScaledVector(rhs[j],-L[i][j]);rhs[i].divideScalar(L[i][i]);}
 for(let i=n-1;i>=0;i--){for(let j=i+1;j<n;j++)rhs[i].addScaledVector(rhs[j],-L[j][i]);rhs[i].divideScalar(L[i][i]);}
 const moves=new Map(known);for(const [j,i] of free.entries())moves.set(i,rhs[j]);
 let maxM=0;
 for(const [i,v] of moves){m.p[i].add(v);m.prev[i].add(v);maxM=Math.max(maxM,v.length());}
 return {nodes:moves.size,boundary:known.size,maxM};
}
// Place real open lower material rows around their actual corresponding
// limbs, then the independent closed waist around the combined support.
// This is initial unilateral contact only, not a permanent correspondence.
export function supportFittedConstruction(result,sim,supportRing,dt,body=null){
 const {pair,remaining}=result,items=new Set(result.recipes.keys()),unit=.0024;
 const before=new Map(result.meshes.map(m=>[m.id,m.p.map(p=>p.clone())]));
 const surface=[[],[]],wholeBody=[],bodySides=new Map();let offset=0;
 for(const [it,n] of sim.fabric.base){
   let first=0;
   for(const [label,,count] of it.labels??[]){
     const side=/^(?:Skin|Covered|Pelvic foundation|Foot contour)\.([LR])(?: upper)?$/.exec(label);
     if(side||/^(Midriff|Torso foundation)$/.test(label))for(let i=first;i<first+count;i++){const k=12*(offset+i),B=sim.fabric.B,p=[B[k],B[k+1],B[k+2]];wholeBody.push(V(...p).multiplyScalar(unit));if(side){const s=side[1]==='L'?0:1;surface[s].push(p);const local=body?.global.get(offset+i);if(local!=null)bodySides.set(local,s);}}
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
 const layer=[],ordered=[];
 const foldClearance=pair.pieces.map((piece,side)=>{
   const rows=(result.attached??[]).filter(a=>a.supportParent===piece.m.id&&!a.exteriorLayer),extents=[];
   for(const a of rows){
     const {p,rows,columns,stride}=a.ring,base=p.slice(0,columns),center=meanVectors(base);
     let depth=0,outer=0,lo=Infinity,hi=-Infinity;
     for(let r=0;r<rows;r++){
       const radial=[];for(let c=0;c<columns;c++){const q=p[r*stride+c],n=base[c].clone().sub(center);n.y=0;n.normalize();radial.push(q.clone().sub(base[c]).dot(n));lo=Math.min(lo,q.y);hi=Math.max(hi,q.y);}
       radial.sort((a,b)=>a-b);const n=radial.length,d=n%2?radial[(n-1)/2]:(radial[n/2-1]+radial[n/2])/2;depth=Math.max(depth,-d);outer=Math.max(outer,d);
     }
     extents.push({lo,hi,depth:depth+a.m.material.thickness*.5,outer:outer+a.m.material.thickness*.5});
   }return extents;
 });
 const embedded=result.assembledInput?{positions:result.assembledInput,conflicts:0,branchRows:1}:embedPairedSewnCharts(pair,dense,association.map(i=>surface[i-1].map(p=>V(...p).multiplyScalar(unit))),wholeBody,body,pair.pieces[0].m.material.thickness,(side,y,row)=>foldClearance[side].reduce((v,r)=>Math.max(v,row===0||y>=r.lo&&y<=r.hi?r.depth:0),0),(side,y,row)=>foldClearance[side].reduce((v,r)=>Math.max(v,row===0?r.outer:0),0),new Map([...bodySides].map(([i,s])=>[i,association.indexOf(s+1)])));
 result.assembled=embedded.positions;result.assemblyFrame=embedded.materialFrame;result.assemblyEvidence={rows:embedded.gapAudit,conflicts:embedded.conflicts,refined:embedded.refined,seamAudit:embedded.seamAudit,transitionMetrics:embedded.transitionMetrics,angleEvidence:embedded.angleEvidence};
 const direct=pair.sewn.panels.map((panel,i)=>({id:pair.pieces[i].m.id,material:pair.pieces[i].m.material,p:embedded.positions[i],prev:embedded.positions[i],faces:panel.pattern.faces}));
 const directSelf=sim.pairedFittedObserver?staticSelfIntersections(direct):null;
 if(directSelf)directSelf.properPairs=directSelf.properPairs.map(q=>{const a=pair.pieces.findIndex(p=>p.m.id===q.a),b=pair.pieces.findIndex(p=>p.m.id===q.b);return {a,b,f:q.f.map(i=>pair.sewn.panels[a].pattern.uv[i]),g:q.g.map(i=>pair.sewn.panels[b].pattern.uv[i])};});
 // Isolated geometric proof: bind the visible material addresses to
 // the physically assembled chart, retaining every source triangle.
 // Full seam sample and physical adaptive remesh migration remains
 // required before this candidate can own a dynamic article.
 for(let side=0;side<2;side++)pair.dense[side]=bindSewnChart(pair.sewn.panels[side],embedded.positions[side],pair.coarse[side]);


 function supportLayer(a,list,side){
   const m=a.m,{physicalRows,physicalColumns}=a.ring.coarse,p=Float64Array.from(m.p.flatMap(v=>v.clone().divideScalar(unit).toArray())),rest=Float64Array.from(m.referenceP.flatMap(v=>v.clone().divideScalar(unit).toArray())),velocity=new Float64Array(p.length);
   supportRing({...world,list},p,velocity,rest,(r,c)=>3*(r*physicalColumns+c),physicalRows,physicalColumns,0,m.material.thickness/unit,true,side);
   let maxM=0;for(let i=0;i<m.p.length;i++){const q=V().fromArray(p,3*i).multiplyScalar(unit);maxM=Math.max(maxM,q.distanceTo(m.p[i]));m.p[i].copy(q);m.prev[i].copy(q);}
   const samples=[];a.ring.dense.draw(m.p,(i,q)=>samples.push(...q.clone().divideScalar(unit).toArray()));
   ordered.push({id:m.id,exterior:a.exteriorLayer,maxM});
   return {...a.ring.part.mesh.it,garmentSupport:Float64Array.from(samples)};
 }
 for(const [side,ch] of pair.charts.entries()){
   const piece=pair.pieces[side],m=piece.m,p=embedded.positions[side],support=[];
   for(const [i,k] of pair.coarse[side].sites.entries()){m.p[i].copy(p[k]);m.prev[i].copy(p[k]);}
   const samples=Array.from({length:(ch.sourceCount??ch.p.length)*3},()=>0);pair.dense[side].draw(m.p,(i,q)=>q.clone().divideScalar(unit).toArray(samples,3*(ch.renderSites?.get(i)??i)));
   const main={...ch.it,garmentSupport:Float64Array.from(samples)};
   layer.push(main);
 }
 for(const a of remaining)if(a.ring){
   const m=a.m,{physicalRows,physicalColumns}=a.ring.coarse,p=Float64Array.from(m.p.flatMap(v=>v.clone().divideScalar(unit).toArray())),rest=Float64Array.from(m.referenceP.flatMap(v=>v.clone().divideScalar(unit).toArray())),velocity=new Float64Array(p.length);
   supportRing({...world,list:[...world.list,...layer]},p,velocity,rest,(r,c)=>3*(r*physicalColumns+c),physicalRows,physicalColumns,0,m.material.thickness/unit,true);
   for(let i=0;i<m.p.length;i++){m.p[i].fromArray(p,3*i).multiplyScalar(unit);m.prev[i].copy(m.p[i]);}
 }
 const byId=new Map(result.meshes.map(m=>[m.id,m])),transport=[];
 for(const a of result.attached??[]){
   const m=a.m,{physicalRows,physicalColumns}=a.ring.coarse;
   if(sim.pairedFittedObserver){
     const {p,rows,columns,stride}=a.ring,base=p.slice(0,columns),center=base.reduce((q,v)=>q.add(v),V()).divideScalar(base.length),summary=[];
     for(let r=0;r<rows;r++){const radial=[],axial=[],tangent=[];for(let c=0;c<columns;c++){const n=base[c].clone().sub(center);n.y=0;n.normalize();const v=p[r*stride+c].clone().sub(base[c]);radial.push(v.dot(n));axial.push(v.y);tangent.push(v.dot(V(-n.z,0,n.x)));}
       const stats=a=>({min:Math.min(...a),mean:a.reduce((x,y)=>x+y,0)/a.length,max:Math.max(...a)});summary.push({r,radial:stats(radial),axial:stats(axial),tangent:stats(tangent)});
     }sim.pairedFittedObserver({phase:"foldCrossSection",id:m.id,summary});
   }
   let moved=0,maxM=0;
   const seam=result.seams.filter(h=>h.boundaryJoin&&h.a.id===m.id&&h.a.binding.f.length===1),targets=new Map();
   for(const h of seam)targets.set(h.a.binding.f[0]%physicalColumns,materialAttachmentPoint(h.b.binding,byId.get(h.b.id).p));
   if(targets.size===physicalColumns){
     const {p,rows,columns,stride}=a.ring,sourceRow=Math.floor(seam[0].a.binding.f[0]/physicalColumns)===0?0:rows-1,source=p.slice(sourceRow*stride,sourceRow*stride+columns),sourceCenter=meanVectors(source),center=meanVectors([...targets.values()]);
     const median=vs=>{vs.sort((a,b)=>a-b);const n=vs.length;return n%2?vs[(n-1)/2]:(vs[n/2-1]+vs[n/2])/2;};
     const profile=Array.from({length:rows},(_,r)=>{const radial=[],axial=[];for(let c=0;c<columns;c++){const n=source[c].clone().sub(sourceCenter);n.y=0;n.normalize();const d=p[r*stride+c].clone().sub(source[c]);radial.push(d.dot(n));axial.push(d.y);}return {radial:median(radial),axial:median(axial)};});
     for(let r=0;r<physicalRows;r++)for(let c=0;c<physicalColumns;c++){
       const k=r*physicalColumns+c,row=Math.round(r*(rows-1)/(physicalRows-1)),q=targets.get(c),n=q.clone().sub(center);n.y=0;n.normalize();
       const next=q.clone().addScaledVector(n,profile[row].radial);next.y+=profile[row].axial;
       maxM=Math.max(maxM,next.distanceTo(m.p[k]));m.p[k].copy(next);m.prev[k].copy(next);moved++;
     }
   }
   transport.push({id:m.id,nodes:moved,maxM});
 }
 return {association,rows:pair.sewn.split+1,ordered,transport,embedding:{conflicts:embedded.conflicts,branchRows:embedded.branchRows,diagnostics:embedded.diagnostics,gapAudit:embedded.gapAudit,directSelf}};
}

// During a new garment's nonphysical placement only, exact attached
// zero-slack boundary points must move with their sewn cloth addresses.
// Subsequent physical steps use actual elastic seams and never this map.
export function alignAttachedMaterial(result,before=null){
 const supported=new Set([...result.pair.pieces,...result.remaining].map(a=>a.m.id)),transport=[];
 const byId=new Map(result.meshes.map(m=>[m.id,m]));
 const blend=(address,positions)=>materialAttachmentPoint(address.binding,positions);
 for(const m of result.meshes)if(!supported.has(m.id)){
   const known=new Map(),ambiguous=new Set();
   for(const h of result.seams)for(const [a,b] of [[h.a,h.b],[h.b,h.a]]){
     if(a.id!==m.id||!supported.has(b.id)||a.binding.f.length!==1||a.binding.w[0]!==1||h.slack!==0)continue;
     const i=a.binding.f[0],d=blend(b,byId.get(b.id).p);
     if(before)d.sub(blend(b,before.get(b.id)));else d.sub(m.p[i]);
     if(known.has(i)&&!known.get(i).equals(d)){known.delete(i);ambiguous.add(i);}
     else if(!ambiguous.has(i))known.set(i,d);
   }
   if(known.size)transport.push({id:m.id,...transportAttachedMaterial(m,known),ambiguous:ambiguous.size});
 }
 return transport;
}
