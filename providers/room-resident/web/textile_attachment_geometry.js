// Exact material-point attachment on an interpolated shell face.
// Authored normal/tangent detail moves with material, not world or body.
import {Vector3} from 'three';
const V=(...x)=>new Vector3(...x);
export function faceMaterialPoint(row,positions){
 const {f,weights,detail}=row;
 const out=f.reduce((q,i,j)=>q.addScaledVector(positions[i],weights[j]),V());
 if(detail){
   const [a,b,c]=f.map(i=>positions[i]),e=b.clone().sub(a),v=c.clone().sub(a);
   out.addScaledVector(e,detail[0]).addScaledVector(v,detail[1]).addScaledVector(e.clone().cross(v).normalize(),detail[2]);
 }
 return out;
}
export function faceMaterialGradient(row,positions,direction){
 const {f,weights,detail}=row;
 if(!detail)return new Map(f.map((i,j)=>[i,direction.clone().multiplyScalar(weights[j])]));
 const [a,b,c]=f.map(i=>positions[i]),e=b.clone().sub(a),q=c.clone().sub(a),cross=e.clone().cross(q),length=cross.length();
 const g=[weights[0]-detail[0]-detail[1],weights[1]+detail[0],weights[2]+detail[1]].map(w=>direction.clone().multiplyScalar(w));
 if(length>0&&detail[2]){
   const n=cross.divideScalar(length),v=direction.clone().addScaledVector(n,-n.dot(direction)).multiplyScalar(detail[2]/length);
   const db=V().crossVectors(q,v),dc=V().crossVectors(v,e);
   g[1].add(db);g[2].add(dc);g[0].sub(db).sub(dc);
 }
 return new Map(f.map((i,k)=>[i,g[k]]));
}
export function materialAttachmentPoint(binding,positions=binding.m.p){
 const {f,w,samples}=binding;
 if(!samples)return faceMaterialPoint({f,weights:w},positions);
 return samples.reduce((p,row)=>p.addScaledVector(faceMaterialPoint(row,positions),row.weight),V());
}
export function materialAttachmentGradient(binding,direction,positions=binding.m.p){
 const {f,w,samples}=binding;
 if(!samples)return faceMaterialGradient({f,weights:w},positions,direction);
 const out=new Map();
 for(const row of samples)for(const [i,v] of faceMaterialGradient(row,positions,direction)){
   if(!out.has(i))out.set(i,V());out.get(i).addScaledVector(v,row.weight);
 }
 return out;
}
export function materialSample(row,weight=1){return {f:row.f.slice(),weights:row.weights.slice(),detail:row.detail.slice(),weight};}
