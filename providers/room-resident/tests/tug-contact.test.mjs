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
    const lining=sim.list.find(i=>i.o.visible&&i.k==='Foundation').o;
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
      const surface=ray.intersectObject(lining,false)[0];
      assert.ok(surface,'lost the waist at frame '+frame);
      const gap=p.z-surface.point.z;
      assert.ok(gap>=-1e-5,'fabric entered the lining at frame '+frame);
      minGap=Math.min(minGap,gap);
      if(frame<18)travel=Math.max(travel,start.y-p.y);
    }
    const drift=point().distanceTo(start);
    t.diagnostic(JSON.stringify({travel,minGap,drift}));
    assert.ok(travel>.002,'the pointer should still be able to tug the cloth');
    assert.ok(drift<.04,'the fabric did not settle back around the waist');
  });
