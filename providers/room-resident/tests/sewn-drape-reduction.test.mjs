import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {coarsenSewnChart} from '../web/wardrobe_textiles.js';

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
