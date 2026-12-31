import test from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {captureAuditBoundary,captureAuditBoundaryMatches} from '../web/capture_material.js';

function fixture(){
  const mesh={p:[new Vector3(0,0,0),new Vector3(1,0,0),new Vector3(0,1,0)],
    prev:[new Vector3(0,0,0),new Vector3(1,0,0),new Vector3(0,1,0)],faces:[[0,1,2]],
    uv:[[0,0],[1,0],[0,1]],material:{thickness:.0007},fit:{scale:1},stepSeconds:1/240};
  const meshes=[mesh],skin={sweepRevision:{}},shapes=[],seams=[],dt=1/240;
  const boundary=captureAuditBoundary(meshes,skin,shapes,seams,dt);
  return {mesh,meshes,skin,shapes,seams,dt,boundary,match:()=>captureAuditBoundaryMatches(boundary,meshes,skin,shapes,seams,dt)};
}
test('static custody only reuses exact accepted particles, motion history and contact configuration',()=>{
  for(const mutate of [
    f=>f.mesh.p[0].x+=1e-12,
    f=>f.mesh.prev[2].z+=1e-12,
    f=>f.mesh.faces[0][0]=2,
    f=>f.mesh.material.thickness*=2,
    f=>f.mesh.fit.scale*=2,
    f=>f.mesh.stepSeconds*=2,
    f=>f.skin.sweepRevision={},
    f=>f.meshes[0]={...f.mesh},
    f=>f.mesh.uv=f.mesh.uv.slice(),
  ]){const f=fixture();assert.ok(f.match());mutate(f);assert.equal(f.match(),false);}
  const f=fixture();assert.ok(f.match());
  assert.equal(captureAuditBoundaryMatches(f.boundary,f.meshes,f.skin,[],f.seams,f.dt),false);
  assert.equal(captureAuditBoundaryMatches(f.boundary,f.meshes,f.skin,f.shapes,[],f.dt),false);
});
