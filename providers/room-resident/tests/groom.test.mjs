import test from 'node:test';
import assert from 'node:assert/strict';
import {Quaternion, Scene, Vector3, Euler, Line3} from 'three';
import {bindGroomReach,createGroomPoint,fitGroom} from '../web/hands.js';
import {buildBody} from '../web/body.js';
import {loadRig} from '../train_movement.mjs';

test('grooming follows the head, preserves the support hand and releases the grasp',()=>{
  const neck=new Vector3(.38,1.3,.47);
  const turn=new Quaternion().setFromEuler(new Euler(-1.43,.57,.23));
  for(const side of ['left','right'])for(const area of ['temple','length','side','back']){
    const target=side+'_'+area+'_tuck';
    const move=(progress,extra={})=>fitGroom({action:'groom',target,progress,...extra},neck,turn);
    assert.equal(move(1),undefined);
    const open=move(.26),held=move(.53),release=move(.76);
    assert.equal(held.side,side==='left'?1:-1);
    assert.ok(held.angles.Thumb[0]>open.angles.Thumb[0]);
    assert.ok(held.angles.Index[1]>release.angles.Index[1]);
    assert.notDeepEqual(held.angles.Index,held.angles.Little);
    const walking=move(.15,{action:'walk',target:'door',hairMotion:{target,progress:.53}});
    assert.deepEqual(walking,held);
    const anchored=fitGroom({action:'groom',target,progress:.53},new Vector3(),new Quaternion());
    assert.ok(anchored.wrist.applyQuaternion(turn).add(neck).distanceTo(held.wrist)<1e-6);
    if(side==='left')assert.equal(move(.45,{phoneHeld:true}),undefined);
  }
  assert.equal(bindGroomReach({}),undefined);
  assert.equal(createGroomPoint({})('left'),null);
});

test('actual opposed fingertips acquire moving guides on either side, including the tied braid',
  {skip:!process.env.PORTRAIT_PACK},async()=>{
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new Scene());
    let sim,clock=0;
    class Measured extends kit.Mechanics{
      constructor(...args){super(...args);sim=this}
    }
    await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
    if(!sim.hair?.groups||!sim.contact15)return;
    const pinch=createGroomPoint(sim);
    for(const [posture,hair,target] of [
      ['lying','HairLoose','left_temple_tuck'],
      // An abrupt seek back to standing must discard old guide velocities.
      ['standing','HairLoose','right_side_sweep'],
      ['standing','HairBraid','left_length_lift']
    ]){
      const state={posture,hair,target,action:'groom',yaw:Math.PI/2,outfit:'Ivory',silk:true};
      const side=target.startsWith('left')?'L':'R';
      let start;
      for(const progress of [0,.26,.34,.58,.69,.76]){
        body.update({...state,progress},clock+=progress?.06:2);
        const hand=sim.contact15.hands[side],gap=hand.index.distanceTo(hand.thumb)*.0024;
        const pos=pinch(side);
        assert.ok(pos?.isVector3);
        if(progress===.26||progress===.76)assert.ok(gap>.037);
        if(progress>=.34&&progress<=.69){
          if(target==='right_side_sweep'){
            // A moved guide can still be far from the closed fingertips.
            // Measure the distance to the continuous lengths, not the count.
            const active=sim.hair.groups.find(group=>group.it.k==='HairLoose');
            let distance=Infinity;
            const edge=new Line3(),q=new Vector3();
            for(const g of active.groom.guides){
              if(g.type!=='front'||g.rest[0]>=0)continue;
              for(let i=3;i<g.p.length;i+=3){
                edge.start.fromArray(g.p,i-3).multiplyScalar(.0024);
                edge.end.fromArray(g.p,i).multiplyScalar(.0024);
                distance=Math.min(distance,edge.closestPointToPoint(pos,true,q).distanceTo(pos));
              }
            }
            assert.ok(distance<gap*.5,`Lost grip at ${progress}, midpoint error ${distance}`);
          }
          assert.ok(gap<.030);
          assert.ok(sim.hair.stats.support.moving>0,target);
          assert.ok(sim.hair.stats.support.stretched<.001);
          if(progress===.34)start=pos;
          if(progress===.69)assert.ok(pos.distanceTo(start)>.035);
        }
        if(progress===.76)assert.equal(sim.hair.stats.support.moving,0);
      }
    }
  });

test('bedding supports the lengths while individual guide pins keep root and segment length',
  {skip:!process.env.PORTRAIT_PACK},async()=>{
    const {bindLocks}=await import('../web/portrait_hair.js');
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new Scene()); let sim;
    class Measured extends kit.Mechanics{
      constructor(...args){super(...args);sim=this}
    }
    await body.loadPortrait(gltf,physics,{...kit,Mechanics:Measured});
    if(!sim.hair?.groups||!sim.contact15)return;
    const state={posture:'lying',action:'wait',progress:0,yaw:Math.PI/2,outfit:'Ivory',silk:true,
      hair:'HairLoose',hairSet:{right_side:'sweep',left_side:'drape'},headGravity:[0,0,-1]};
    body.update(state,-1);
    const h=sim.hair,group=h.groups.find(gg=>gg.it.k==='HairLoose');
    assert.ok(h.stats.support.pressed>0);
    const solve=bindLocks(sim);
    const recorded=group.groom.guides.map(g=>[g,g.p.slice(),g.prev.slice()]);
    const reset=()=>{for(const [g,p,prev] of recorded){g.p.set(p);g.prev.set(prev)}};
    const g=group.groom.guides.find(g=>g.type==='front'&&g.rest[0]>0);
    const root=g.p.slice(0,3),j=Math.ceil(g.m/2);
    const read=()=>new Vector3().fromArray(g.p,j*3).sub(h.o).applyQuaternion(h.q.clone().invert());
    solve(state,1/30,true);
    const neutral=read(),point=neutral.clone().add(new Vector3(18,6,22));
    const pin={layer:'HairLoose',guide:g.id,at:j/(g.m-1),xyz:point.toArray()};
    reset();solve({...state,hairPins:[pin]},1/30,true);
    assert.ok(read().distanceTo(point)<neutral.distanceTo(point)-3);
    assert.deepEqual(g.p.slice(0,3),root);
    assert.ok(h.stats.support.stretched<.001);
    for(const [guide] of recorded)assert.ok(guide.p.every(Number.isFinite));
    reset();solve({...state,hairPins:[]},1/30,true);
    assert.ok(read().distanceTo(neutral)<1e-5);
    solve({...state,posture:'standing',hairSet:{}},1/30,false);
    assert.equal(h.stats.support.moving,0);
  });
