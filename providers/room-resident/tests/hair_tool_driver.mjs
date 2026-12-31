import {Scene} from 'three';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';
import readline from 'node:readline';
const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
let sim;class Measured extends kit.Mechanics{constructor(...a){super(...a);sim=this}}
const body=buildBody(new Scene());
await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
for await(const line of readline.createInterface({input:process.stdin,crlfDelay:Infinity})){
  const state=JSON.parse(line);
  body.update(state,state.clock);
  const report=body.toolSense(state);
  console.log(JSON.stringify({tool:report,hair:body.hairFit()}));
}
