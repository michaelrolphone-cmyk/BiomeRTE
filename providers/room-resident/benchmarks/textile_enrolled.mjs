// Supply PORTRAIT_PACK locally. The rig install solves the last requested
// state immediately. Seed it before loading, so each first step really uses
// the requested outfit. Run separately for each fit. Emit only aggregates.
import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import {constraints} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';
const name=process.argv[2],frames=Number(process.argv[3]??2);
if(!['Pink','layered'].includes(name)||!Number.isSafeInteger(frames)||frames<1)
  throw RangeError('Specify Pink or layered, then a positive frame count');
const state={silk:true,action:'wait',posture:'standing',outfit:'Pink',wardrobeFitScales:{}};
if(name==='layered'){
  state.outfit='Custom~OrchidCropJeans~CourtTennisSkirt';
  state.wardrobeFitScales={topAxes:{OrchidCropJeans:{length:2}},bottom:{CourtTennisSkirt:.8},bodyAnchoring:false};
}
const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
const body=buildBody(new Scene());
let sim;
class Observed extends kit.Mechanics{
  constructor(...args){super(...args);sim=this;}
}
await body.update(state,1);
for(let i=0;i<frames;i++){
  const start=performance.now();
  if(!i)await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
  else await body.update(state,1+i/30);
  const elapsedMs=performance.now()-start,solver=sim.wardrobeTextiles;
  if(!solver?.articles.length||!solver.report?.checked||solver.report.rejected)
    throw Error(solver?.report?.reason||'No verified garment step');
  const rows=solver.articles.map(({m})=>({nodes:m.p.length,faces:m.faces.length,
    peakExtension:m.tension,...shellEnergy(constraints(m),m.stepSeconds)}));
  const {substeps,retries,iterationRetries,unresolvedJ}=solver.report;
  console.log(JSON.stringify({name,i,install:i===0,elapsedMs,profile:solver.profile,
    substeps,retries,iterationRetries,unresolvedJ,rows}));
}
