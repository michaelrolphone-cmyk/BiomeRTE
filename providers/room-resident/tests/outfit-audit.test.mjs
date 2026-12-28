import {test} from 'node:test';
import assert from 'node:assert/strict';
import {auditOutfit} from '../web/outfit-audit.js';

const flat=[[0,0,0],[2,0,0],[0,2,0]];
const slice=[[1,0,-1],[1,0,1],[1,1,0]];
const mesh=(id,t,faces=[[0,1,2]])=>({id,p:t.map(([x,y,z])=>({x,y,z})),faces});
const rotations=([a,b,c])=>[[a,b,c],[a,c,b],[b,c,a],[b,a,c],[c,a,b],[c,b,a]];
function verify(a,b,count){
  for(const left of rotations(a))for(const right of rotations(b)){
    assert.equal(auditOutfit([mesh('a',left)],[],[right]).body,count);
    assert.equal(auditOutfit([mesh('b',right)],[],[left]).body,count);
  }
}
test('crossing segments, touching intervals and separated plane cuts',()=>{
  verify(flat,slice,1); // identical intervals, both endpoints lie on boundaries
  verify(flat,[[1,.25,-1],[1,.25,1],[1,.75,0]],1);
  verify(flat,[[1,1,-1],[1,1,1],[1,2,0]],0); // one point
  verify(flat,[[1,1.5,-1],[1,1.5,1],[1,2,0]],0);
  verify(flat,[[1,0,0],[1,2,0],[1,0,1]],1); // edge through a face
  verify(flat,[[0,0,0],[1,0,0],[0,0,1]],0); // edge against edge
});
test('coplanar positive-area intersection is independent of winding and vertex inclusion',()=>{
  verify(flat,flat,1);
  verify(flat,[[2,0,0],[2,2,0],[0,2,0]],0);
  verify(flat,[[1.5,0,0],[2,1,0],[0,1.5,0]],1);
  verify(flat,[[.2,.2,0],[.5,.2,0],[.2,.5,0]],1);
  verify(flat,[[-1,.25,0],[3,.25,0],[3,.5,0]],1);
  verify(flat.map(([x,y])=>[x,y,x+y]),flat.map(([x,y])=>[x,y,x+y]),1);
});
test('a stitch does not exempt a seam-adjacent crossing',()=>{
  const link=(id,i)=>({id,binding:{f:[i],w:[1]}});
  const seams=[0,1].map(i=>({a:link('front',i),b:link('back',i),boundaryJoin:true}));
  const audit=t=>auditOutfit([mesh('front',flat),mesh('back',t)],seams,[]);
  assert.equal(audit([flat[0],flat[1],[1,-1,0]]).between,0);
  assert.equal(audit([flat[0],flat[1],[1,0,1]]).between,0);
  const report=audit([flat[0],flat[1],[.1,.2,0]]);
  assert.equal(report.between,1);
  assert.equal(report.examples.between[0].sewn,true);
  const folded=mesh('one',[...flat,[1,1,-1],[1,1,1]],[[0,1,2],[0,3,4]]);
  assert.equal(auditOutfit([folded],[],[]).self,1);
});
test('sub-picometre gap and penetration in tilted coordinates are distinguished',()=>{
  const t=flat.map(([x,y])=>[x,y,x+y]);
  verify(t,t.map(([x,y,z])=>[x,y,z+2**-50]),0);
  verify(t,t.map(([x,y,z],i)=>[x,y,z+(i-1)*2**-50]),1);
});
test('exact fallback remains available for subnormal determinant magnitudes',()=>{
  const tiny=t=>t.map(p=>p.map(x=>x*2**-550));
  verify(tiny(flat),tiny(slice),1);
  verify(tiny(flat),tiny([[2,0,0],[2,2,0],[0,2,0]]),0);
});
test('BVH counts triangle pairs once, caps examples and refuses invalid garment surfaces',()=>{
  const layers=Array.from({length:12},(_,i)=>mesh('p'+i,flat));
  const r=auditOutfit(layers,[],[slice,flat,[flat[0],flat[0],flat[0]]]);
  assert.deepEqual([r.body,r.between,r.self,r.degenerateSkin],[24,66,0,1]);
  assert.equal(r.examples.body.length,5);
  assert.equal(r.examples.between.length,5);
  assert.throws(()=>auditOutfit([mesh('bad',[flat[0],flat[1],flat[1]])],[],[]),/Collapsed/);
  assert.throws(()=>auditOutfit([mesh('bad',[[NaN,0,0],flat[1],flat[2]])],[],[]),/Invalid/);
});
