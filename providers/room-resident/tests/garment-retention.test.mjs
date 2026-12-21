import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {buildBody} from '../web/body.js';
import {loadRig} from '../train_movement.mjs';

// PORTRAIT_PACK must be the owner's trusted executable reference rig.
async function fixture(outfit){
  const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
  const body=buildBody(new T.Scene());
  let sim,clock=1;
  class Observed extends kit.Mechanics{
    constructor(...args){super(...args);sim=this}
  }
  await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
  function step(state){
    body.update({outfit,action:'wait',silk:true,...state},clock+=1/30);
    body.root.updateMatrixWorld(true);
  }
  for(let i=0;i<8;i++)step();
  return {body,sim,step};
}

// Measure the rendered pattern in joint space so walking and hip rotation
// don't register as slip. Never switch to whichever vertex is nearest now.
function panel(item,label,bone){
  const mesh=item.o;
  let first=0;
  for(const [name,,count] of item.labels){
    if(name===label)return ()=>{
      const g=mesh.geometry;
      assert.ok(mesh.visible&&g.index.count>.95*g.userData.garmentPattern.length,'lost fabric on '+item.k);
      const relative=bone.matrixWorld.clone().invert().multiply(mesh.matrixWorld);
      return Array.from({length:count},(_,i)=>
        mesh.getVertexPosition(first+i,new T.Vector3()).applyMatrix4(relative));
    };
    first+=count;
  }
  assert.fail('missing panel '+label);
}

const mean=points=>points.reduce((sum,p)=>sum.add(p),new T.Vector3()).divideScalar(points.length);

test('a sustained downward tug moves the fabric without losing the trousers on release or walking',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    const {body,sim,step}=await fixture('Ivory');
    const pants=sim.list.find(it=>it.k==='DarkPants'&&it.cloth&&it.o.visible);
    assert.ok(pants,'missing trousers');
    const pelvis=sim.joints.Pelvis;
    const waist=panel(pants,'Elastic waist',pelvis);
    const front=[];
    waist().forEach((v,i)=>{
      if(v.z>.06&&Math.abs(v.x)<.025)front.push(i);
    });
    assert.ok(front.length,'missing front of waistband');
    function read(){
      const all=waist();
      return {center:mean(all),patch:mean(front.map(i=>all[i]))};
    }
    const rest=read();
    assert.ok(rest.center.y>0&&rest.center.y<.10,'waist should start just above the pelvis');

    const camera=new T.PerspectiveCamera(43,1,.02,12);
    camera.position.set(0,1,1.7);
    camera.lookAt(0,.88,0);
    camera.updateMatrixWorld();
    const aim=pelvis.localToWorld(rest.patch.clone()).project(camera);
    const tug=(phase,dy=0)=>body.fabric({id:123,phase,x:aim.x,y:aim.y-dy},camera);
    assert.ok(tug('start')&&body.fabricHeld);
    assert.equal(sim.contact15.pointer.hit.id,'pants');
    const held=[],released=[];
    for(let i=1;i<=10;i++){
      assert.ok(tug('move',.61*Math.min(1,i/9)));
      step();
      held.push(read());
    }
    assert.ok(tug('end')&&!body.fabricHeld);
    for(let i=0;i<8;i++){step();released.push(read())}
    const start=pelvis.getWorldPosition(new T.Vector3());
    for(let i=1;i<=14;i++){
      const d=i/30;
      step({action:'walk',moving:true,z:d,distance:d,progress:d/1.5,walkSegment:{length:1.5,travel:d}});
      released.push(read());
    }
    assert.ok(pelvis.getWorldPosition(new T.Vector3()).z-start.z>.40,'walk must move the resident');
    const all=held.concat(released);
    const pull=rest.patch.y-Math.min(...held.map(s=>s.patch.y));
    const slip=Math.max(...all.map(s=>s.center.distanceTo(rest.center)));
    const residual=released.at(-1).center.distanceTo(rest.center);
    t.diagnostic(`front pull ${Math.round(pull*1000)} mm, peak waistband shift ${Math.round(slip*1000)} mm, final shift ${Math.round(residual*1000)} mm`);
    assert.ok(pull>.005,'the pointer must move the front patch');
    assert.ok(slip<.085,'the elastic must stay at the hips throughout the pull and release');
    assert.ok(all.every(s=>s.patch.z>.035),'the front of the elastic went through the pelvis');
    assert.ok(residual<.04,'the waistband must settle back after release and follow the walk');
  });

test('an outfit change leaves both shoulder tapes supported during idle frames without a pointer',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    const {body,sim,step}=await fixture('Pink');
    // Sparse animation frames still cross both handoffs, at .55 and .72.
    for(const progress of [.01,.15,.29,.42,.49,.54,.55,.61,.68,.72,.75,.86,.96,1]){
      step({action:'change',target:'Stripe',progress});
    }
    const tee=sim.list.find(it=>it.cloth&&it.k==='Tee'&&it.o.visible);
    assert.ok(tee,'missing replacement top');
    const tapes=['L','R'].map(side=>panel(tee,'Shoulder tape.'+side,sim.joints.Chest));
    const samples=[];
    for(let i=0;i<=12;i++){
      if(i)step({outfit:'Stripe'});
      assert.ok(!body.fabricHeld);
      samples.push(tapes.map(read=>mean(read())));
    }
    // The centers of the reference singlet's tapes sit about 22 cm above
    // the chest joint and 8 cm to either side. Check from handoff onward.
    for(const [i,side] of ['left','right'].entries()){
      const shoulder=new T.Vector3(i===0?.08:-.08,.22,0);
      const drift=Math.max(...samples.map(pair=>pair[i].distanceTo(shoulder)));
      t.diagnostic(side+' shoulder tape peak offset '+Math.round(drift*1000)+' mm');
      assert.ok(drift<.075,side+' shoulder tape slipped after the change');
    }
  });

test('both trouser hems follow the shins through sparse dance frames and the return to idle',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    const {body,step}=await fixture('Ivory');
    let peak=0;
    for(let frame=0;frame<32;frame++){
      step(frame<24?{action:'dance',target:'Dance',progress:frame/23}:{});
      const fit=body.clothingFit();
      for(const side of ['left','right']){
        const [rise]=fit.offsets[side+'_trouser_cuff'];
        peak=Math.max(peak,Math.abs(rise));
        assert.ok(Math.abs(rise)<110,side+' hem separated from shin at frame '+frame);
      }
    }
    t.diagnostic('maximum hem offset '+peak+' mm');
  });
