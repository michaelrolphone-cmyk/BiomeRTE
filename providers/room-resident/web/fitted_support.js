// A passive fitted surface can move with the supporting skin. Solve for
// contact displacement first, then test its cost on the material graph.
// This is a proposal only. It never updates rest lengths or stores pins.
import {Vector3} from 'three';

export function contactField(graph,contacts,prior,passes){
  if(!contacts?.size)return null;
  const {neighbors,inv}=graph,field=prior.map(()=>null),order=[];
  let workRate=0;
  for(const [i,rows] of contacts){
    const v=new Vector3();let w=0;
    for(const r of rows){
      if(!(r.impulseNs>0))continue;
      v.addScaledVector(r.bodyTravel,r.impulseNs);w+=r.impulseNs;
      workRate+=r.impulseNs*Math.max(0,r.bodyTravel.dot(r.normal));
    }
    if(w>0){field[i]=v.divideScalar(w);order.push(i);}
  }
  if(!(workRate>0&&Number.isFinite(workRate)))return null;
  const anchors=order.length;
  // Extrapolate only through actual adjacent material. Reject an island
  // without a contact or with a fixed degree of freedom.
  function mean(i,v){
    let n=0;
    for(const j of neighbors[i])if(field[j]){v.add(field[j]);n++;}
    return v.divideScalar(n);
  }
  for(let k=0;k<order.length;k++)for(const i of neighbors[order[k]]){
    if(field[i])continue;
    field[i]=mean(i,new Vector3());order.push(i);
  }
  if(order.length!==prior.length||inv.some(w=>!(w>0)))return null;
  // Two relaxation sweeps per material pass smooth the free vertices.
  for(let pass=0;pass<2*passes;pass++)for(let k=anchors;k<order.length;k++){
    const i=order[k];mean(i,field[i].set(0,0,0));
  }
  return {positions:prior.map((p,i)=>p.clone().add(field[i])),anchors,workRate};
}

// Bound the entire projection, including any subsequent skin corrections.
// Each joule of incoming work is spent at most once. Only tensile or
// compressive increases are charged. No credit for released strain.
export function supportedWork(graph,prior,trial,incoming,h,workRate){
  const {inv,edges}=graph;
  const budget=new Float64Array(prior.length);
  let availableJ=0,kineticJ=0,strainJ=0,reachS=0;
  for(let i=0;i<prior.length;i++){
    const available=incoming[i].lengthSq()/(2*inv[i]);
    const motion=trial[i].distanceToSquared(prior[i])/(2*inv[i]*h*h);
    budget[i]=available-motion;availableJ+=available;kineticJ+=motion;
  }
  if(!(h>0&&kineticJ<=workRate/h))return null;
  const adj=prior.map(()=>[]);
  for(const e of edges.values()){
    const {a,b,materialLength:L}=e;
    const work=arr=>{
      const d=arr[a].distanceTo(arr[b])-L;
      const k=Math.max(Number.EPSILON,d<0?e.materialCompression:e.materialElastic);
      return .5*d*d*(k+.5*e.materialHardening*(d/L)**2);
    };
    const cost=Math.max(0,work(trial)-work(prior));
    budget[a]-=.5*cost;budget[b]-=.5*cost;strainJ+=cost;
    // One edge transit from the softer elastic modulus and nodal masses.
    const k=Math.min(e.materialElastic,e.materialCompression);
    const delay=1/Math.sqrt(k*(inv[a]+inv[b])*.5);
    if(delay>0&&delay<=h){adj[a].push([b,delay]);adj[b].push([a,delay]);}
  }
  if(!Number.isFinite(availableJ+kineticJ+strainJ)||kineticJ+strainJ>availableJ)return null;
  for(let i=0;i<budget.length;i++)if(budget[i]<0){
    const todo=[[i,0]],seen=new Set([i]);
    for(let k=0;k<todo.length&&budget[i]<0;k++){
      const [j,t]=todo[k];
      for(const [l,d] of adj[j]){
        if(t+d>h||seen.has(l))continue;
        seen.add(l);todo.push([l,t+d]);
        if(!(budget[l]>0))continue;
        const used=Math.min(budget[l],-budget[i]);
        budget[l]-=used;budget[i]+=used;reachS=Math.max(reachS,t+d);
        if(budget[i]>=0)break;
      }
    }
    if(budget[i]<0)return null;
  }
  return {availableJ,kineticJ,strainJ,reachS};
}

