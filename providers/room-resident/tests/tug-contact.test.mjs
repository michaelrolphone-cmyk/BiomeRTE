import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {buildBody} from '../web/body.js';
import {loadRig} from '../train_movement.mjs';

// The enrolled rig contains executable code. Use only the owner's trusted pack.
test('a sustained oblique pull cannot drive trousers through the pelvis or drop them on release',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const scene=new T.Scene(),body=buildBody(scene);
    let picked,clock=1;
    await body.loadPortrait(gltf,physics,{...kit,materialPoint(sim,item,group,hit){
      picked={sim,item,group,hit};
      return kit.materialPoint(sim,item,group,hit);
    }});
    function step(){
      body.update({outfit:'Ivory',silk:true,action:'wait',x:0,z:0},clock+=1/30);
      scene.updateMatrixWorld(true);
    }
    step();
    step();
    // The lower edge of this view projects the drag plane behind the body.
    const camera=new T.PerspectiveCamera(40,1,.02,10);
    camera.position.set(0,.21,.71);
    camera.lookAt(0,.81,.11);
    const send=(phase,y=0)=>body.fabric({id:7,phase,x:0,y,width:512,height:512},camera);
    assert.ok(send('start'));
    const {sim,item,group,hit}=picked;
    assert.equal(group,'pants');
    const {a,b,c}=hit.face;
    const point=()=>T.Triangle.getInterpolatedAttribute(item.o.geometry.attributes.position,
      a,b,c,hit.barycoord,new T.Vector3()).applyMatrix4(item.o.matrixWorld);
    const start=point(),k=sim.contact15.pointer.hit.k;
    const skin=sim.fabric.base.map(row=>row[0].o).filter(o=>o.visible);
    const waistband=sim.list.find(i=>i.o.visible&&i.labels?.some(l=>l[0]==='Elastic waist'));
    assert.ok(waistband);
    const waist=()=>{
      const pos=waistband.o.geometry.attributes.position,center=new T.Vector3(),v=new T.Vector3();
      let first=0;
      for(const [label,,count] of waistband.labels){
        if(label==='Elastic waist'){
          for(let i=first;i<first+count;i++)center.add(v.fromBufferAttribute(pos,i).applyMatrix4(waistband.o.matrixWorld));
          return center.divideScalar(count);
        }
        first+=count;
      }
      assert.fail('missing waistband');
    };
    const waistStart=waist();
    const ray=new T.Raycaster(new T.Vector3(),new T.Vector3(0,0,-1));
    let travel=0,minGap=Infinity;
    assert.ok(send('move',-.98));
    for(let frame=0;frame<32;frame++){
      if(frame===18)assert.ok(send('end'));
      step();
      assert.equal(body.fabricHeld,frame<18);
      // Follow the original material point through changing render indices.
      // An exterior-only correction used to hide a crossed solver particle
      // until the very first frame after the pointer was released.
      const p=point();
      const native=new T.Vector3().fromArray(sim.contact15.live.get(group).p,k)
        .multiplyScalar(.0024).applyMatrix4(sim.root.matrixWorld);
      assert.ok(native.z>0,'solver crossed behind the pelvis at frame '+frame);
      ray.ray.origin.set(p.x,p.y,1);
      const surface=ray.intersectObjects(skin,false)[0];
      // No ray intersection means this point has moved into free air,
      // not that the waistband has detached. Check support independently.
      if(surface){
        const gap=p.z-surface.point.z;
        assert.ok(gap>=-1e-5,'fabric entered the skin at frame '+frame);
        minGap=Math.min(minGap,gap);
      }
      assert.ok(waist().distanceTo(waistStart)<.085,'waistband slipped at frame '+frame);
      if(frame<18)travel=Math.max(travel,start.y-p.y);
    }
    const drift=point().distanceTo(start);
    t.diagnostic(JSON.stringify({travel,minGap,drift}));
    assert.ok(travel>.002,'the pointer should still be able to tug the cloth');
    assert.ok(drift<.04,'the fabric did not settle back around the waist');
  });


// Exercise the original user-facing drag on a real cloth material point,
// not merely target position or the proportional spring's coefficient.
test('upward fabric adjustment slides along the body and responds to larger pulls',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    async function trial(amount){
      const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
      const scene=new T.Scene(),body=buildBody(scene);
      let picked,clock=1;
      await body.loadPortrait(gltf,physics,{...kit,materialPoint(sim,item,group,hit){
        picked={sim,item,group,hit};return kit.materialPoint(sim,item,group,hit);
      }});
      const step=()=>{body.update({outfit:'Pink',silk:true,action:'wait',x:0,z:0},clock+=1/30);scene.updateMatrixWorld(true)};
      for(let i=0;i<8;i++)step();
      const camera=new T.PerspectiveCamera(43,1,.02,12);
      camera.position.set(0,1,1.7);camera.lookAt(0,.88,0);camera.updateMatrixWorld();
      const aim=new T.Vector3(0,1.10,.12).project(camera);
      const send=(phase,y)=>body.fabric({id:7,phase,x:aim.x,y,width:512,height:512},camera);
      assert.ok(send('start',aim.y));
      const {sim,item,group,hit}=picked;
      assert.equal(group,'tops');
      const {a,b,c}=hit.face;
      const point=()=>T.Triangle.getInterpolatedAttribute(item.o.geometry.attributes.position,a,b,c,
        hit.barycoord,new T.Vector3()).applyMatrix4(item.o.matrixWorld);
      const start=point(),ray=new T.Raycaster(new T.Vector3(),new T.Vector3(0,0,-1));
      const bodySurface=sim.fabric.base.map(row=>row[0].o).filter(o=>o.visible);
      const original=item.o.geometry.userData.garmentPattern?.length??item.o.geometry.index.count;
      let peak=0,reach=0;
      for(let i=1;i<=20;i++){
        assert.ok(send('move',aim.y+amount*Math.min(1,i/8)));step();
        const p=point();peak=Math.max(peak,p.y-start.y);
        reach=Math.max(reach,sim.contact15.pointer.viewerReach*.0024);
        ray.ray.origin.set(p.x,p.y,1);
        const surface=ray.intersectObjects(bodySurface,false)[0];
        assert.ok(!surface||p.z>=surface.point.z-1e-5,'held material must stay outside skin');
        assert.ok(item.o.geometry.index.count>.95*original,'held garment lost exterior material');
      }
      assert.ok(send('end',aim.y+amount));
      return {peak,reach};
    }
    const small=await trial(.2),large=await trial(.5);
    t.diagnostic(JSON.stringify({small,large}));
    assert.ok(small.peak>.04,'real upward adjustment must exceed a few centimeters');
    assert.ok(small.reach>.08,'collision must not clamp tangential cursor travel');
    assert.ok(large.peak>small.peak+.01,'larger pull must produce larger actual material movement');
    assert.ok(large.reach>small.reach*1.8,'larger pull must not saturate at first contact');
  });
