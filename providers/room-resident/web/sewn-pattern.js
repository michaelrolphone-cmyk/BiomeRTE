// A permanent stitch is a shared degree of freedom. Keep the two cut
// coordinates at that vertex independent. The two sides contribute mass
// and stress through their own material gradients. Never average two rest
// metrics or infer a seam from spatial proximity.
import {Vector3} from 'three';
import {PRESETS} from './textile_presets.js';
import {edge,edgesOf} from './textile_mesh.js';

export function assemblePattern({panels,seams},id,material){
  const cuts=new Map(),positions=[],parent=[];
  for(const panel of panels){
    if(cuts.has(panel.id)||!panel.p.length||panel.uv.length!==panel.p.length)
      throw RangeError('Invalid pattern '+panel.id);
    cuts.set(panel.id,{panel,offset:positions.length,edges:edgesOf(panel.faces)});
    for(const p of panel.p){
      if(p.length!==3||!p.every(Number.isFinite))throw RangeError('Invalid placement');
      parent.push(positions.length);
      positions.push(new Vector3(...p));
    }
  }
  const root=i=>{
    while(i!==parent[i]){parent[i]=parent[parent[i]];i=parent[i];}
    return i;
  };
  const node=(cut,i)=>{
    if(!Number.isInteger(i)||!cut?.panel.p[i])throw RangeError('Invalid seam address');
    return cut.offset+i;
  };
  const joins=[];
  for(const {name,a:[aid,A],b:[bid,B],slack=0,boundaryJoin=true,foldAngle} of seams){
    const a=cuts.get(aid),b=cuts.get(bid);
    if(A.length<2||A.length!==B.length||!Number.isFinite(slack)||slack<0)
      throw RangeError('Unmatched seam '+name);
    const permanent=boundaryJoin&&slack===0;
    const length=(cut,path)=>path.reduce((s,i,j)=>{
      node(cut,i);
      if(!j)return s;
      const k=path[j-1],e=cut.edges.get(edge(i,k));
      if(!e||permanent&&e.faces.length!==1)throw RangeError('Invalid stitch path '+name);
      const [u,v]=cut.panel.uv[i],[x,y]=cut.panel.uv[k];
      return s+Math.hypot(u-x,v-y);
    },0);
    const lengths=[length(a,A),length(b,B)];
    const marks=A.map((i,j)=>{
      const x=node(a,i),y=node(b,B[j]);
      if(permanent){
        if(positions[x].distanceTo(positions[y])>1e-8)throw RangeError('Disjoint seam '+name);
        parent[root(y)]=root(x);
      }
      return [x,y];
    });
    joins.push({name,foldAngle,permanent,slack,lengths,marks});
  }
  const p=[],uv=[],faces=[],faceCharts=new Map(),assigned=new Map(),ranges=[];
  const index=positions.map((q,i)=>{
    const r=root(i);
    if(!assigned.has(r)){assigned.set(r,p.length);p.push(positions[r]);}
    return assigned.get(r);
  });
  for(const {panel,offset} of cuts.values()){
    const start=faces.length,layer=PRESETS[panel.material]??material;
    for(const tri of panel.faces){
      const f=tri.map(i=>index[offset+i]),coords=tri.map(i=>panel.uv[i]);
      if(new Set(f).size!==3||f.some(i=>i==null)||!coords.every(q=>q?.length===2&&q.every(Number.isFinite)))
        throw RangeError('Collapsed sewn face in '+panel.id);
      for(let j=0;j<3;j++)uv[f[j]]??=coords[j];
      faceCharts.set(f,{uv:coords,material:layer,panel:panel.id});
      faces.push(f);
    }
    ranges.push({panel:panel.id,start,count:faces.length-start});
  }
  for(const e of edgesOf(faces).values())if(e.faces.length>2)throw RangeError('Non-manifold join '+id);
  const links=[],stitches=new Set(),creases=new Map(),point=i=>({id,binding:{f:[i],w:[1]}});
  for(const join of joins){
    join.marks=join.marks.map(pair=>pair.map(i=>index[i]));
    if(join.permanent){
      if(join.foldAngle!=null)for(let i=1;i<join.marks.length;i++)
        creases.set(edge(join.marks[i-1][0],join.marks[i][0]),join.foldAngle);
      continue;
    }
    for(const [a,b] of join.marks){
      const k=edge(a,b)+':'+join.slack;
      if(stitches.has(k))continue;
      stitches.add(k);
      links.push({a:point(a),b:point(b),slack:join.slack,boundaryJoin:false});
    }
  }
  return {id,root:id,form:'garment',revision:0,material,p,prev:p.map(q=>q.clone()),
    uv,faces,faceCharts,creases,ranges,joins,links,contactNodes:{},integration:{shell:'coupled-implicit'}};
}
