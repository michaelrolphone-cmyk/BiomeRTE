import test from 'node:test';
import assert from 'node:assert/strict';
import {Quaternion,Vector3} from 'three';
import {bindSewnChart,coarsenSewnChart} from '../web/wardrobe_textiles.js';

const uv=[[0,0],[.02,0],[.02,.02],[0,.02],[.01,.01]];
const faces=[[0,1,4],[1,2,4],[2,3,4],[3,0,4]];
const panel={pattern:{uv,faces}};
const ref=uv.map(([x,y])=>new Vector3(x,y,0));
function reduce(x,y,z,thickness=.001){
  const assembled=ref.map(q=>q.clone());
  assembled[4].set(x,y,z);
  const original=assembled.map(q=>q.toArray());
  const result=coarsenSewnChart(panel,ref,4,thickness,{assembled});
  assert.deepEqual(assembled.map(q=>q.toArray()),original);
  return result;
}

test('a crease outside the thickness budget retains its material address',()=>{
  const flat=coarsenSewnChart(panel,ref,4,.001);
  assert.equal(flat.achieved,4);
  assert.deepEqual(reduce(.01,.01,0),flat);
  assert.deepEqual(reduce(.01,.01,.0004),flat);
  assert.equal(reduce(.01,.01,.0006).achieved,5);
  assert.equal(reduce(.01,.01,.0006,.002).achieved,4);
  assert.deepEqual(reduce(.01,.01,.015).faces,faces);
});

test('even with no thickness budget, a collapse cannot reverse a draped face',()=>{
  // The reference chart is unchanged. The two faces opposite the
  // candidate corner have reversed their world orientation.
  const safe=reduce(.025,.025,.001,0);
  assert.equal(safe.sites[safe.sourceMap[4]],2);
});

test('a reduced seam keeps boundary edges without an interior chord shared by two panels',()=>{
  const welded=[new Set([0,1,2])];
  const cut=coarsenSewnChart({...panel,welded},ref,4,.001);
  const triangles=cut.faces.map(f=>f.map(i=>cut.sites[i]));
  assert.equal(triangles.length,2);
  const incident=(a,b)=>triangles.filter(f=>f.includes(a)&&f.includes(b)).length;
  assert.equal(incident(0,1),1);
  assert.equal(incident(1,2),1);
  assert.equal(incident(0,2),0);
});

test('interactive detail rotates with a fold without stretching as its support opens',()=>{
  const uv=[[0,0],[.08,0],[0,.08],[.02,.02]];
  const base=[[0,0,0],[.08,0,0],[.04,.0001,0],[.03,.005,.003]].map(p=>new Vector3(...p));
  const cut={uv:uv.slice(0,3),sites:[0,1,2],faces:[[0,1,2]]};
  const binding=bindSewnChart({pattern:{uv},used:new Set([0,1,2,3])},base,cut);
  const positions=base.slice(0,3).map(q=>q.clone());
  positions[2].y+=.002;
  const draw=interactive=>{
    const points=[];
    binding.draw(positions,(i,q)=>points[i]=q.clone(),interactive);
    return points;
  };
  // A legacy checkpoint must still reproduce the affine endpoint until
  // the next step. The interior point has one quarter of the moving weight.
  const old=draw(false),moved=draw(true);
  assert.ok(old[3].distanceTo(base[3])>.09);
  assert.deepEqual(draw(false),old);
  assert.ok(moved[3].distanceTo(base[3].clone().add(new Vector3(0,.0005,0)))<1e-12);
  const spin=new Quaternion().setFromAxisAngle(new Vector3(.3,.7,.5).normalize(),.6);
  const shift=new Vector3(.1,-.07,.01);
  for(const p of positions)p.applyQuaternion(spin).add(shift);
  for(const [i,q] of draw(true).entries())assert.ok(q.distanceTo(moved[i].applyQuaternion(spin).add(shift))<1e-12);
});
