import {test} from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {Scene,Vector3} from 'three';
import {buildBody} from '../web/body.js';
import {performTrack,massCenter} from '../web/motion.js';
import {loadRig} from '../train_movement.mjs';

test('track samples are absolute and unmentioned controls return to zero',()=>{
  const track=[{at:0},{at:.25,joints:{Head:[10,0,0]}},
    {at:.75,joints:{HandL:[12,0,0]},support:'L'},{at:1}];
  const edits={Head:[0,0,0],HandL:[0,0,0]};
  for(const t of [.5,.75,.25,.5]){
    const s=performTrack(track,t,[],edits);
    assert.equal(s.leg,(t-.25)*2);
    assert.equal(edits.Head[0],10*(1-s.leg));
    assert.equal(edits.HandL[0],12*s.leg);
  }
  assert.equal(performTrack(track,1,[],edits),undefined);
});

test('fitted motions contact the floor with the correct limbs on the dressed model',
  {skip:!process.env.PORTRAIT_PACK},async()=>{
    const scores=JSON.parse(execFileSync('python3',['-B','-c',[
      'import movement as m, json',
      'print(json.dumps({k:m.plan([v])[1] for k,v in m.POSES.items()}))'
    ].join('\n')],{cwd:new URL('../',import.meta.url)}));
    const {gltf,kit,physics}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new Scene());
    let rig;
    class Measured extends kit.Mechanics{
      constructor(...args){super(...args);rig=this}
    }
    await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
    const surfaces=rig.list.filter(({k,labels})=>k==='Surface'&&/^(Foot contour|Palm|Face)/.test(labels[0][0]));
    const point=new Vector3();
    const lowest=mesh=>{
      let y=Infinity;
      for(let i=0;i<mesh.geometry.attributes.position.count;i+=12){
        y=Math.min(y,mesh.getVertexPosition(i,point).applyMatrix4(mesh.matrixWorld).y);
      }
      return y;
    };
    let time=0;
    for(const [name,track] of Object.entries(scores)){
      const jump=track.find(f=>f.jump);
      body.update({x:0,z:.76,yaw:-.5,outfit:'Studio',action:'practice',target:name,
                   motionTrack:track,progress:jump?.at??.5},time+=1/30);
      const ground=Object.fromEntries(surfaces.map(({o,labels})=>[labels[0][0],lowest(o)]));
      for(const h of Object.values(ground))assert.ok(h>-.006,name+' below floor');
      const feet=['L','R'].map(s=>ground['Foot contour.'+s]);
      if(jump){
        assert.ok(Math.min(...feet)>.55);
        assert.ok(Math.abs(massCenter(rig.joints).y-(.911+9.81*.54**2/8))<.01);
      }else if(name==='handstand'){
        assert.ok(Math.min(...feet)>1.5);
        assert.ok(ground['Palm.L']<.006&&ground['Palm.R']<.006);
        assert.ok(ground.Face>.1);
      }else{
        if(name==='downward_dog'||name==='plank'){
          assert.ok(ground['Palm.L']<.008&&ground['Palm.R']<.008,name+' missed the floor');
          assert.ok(ground.Face>.06);
        }
        assert.ok(feet[0]<.006,name+' lost stance foot');
        if(track[1].support==='L')assert.ok(feet[1]>.1,name+' failed to balance');
        else assert.ok(feet[1]<.006,name+' lost second foot');
      }
    }
    const transfer=[{...scores.downward_dog[2],at:0},{...scores.plank[2],at:1}];
    for(const progress of [.25,.5,.75]){
      body.update({x:0,z:.76,yaw:-.5,outfit:'Studio',action:'routine',target:'yoga_floor',
                   motionTrack:transfer,progress},time+=1/30);
      for(const {o,labels} of surfaces){
        if(labels[0][0]!=='Face')assert.ok(Math.abs(lowest(o))<.009,'lost floor contact on transfer');
      }
    }
  });
