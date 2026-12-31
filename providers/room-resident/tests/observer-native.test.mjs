import test from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {loadRig} from '../train_movement.mjs';
import {bakeVertices} from '../web/film.js';
import {buildBody} from '../web/body.js';
import {modelNodes,posePlayer,readPose} from '../web/observer_scene.js';

test('a separate unstepped display reproduces the enrolled body, dynamic cut and materials',
 {skip:!process.env.PORTRAIT_PACK},async()=>{
  async function actor(){
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new T.Scene());
    await body.loadPortrait(gltf,physics,{...kit,surfaceFibres:null});
    return body;
  }
  const a=await actor(),b=await actor(),player=posePlayer(b.root,()=>b.refreshPresentation());
  const src=modelNodes(a.root),dst=modelNodes(b.root);
  const p=new T.Vector3(),q=p.clone();
  let time=0;
  for(const outfit of ['Ivory','PicnicTeeSkirt','HarborTankJeans','Ivory']){
    for(let step=0;step<2;step++){
      time+=1/30;
      await a.updateAsync({outfit,x:.13,z:.06,yaw:.3,progress:1,silk:true,action:'wait',posture:'standing',hair:'HairBraid',clock:time},time);
      a.root.updateMatrixWorld(true);
      assert.equal(src.length,modelNodes(a.root).length);
      const packet=structuredClone({...readPose(src),identity:outfit});
      player.accept(packet,time*1000);player.present(time*1000+100);
      let vertices=0;
      for(const {i} of packet.shapes){
        const o=src[i],d=dst[i],g=o.geometry,h=d.geometry;
        assert.equal(d.name,o.name);
        assert.equal(o.visible,d.visible);
        if(!o.isMesh)continue;
        assert.equal(g.attributes.position.count,h.attributes.position.count,o.name);
        assert.equal(g.index?.count,h.index?.count,o.name);
        assert.equal(o.material.vertexColors,d.material.vertexColors,o.name);
        assert.equal(!!o.material.map,!!d.material.map,o.name);
        assert.equal(g.attributes.color?.itemSize,h.attributes.color?.itemSize,o.name);
        vertices+=g.attributes.position.count;
        // The native cloth wears a SkinnedMesh prototype but disables
        // skinning after deformation. Match the actual shader like export.
        assert.equal(o.isSkinnedMesh,d.isSkinnedMesh);
        const live=bakeVertices(o).position,display=bakeVertices(d).position;
        for(let k=0;k<g.attributes.position.count;k+=97){
          p.fromArray(live,3*k).applyMatrix4(o.matrixWorld);
          q.fromArray(display,3*k).applyMatrix4(d.matrixWorld);
          assert.ok(p.distanceTo(q)<1e-5,[outfit,o.name,k,p.distanceTo(q)].join(' '));
        }
      }
      assert.ok(vertices>100000);
    }
  }
});
