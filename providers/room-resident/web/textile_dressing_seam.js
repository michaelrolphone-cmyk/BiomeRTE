// Initial dressing proposals from a genuine continuous material seam.
// A physically sub-thickness fractional knot should follow the current
// common arc between real neighboring control sites, not form an
// independent numerical zigzag. No source metric or attachment is removed;
// this is a candidate actual geometry correction, never a body constraint.
export function seamArcDressingCandidates(pair,meshes,thickness,links=[]){
 const arcs=pair.sewn.panels.map(p=>p.crotch),count=arcs[0].ids.length;
 if(count<3||arcs[1].ids.length!==count||arcs[0].t.some((t,i)=>t!==arcs[1].t[i]))return [];
 const offsets=new Map();let n=0;for(const m of meshes){offsets.set(m,n);n+=m.p.length;}
 const maps=pair.coarse.map(c=>new Map(c.sites.map((i,j)=>[i,j])));
 const mm=pair.pieces.map(p=>p.m),ids=arcs.map((a,side)=>a.ids.map(i=>maps[side].get(i)));
 if(ids.some(a=>a.some(i=>i==null)))return [];
 const distance=[0];
 for(let i=1;i<count;i++)distance.push(distance.at(-1)+mm.reduce((sum,m,side)=>sum+m.referenceP[ids[side][i]].distanceTo(m.referenceP[ids[side][i-1]]),0)/2);
 const controls=[0];
 for(let i=1;i<count-1;i++)if(distance[i]-distance[controls.at(-1)]>=thickness)controls.push(i);
 if(controls.length>1&&distance.at(-1)-distance[controls.at(-1)]<thickness)controls.pop();
 controls.push(count-1);
 const candidates=[];
 const bonded=new Set();
 for(const link of links)for(const e of [link.a,link.b])if(e&&offsets.has(e.m))for(const i of e.f??[])bonded.add(offsets.get(e.m)+i);
 const seamSites=new Set(ids.flatMap((a,side)=>a.map(i=>offsets.get(mm[side])+i)));
 // Extend seam repair into its actual incident material fan. This
 // retains the shared arc displacement but allows interior fabric to
 // move with it rather than concentrating shear at the adjacent face.
 // All sewn/attachment sites are left to the exact joined controls.
 const withFan=c=>{
   const direction=c.direction.slice();let moved=0;
   for(const m of mm){
     const o=offsets.get(m),adj=new Map();
     for(const f of m.faces)for(let k=0;k<3;k++){
       const i=f[k],j=f[(k+1)%3];if(!adj.has(i))adj.set(i,new Set());if(!adj.has(j))adj.set(j,new Set());adj.get(i).add(j);adj.get(j).add(i);
     }
     for(const [i,near] of adj){
       if(seamSites.has(o+i)||bonded.has(o+i))continue;
       let inv=0,affected=false;const d=[0,0,0];
       for(const j of near){
         const len=m.referenceP[i].distanceTo(m.referenceP[j]);if(!(len>0))continue;
         const w=1/len;inv+=w;const a=3*(o+j);if(c.direction[a]||c.direction[a+1]||c.direction[a+2])affected=true;
         for(let k=0;k<3;k++)d[k]+=w*c.direction[a+k];
       }
       if(affected&&inv>0){for(let k=0;k<3;k++)direction[3*(o+i)+k]=d[k]/inv;moved++;}
     }
   }
   return {...c,direction,fanNodes:moved};
 };
 for(let k=0;k<controls.length-1;k++){
   const a=controls[k],b=controls[k+1],span=distance[b]-distance[a];
   if(!(span>0))continue;
   for(let i=a+1;i<b;i++){
     // Both sides are genuinely welded at the same material parameter.
     if(!mm[0].p[ids[0][i]].equals(mm[1].p[ids[1][i]])||!mm[0].p[ids[0][a]].equals(mm[1].p[ids[1][a]])||!mm[0].p[ids[0][b]].equals(mm[1].p[ids[1][b]]))continue;
     const t=(distance[i]-distance[a])/span,target=mm[0].p[ids[0][a]].clone().lerp(mm[0].p[ids[0][b]],t),
       delta=target.clone().sub(mm[0].p[ids[0][i]]),direction=new Float64Array(3*n);
     if(!delta.lengthSq())continue;
     for(let side=0;side<2;side++)delta.toArray(direction,3*(offsets.get(mm[side])+ids[side][i]));
     candidates.push({direction,knot:i,controls:[a,b],materialSpanM:span,moveM:delta.length(),t});
   }
 }
 // Restore exact parent-edge affine geometry for fractional refinement
 // sites. A source split has no invented rest metric: at its material
 // parameter it should share the original edge deformation. A matched
 // seam knot gets one joint target across both physical sides.
 const affine=[];
 for(let i=0;i<count;i++){
   const targets=[];
   for(let side=0;side<2;side++){
     const split=pair.charts?.[side]?.refinement?.newSites?.find(q=>q.i===arcs[side].ids[i]);
     if(!split)continue;
     const a=maps[side].get(split.edge[0]),b=maps[side].get(split.edge[1]);
     if(a==null||b==null)continue;
     targets.push(mm[side].p[a].clone().lerp(mm[side].p[b],split.t));
   }
   if(!targets.length||!mm[0].p[ids[0][i]].equals(mm[1].p[ids[1][i]]))continue;
   const target=targets.reduce((a,x)=>a.add(x),targets[0].clone().multiplyScalar(0)).multiplyScalar(1/targets.length),
     delta=target.sub(mm[0].p[ids[0][i]]),direction=new Float64Array(3*n);
   if(!delta.lengthSq())continue;
   for(let side=0;side<2;side++)delta.toArray(direction,3*(offsets.get(mm[side])+ids[side][i]));
   affine.push({direction,knot:i,controls:[],materialSpanM:0,moveM:delta.length(),parentAffine:true});
 }
 if(affine.length>1){
   const direction=new Float64Array(3*n);for(const c of affine)for(let i=0;i<direction.length;i++)direction[i]+=c.direction[i];
   affine.unshift({direction,knot:null,controls:[],materialSpanM:distance.at(-1),moveM:Math.max(...affine.map(c=>c.moveM)),parentAffine:true});
 }
 // Try coherent whole-arc correction, then its true local components.
 if(candidates.length>1){
   const direction=new Float64Array(3*n);for(const c of candidates)for(let i=0;i<direction.length;i++)direction[i]+=c.direction[i];
   candidates.unshift({direction,knot:null,controls,materialSpanM:distance.at(-1),moveM:Math.max(...candidates.map(c=>c.moveM))});
 }
 return [...affine.map(withFan).filter(c=>c.fanNodes),...affine,...candidates.map(withFan).filter(c=>c.fanNodes),...candidates];
}

