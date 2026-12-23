import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Box3,Scene,Vector3} from 'three';
import {buildBody} from '../web/body.js';
import {loadRig} from '../train_movement.mjs';

// Measure rendered skin vertices, not the skeleton, hairstyle or accessories.
const bounds=mesh=>new Box3().setFromObject(mesh,true);
const point=(node,...xyz)=>node.localToWorld(new Vector3(...xyz));
function measure(body,head,feet,tolerance){
  for(const [clock,platform,yaw,hair] of [[0,0,0,'HairBraid'],[1,.32,1.3,'HairLoose'],[3,0,-2,'HairLoose']]){
    const phone=[-.24,.786,-2.04,.38];
    const ringLight={x:-.49,z:-2.1,baseY:.78,height:24,tilt:-30,pan:90,mounted:platform>0};
    body.update({action:'wait',x:.15,z:-.58,platform,yaw,outfit:'Pink',hair,silk:true,objects:{phone},ringLight},clock);
    const sole=Math.min(...feet.map(m=>bounds(m).min.y)),crown=bounds(head).max.y;
    assert.ok(Math.abs(sole-platform)<tolerance,'Sole above support '+(sole-platform));
    assert.ok(Math.abs(crown-sole-54*.0254)<tolerance,'Standing height '+(crown-sole));
    if(ringLight.mounted){
      const center=new Vector3(-.49,.78+.2+24*.0254,-2.1);
      const normal=new Vector3(Math.sqrt(.75),-.5,0);
      assert.ok(point(body.phone).distanceTo(center)<1e-6);
      assert.ok(point(body.screen).sub(center).normalize().distanceTo(normal)<1e-6);
    }else assert.ok(point(body.phone).distanceTo(new Vector3(...phone))<1e-6);
    assert.ok(Math.abs(point(body.phone,0,.153,0).distanceTo(point(body.phone))-.153)<1e-6);
    assert.ok(body.eyes.getWorldScale(new Vector3()).distanceTo(new Vector3(1,1,1))<1e-6);
  }
}

test('motion preview is four feet six inches tall and preserves room and handset units',()=>{
  const body=buildBody(new Scene(),{preview:true});
  const get=name=>body.root.getObjectByName(name);
  const skin=get('LeftHand').children.find(o=>o.isMesh).material;
  const face=get('Head').children.find(o=>o.material===skin);
  measure(body,face,[get('LeftFoot'),get('RightFoot')],.001);
});

test('deformed Portrait stands four feet six inches tall with either hairstyle on floor or platform',
  {skip:!process.env.PORTRAIT_PACK},async()=>{
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new Scene());
    await body.loadPortrait(gltf,physics,kit);
    const get=name=>gltf.scene.getObjectByName('Surface_'+name);
    measure(body,get('Expression'),[get('FootL'),get('FootR')],.0005);
    // Even at the farther approach the support wrist must reach its grip
    // until the case enters the clamp and the fingers start to release.
    for(const gap of [.44,.65].map(x=>x*54/60)){
      const ringLight={x:0,z:gap,baseY:.78,height:Math.max(0,1.08*54/60-.78-.2)/.0254,pan:180,tilt:0,mounted:false};
      body.update({action:'ring_light',target:'mount',ringLight,phoneHeld:true,
        ringPhoneMix:.82,silk:true,outfit:'Pink'},4);
      const support=point(body.phone,-.0645,-.082,-.026);
      const error=point(gltf.scene.getObjectByName('HandL')).distanceTo(support);
      assert.ok(error<.006,'Handset support error at '+gap+' m: '+error);
    }
  });
