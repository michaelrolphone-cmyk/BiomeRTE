// Offline benchmark only. Existing generalized sewn chart contraction and
// barycentric binding, no production policy or new solver.
import {Vector3} from 'three';
import {coarsenSewnChart,bindSewnChart} from './wardrobe_textiles.js';
import {PRESETS} from './textile_presets.js';
import {assemblePattern} from './sewn-pattern.js';
import {mass} from './textile_mesh.js';
export function reduceDraft(draft,material,ratio,extraProtected=new Map()){
 if(!(ratio>0&&ratio<=1))throw RangeError('Invalid experiment ratio');
 const protectedByPanel=new Map();
 for(const s of draft.seams)for(const [id,indices] of [s.a,s.b]){
   const set=protectedByPanel.get(id)??new Set();indices.forEach(i=>set.add(i));protectedByPanel.set(id,set);
 }
 const charts=new Map(),start=performance.now();
 const panels=draft.panels.map(p=>{
   const panel={pattern:{faces:p.faces,uv:p.uv},used:new Set(p.faces.flat())};
   const ref=p.uv.map(([x,y])=>new Vector3(x,y,0)),assembled=p.p.map(q=>new Vector3(...q));
   const layer=PRESETS[p.material]??material,protectedSource=[...new Set([...(protectedByPanel.get(p.id)??[]),...(extraProtected.get(p.id)??[])])];
   const coarse=coarsenSewnChart(panel,ref,Math.ceil(panel.used.size*ratio),layer.thickness,{assembled,protectedSource});
   for(const i of protectedSource)if(coarse.sites[coarse.sourceMap[i]]!==i)throw RangeError('Physical seam address removed');
   const binding=bindSewnChart(panel,assembled,coarse);
   charts.set(p.id,{p,coarse,binding});
   return {...p,p:coarse.sites.map(i=>p.p[i]),uv:coarse.uv,faces:coarse.faces};
 });
 const seams=draft.seams.map(s=>({...s,a:[s.a[0],s.a[1].map(i=>charts.get(s.a[0]).coarse.sourceMap[i])],b:[s.b[0],s.b[1].map(i=>charts.get(s.b[0]).coarse.sourceMap[i])]}));
 return {draft:{...draft,panels,seams},charts,prepareMs:performance.now()-start};
}
function chartNodes(mesh,panels){
 const maps=new Map(),uvs=new Map(panels.map(p=>[p.id,new Map(p.uv.map((q,i)=>[q,i]))]));
 for(const face of mesh.faces){
   const chart=mesh.faceCharts.get(face),panel=chart.panel,m=maps.get(panel)??new Map(),u=uvs.get(panel);
   for(let j=0;j<3;j++){const i=u.get(chart.uv[j]);if(i==null)throw RangeError('Unbound unique chart address');m.set(i,face[j]);}
   maps.set(panel,m);
 }
 return maps;
}
export function denseBinding(origin,reduced,mesh,material){
 const dense=assemblePattern(origin,mesh.id,material),coarseNodes=chartNodes(mesh,reduced.draft.panels),denseNodes=chartNodes(dense,origin.panels);
 const seamDelta=Math.max(...mesh.joins.flatMap((j,i)=>j.lengths.map((v,k)=>Math.abs(v-dense.joins[i].lengths[k]))));
 if(seamDelta>1e-12)throw RangeError('Sewn metric altered');
 const mass0=mass(dense),mass1=mass(mesh),initial=dense.p.map(q=>q.clone());
 const update=()=>{
   let disagreement=0;
   for(const field of ['p','prev']){
     const touched=new Set();
     for(const [id,{binding,coarse}] of reduced.charts){
       const a=coarseNodes.get(id),b=denseNodes.get(id),points=coarse.sites.map((_,i)=>mesh[field][a.get(i)]);
       binding.draw(points,(i,q)=>{
         const k=b.get(i);
         if(touched.has(k))disagreement=Math.max(disagreement,q.distanceTo(dense[field][k]));
         else dense[field][k].copy(q);
         touched.add(k);
       });
     }
     if(touched.size!==dense.p.length||disagreement>1e-10)throw RangeError('Dense sewn binding lost exact welded continuity');
   }
   return {maxInitialDisplacementM:Math.max(...dense.p.map((q,i)=>q.distanceTo(initial[i]))),sharedJoinErrorM:disagreement};
 };
 function protect(witnesses,extra){
   const affected=new Set();
   for(const w of witnesses){
     if(w.a===mesh)for(const i of w.aIds)affected.add(i);
     if(w.b===mesh)for(const i of w.bIds)affected.add(i);
     for(const [owner,ids] of [[w.a,w.aIds],[w.b,w.bIds]])if(owner===dense){
       const support=new Set(ids);
       for(const [id,{binding}] of reduced.charts){
         const a=coarseNodes.get(id),b=denseNodes.get(id);
         for(const [i,record] of binding.bindings)if(support.has(b.get(i)))for(const v of record.f)affected.add(a.get(v));
       }
     }
   }
   // Mark all original material addresses represented by any touched
   // coarse interpolation support. Refine contact itself, not the entire
   // garment, with exact source addresses. Do not weaken contact margin.
   let added=0;
   for(const [id,{binding}] of reduced.charts){
     const map=coarseNodes.get(id),set=extra.get(id)??new Set();
     for(const [i,record] of binding.bindings){
       if(record.f.some(v=>affected.has(map.get(v)))&&!set.has(i)){set.add(i);added++;}
     }
     if(set.size)extra.set(id,set);
   }
   return added;
 }
 function supportAt(id){
   for(const [panel,{binding}] of reduced.charts){
     const d=denseNodes.get(panel),a=coarseNodes.get(panel);
     for(const [i,r] of binding.bindings)if(d.get(i)===id)return r.f.map((v,k)=>[a.get(v),r.weights[k]]);
   }
   throw RangeError('No native material address for dense vertex');
 }
 const exact=update();
 return {dense,update,protect,supportAt,evidence:{prepareMs:reduced.prepareMs,originalFaces:dense.faces.length,solverFaces:mesh.faces.length,originalNodes:dense.p.length,solverNodes:mesh.p.length,mass0,mass1,massErrorKg:Math.abs(mass1-mass0),seamDelta,...exact}};
}
