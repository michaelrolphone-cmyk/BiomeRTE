// Numerically solve the enrolled Room model without a camera or graphics context.
// stdin and stdout are one snapshot and one corresponding measurement per line.
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {isAbsolute} from 'node:path';
import {createInterface} from 'node:readline';
import {Scene} from 'three';
import {loadRig} from './train_movement.mjs';
import {buildBody} from './web/body.js';
import {pinchSteps} from './web/fit.js';

async function start(path,digest){
  if(!isAbsolute(path)||!/^[a-f0-9]{64}$/.test(digest))throw Error();
  const bytes=readFileSync(path);
  if(createHash('sha256').update(bytes).digest('hex')!==digest)throw Error();
  const {gltf,physics,kit}=await loadRig(bytes);
  const body=buildBody(new Scene());
  await body.loadPortrait(gltf,physics,kit);
  if(!body.fabricReady)throw Error();
  return body;
}

async function serve(body){
  const send=data=>process.stdout.write(JSON.stringify(data)+'\n');
  let previous;
  send({ready:true});
  for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
    let s;
    try{s=JSON.parse(line)}catch{send({});continue}
    if(!s?.silk||s.paused||!Number.isFinite(s.clock)){send({});continue}
    for(const step of pinchSteps(previous,s))body.update(step,step.clock);
    body.update(s.action==='video'?{...s,action:'photo'}:s,s.clock);
    previous=s;
    send({...body.clothingFit(),hair:body.hairFit(),revision:s.roomRevision,
      outfit:s.outfit,clock:s.clock,actionId:s.actionId||'',fitMotionId:s.fitMotion?.id||''});
  }
}

// Never print a stack containing the private, dynamically loaded model module.
start(process.argv[2],process.argv[3]).then(serve).catch(()=>{
  console.error('Room geometry solver unavailable');
  process.exitCode=1;
});
