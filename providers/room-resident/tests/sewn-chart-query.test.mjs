import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {bindSewnChart} from '../web/wardrobe_textiles.js';

// The direct one-point path tests all faces in authored order. Compare the
// complete material addresses, weights and normal/tangent residuals.
function compare(usage,uv,faces,queries,nearestMaterial=false){
  const sites=[...uv.keys()];
  const reference=queries.map(([x,y],i)=>new Vector3(x,y,Math.sin(i)*.002));
  const coarse={uv,faces,sites},pattern={uv:queries};
  const lookup=used=>bindSewnChart({used,pattern},reference,coarse,{nearestMaterial});
  const expected=new Map();
  for(const index of usage)expected.set(index,lookup([index]).bindings.get(index));
  const group=lookup(usage.values());
  assert.deepEqual([...group.bindings],[...expected]);
  return group;
}

test('UV query groups retain first-face tie order under rotation, opposite winding, rescaling and near-edge roundoff',()=>{
  for(const [angle,sx,sy] of [[0,1,1],[.732,1e-3,.7],[-1.3,4,-.1]]){
    const c=Math.cos(angle),s=Math.sin(angle);
    const uv=[],faces=[],n=8;
    for(let i=0;i<=n;i++)for(let j=0;j<=n;j++){
      const k=uv.length;
      uv.push([.41+sx*c*i-sy*s*j,-.071+sx*s*i+sy*c*j]);
      if(i&&j)faces.push([k-n-2,k-n-1,k],[k,k-1,k-n-2].reverse());
    }
    faces.reverse();
    const points=[...uv];
    for(const [a,b] of faces)for(const offset of [0,-Number.EPSILON,Number.EPSILON]){
      points.push([.5*(uv[a][0]+uv[b][0])+offset,.5*(uv[a][1]+uv[b][1])]);
    }
    points.push([42,31]);
    compare([...points.keys()].reverse(),uv,faces,points,true);
  }
});

test('near-coincident UV patches retain authored tie order; unbound sites still reject',()=>{
  const uv=[[0,0],[1,0],[0,1],[1,1]];
  const faces=Array.from({length:32},(_,i)=>i%2?[1,2,3]:[2,1,0]);
  const points=[...uv,...Array.from({length:50},(_,i)=>[i/50,1-i/50])];
  const hit=compare([...points.keys()],uv,faces,points);
  assert.equal(hit.bindings.get(17).f,faces[0]);
  points.push([1.5,1.5]);
  const reference=points.map(([x,y])=>new Vector3(x,y,1));
  assert.throws(()=>bindSewnChart({used:points.keys(),pattern:{uv:points}},reference,
    {uv,faces,sites:[...uv.keys()]}),/outside reconstructed material chart/);
});