// A physically underresolved triangle can carry very large shear/tensile
// strain when its short reference altitude is stretched. Repair its
// actual geometry through the authored edge's own intrinsic coordinates.
// This proposes a free material motion, not altering reference or mass.
export function intrinsicTriangleCandidates(meshes,thickness,links=[]){
 const offsets=new Map(),points=[];for(const m of meshes){offsets.set(m,points.length);points.push(...m.p);}
 const n=points.length,joined=Array.from({length:n},(_,i)=>i);
 const root=i=>{while(joined[i]!==i){joined[i]=joined[joined[i]];i=joined[i];}return i;};
 const single=e=>{if(!e||!offsets.has(e.m))return null;const f=e.f?.filter((i,j)=>e.w?.[j]===1);if(f?.length!==1||e.w.some(w=>w!==0&&w!==1)||e.samples?.some(row=>row.detail.some(x=>x!==0)||row.f.some((j,k)=>row.weights[k]!==0&&j!==f[0])))return null;return offsets.get(e.m)+f[0];};
 for(const {a,b,h} of links)if(h.boundaryJoin&&h.slack===0){
   const i=single(a),j=single(b);if(i!=null&&j!=null&&points[i].equals(points[j]))joined[root(j)]=root(i);
 }
 const members=new Map();for(let i=0;i<n;i++){const j=root(i),row=members.get(j)??[];row.push(i);members.set(j,row);}
 const candidates=[];
 for(const m of meshes)for(const f of m.faces){
   const r=m.referenceP,x=m.p;
   const edges=[[f[0],f[1],f[2]],[f[1],f[2],f[0]],[f[2],f[0],f[1]]].sort((a,b)=>r[b[0]].distanceToSquared(r[b[1]])-r[a[0]].distanceToSquared(r[a[1]]));
   const [a,b,c]=edges[0],u=r[b].clone().sub(r[a]),v=r[c].clone().sub(r[a]),len=u.lengthSq();
   if(!(len>0))continue;
   const t=u.dot(v)/len,height=v.clone().addScaledVector(u,-t).length();
   if(!(height>0&&height<thickness))continue;
   const e=x[b].clone().sub(x[a]),e2=e.lengthSq();if(!(e2>0))continue;
   const perpendicular=x[c].clone().sub(x[a]),along=perpendicular.dot(e)/e2;perpendicular.addScaledVector(e,-along);
   const h=perpendicular.length();if(!(h>0))continue;
   const target=x[a].clone().addScaledVector(e,t).addScaledVector(perpendicular,height/h),delta=target.sub(x[c]);
   if(!delta.lengthSq())continue;
   const ids=members.get(root(offsets.get(m)+c));
   // A candidate may not move another vertex of its own base edge via
   // a zero-slack joined identity; such a local chart is not independent.
   if(ids.includes(offsets.get(m)+a)||ids.includes(offsets.get(m)+b))continue;
   const entries=ids.flatMap(i=>delta.toArray().map((v,k)=>[3*i+k,v]));
   candidates.push({entries,knot:null,controls:[],materialSpanM:Math.sqrt(len),moveM:delta.length(),intrinsicTriangle:true,meshId:m.id,face:f.slice(),referenceAltitudeM:height,actualAltitudeM:h});
 }
 return candidates;
}
