import test from 'node:test';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import * as T from 'three';
import assert from 'node:assert/strict';
import {loadRig} from '../train_movement.mjs';
import {buildBody} from '../web/body.js';

const root=fileURLToPath(new URL('../',import.meta.url));
test('enrolled live wardrobe retains the actually solved interrupted joint pose',{skip:!process.env.PORTRAIT_PACK},async()=>{
 const script=`
import world,tempfile,json
from pathlib import Path
with tempfile.TemporaryDirectory() as d:
    w=world.World(Path(d)/'neutral.sqlite',100,silk=True,portrait=True)
    s=w.s;s.update(x=.2165,z=.635)
    w.begin(dict(action='grasp_fabric',target='quilt',point=[.9,.79],hand='right'),100,resident=True)
    a=s['activity'];samples=[]
    for u in (.09,.20,.39,.49,.73,.91):
        v=world.sample(s,100+u*a['duration'])
        v['portraitDigest']='neutral-fixture';samples.append(v)
    print(json.dumps(samples));w.db.close()
`;
 const result=spawnSync(process.env.PYTHON||'python3',['-B','-c',script],{cwd:root,encoding:'utf8'});
 assert.equal(result.status,0,result.stderr);
 const trajectory=JSON.parse(result.stdout);
 const {gltf,kit,physics}=await loadRig(process.env.PORTRAIT_PACK);
 const scene=new T.Scene(),body=buildBody(scene);await body.loadPortrait(gltf,physics,kit);
 for(const state of trajectory)await body.update(state,state.clock);
 const end=trajectory.at(-1),measured=body.fabricBody();
 assert.equal(measured.physicalFrame.id,end.actionId);
 assert.equal(measured.physicalFrame.epoch,end.physicalEpoch);
 assert.equal(measured.physicalFrame.pose.length,71);
 assert(measured.physicalFrame.pose.every(Number.isFinite));
 for(const side of ['left','right']){
    const pads=measured.pads[side];assert(pads&&pads.indexRadiusM>0&&pads.thumbRadiusM>0);
 }
 const idle={...end,clock:end.clock+1/45,action:'wait',target:'',progress:0,moving:false,
             physicalStop:{posture:end.posture,pose:measured.physicalFrame.pose}};
 for(const k of ['actionId','grip','fabricOperation','physicalElapsed','motionDuration','walkSegment','gripPhaseId','sequence','motor'])delete idle[k];
 await body.update(idle,idle.clock);
 const settled=body.fabricBody();
 const measuredJoints=Object.keys(measured.joints).filter(k=>settled.joints[k]);
 assert(measuredJoints.length>=16);
 const max=Math.max(...measuredJoints.map(k=>Math.hypot(...measured.joints[k].map((x,i)=>x-settled.joints[k][i]))));
 assert(max<1e-5,'native interrupted idle pose displacement '+max+' m');
 console.log(JSON.stringify({samples:trajectory.length,measuredJoints:measuredJoints.length,poseValues:measured.physicalFrame.pose.length,maxIdleJointDeltaM:max}));
});