// A vertex-only contact can miss an edge crossing. Use the most separated
// axis of the two previously accepted triangles to keep the original side.
// The current full endpoint audit decides whether the correction worked.
export function restoreSeparation(m,face,prior,skin,index){
  const A=m.faces[face],B=skin.faces[index];
  const a=A.map(k=>prior[k]),b=B.map(k=>skin.prev[k]);
  const edge=(p,i)=>new Vector3().subVectors(p[(i+1)%3],p[i]);
  const ax=[0,1,2].map(k=>edge(a,k)),bx=[0,1,2].map(k=>edge(b,k));
  let gap=0,normal=null;
  function consider(v){
    if(!v.lengthSq())return;
    v.normalize();
    for(let flip=0;flip<2;flip++,v.negate()){
      const d=Math.min(...a.map(p=>p.dot(v)))-Math.max(...b.map(p=>p.dot(v)));
      if(d>gap){normal=v.clone();gap=d;}
    }
  }
  consider(new Vector3().crossVectors(ax[0],ax[1]));
  consider(new Vector3().crossVectors(bx[0],bx[1]));
  for(const x of ax)for(const y of bx)consider(new Vector3().crossVectors(x,y));
  if(!normal)return false;
  const target=Math.max(...B.map(k=>skin.p[k].dot(normal)))+gap;
  let changed=false;
  for(const k of A){
    const delta=target-m.p[k].dot(normal);
    if(delta>0){m.p[k].addScaledVector(normal,delta);changed=true;}
  }
  return changed;
}

export function fittedSupport(ms,start,incoming,contacts,h,passes,skin,graph,audit){
  const fields=new Map(),backup=new Map();
  let accepted=false;
  try{
    for(const m of ms){
      const field=contactField(graph(m),contacts.get(m),start.get(m),passes);
      if(!field)return null;
      fields.set(m,field);
    }
    for(const m of ms){
      backup.set(m,m.p.map(p=>p.clone()));
      const trial=fields.get(m).positions;
      for(let i=0;i<m.p.length;i++)m.p[i].copy(trial[i]);
    }
    let previous=Infinity,corrected=0;
    for(;;){
      const checks=[];
      for(const m of ms){
        const field=fields.get(m);
        const old=start.get(m),metric=graph(m);
        let work=supportedWork(metric,old,m.p,incoming.get(m),h,field.workRate);
        // If sticking would require unavailable work, retain only the
        // supported part of the measured displacement. A contact repair
        // must then stand on its own budget and pass a fresh audit.
        while(!work&&!corrected){
          let changed=false;
          for(let i=0;i<m.p.length;i++){
            const p=m.p[i],x=p.x,y=p.y,z=p.z;
            p.lerp(old[i],.5);
            if(x!==p.x||y!==p.y||z!==p.z)changed=true;
          }
          if(!changed)return null;
          work=supportedWork(metric,old,m.p,incoming.get(m),h,field.workRate);
        }
        if(!work)return null;
        checks.push({id:m.id,anchors:field.anchors,...work});
      }
      const result=audit(true);
      if(!result.materialSites.size){
        accepted=true;return {result,checks,corrected};
      }
      if(!result.body||result.self||result.between||result.body>=previous)return null;
      previous=result.body;
      let moved=false;
      for(const {a:[id,i],b:[,j]} of result.examples.body){
        const m=ms.find(t=>t.id===id);
        if(m&&restoreSeparation(m,i,start.get(m),skin,j)){moved=true;corrected++;}
      }
      if(!moved)return null;
    }
  }finally{
    if(!accepted)for(const [m,row] of backup)for(let i=0;i<m.p.length;i++)m.p[i].copy(row[i]);
  }
}
