// No browser, private model files or Android runtime required.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Scene,Vector3,PerspectiveCamera} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {buildBody,contourPelvis} from '../web/body.js';
import {closetPose} from '../web/bedroom.js';

const {root,phone,screen,eyes,update}=buildBody(new Scene());
const get=name=>root.getObjectByName(name);
const point=(node,x=0,y=0,z=0)=>node.localToWorld(new Vector3(x,y,z));
const near=(a,b,tol=1e-6)=>assert.ok(a.distanceTo(b)<tol,a.toArray()+' versus '+b.toArray());
const desk={x:.12,z:-1.54,yaw:Math.PI};
const bed={x:-.70,z:-.95,yaw:Math.PI/2};

test('Portrait keeps the authored hip span and eases the leg transition without a local peak',()=>{
  const at=(x,y,z)=>contourPelvis(new Vector3(x,y,z));
  // Samples of the original cross section, in millimetres. Include both
  // edges of the transition so a relocated bump also fails this test.
  const section=[[0,83],[20,82],[40,80],[55,76],[80,68],[100,58],[120,42],[138,0]];
  const profile=section.map(([x,d])=>-at(x/1000,.782,-d/1000).z);
  assert.ok(profile[3]>.087&&profile[3]<.096);
  assert.ok(Math.max(...profile.slice(0,4))-Math.min(...profile.slice(0,4))<.006);
  assert.ok(profile.slice(4).every((v,i)=>v<profile[i+3]));
  for(const [x,d] of section){
    const z=(0-d)/1000;
    let prev=at(x/1000,.65,z);
    for(let i=651;i<=910;i++){
      const p=at(x/1000,i/1000,z);
      assert.equal(p.x,x/1000);
      assert.equal(p.y,i/1000);
      assert.ok(z-p.z>=0&&z-p.z<=.016001);
      assert.ok(Math.abs(p.z-prev.z)<.00025,'sharp vertical change at '+i+' mm');
      prev=p;
    }
    assert.equal(prev.z,z);
  }
});

test('Portrait keeps the tapered abdomen and both sides continuous at the limits',()=>{
  const at=(x,y,z)=>contourPelvis(new Vector3(x,y,z));
  const abdomen=at(0,.87,.084);
  assert.ok(abdomen.z>.087&&abdomen.z<.095);
  assert.ok(at(0,.75,.067).z<at(0,.79,.084).z);
  for(const z of [-.075,.075]){
    let prev=at(.055,.62,z);
    near(prev,new Vector3(.055,.62,z));
    for(let i=621;i<=1000;i++){
      const p=at(.055,i/1000,z);
      near(p,at(-.055,i/1000,z).multiply(new Vector3(-1,1,1)));
      assert.ok(p.distanceTo(prev)<.002,'discontinuity at '+i+' mm');
      prev=p;
    }
    near(prev,new Vector3(.055,1,z));
  }
});

test('phone remains on the vanity until grasp and returns after release',()=>{
  for(const state of [{action:'walk',x:1,z:.12,yaw:.9,progress:.4},
    {...desk,action:'pick_up',progress:.28},{...desk,action:'put_down',phoneHeld:true,progress:.8}]){
    update(state);
    near(point(phone),new Vector3(-.1,.786,-2.04));
    near(point(phone,0,0,1).sub(point(phone)),new Vector3(0,1,0));
  }
  update({...desk,action:'pick_up',progress:1},.7);
  const end=point(phone);
  update({...desk,action:'wait',phoneHeld:true},.7);
  near(point(phone),end);
  assert.equal(screen.parent,phone);
});

test('rear camera holds a level aim through the Android acknowledgment',()=>{
  for(const yaw of [0,-Math.PI,.3,Math.PI/2]){
    update({yaw,progress:1,action:'photo',phoneHeld:true},6);
    near(point(phone,0,0,-1).sub(point(phone)),new Vector3(Math.sin(yaw),0,Math.cos(yaw)));
    assert.ok(point(phone).distanceTo(point(get('LeftHand')))<.11);
    assert.ok(point(eyes).y>point(phone).y);
  }
});

test('support foot plants while the opposite leg clears the floor',()=>{
  for(const distance of [.06,.12,.18,.23,.35]){
    update({action:'walk',progress:.5,distance,z:distance});
    near(point(get('RightFoot')),new Vector3(-.105,.073,.23));
    assert.ok(point(get('LeftFoot')).y>.09);
  }
});

test('walk segments keep a foot anchored from the first step to the turn',()=>{
  for(const length of [.14,.46,.79,1.38,2.08]){
    const count=Math.ceil(length/.46),spacing=length/count;
    for(let i=0;i<=count*16;i++){
      const travel=i*spacing/16;
      update({action:'walk',moving:true,progress:.57,distance:12+travel,
        z:travel,walkSegment:{length,travel}});
      const step=Math.round(i/16),left=step%2;
      near(point(get(left?'LeftFoot':'RightFoot')),
        new Vector3(left?.105:-.105,.073,step*spacing));
      if(!i||i===count*16){
        near(point(get(left?'RightFoot':'LeftFoot')),
          new Vector3(left?-.105:.105,.073,travel));
      }
    }
  }
});

test('sitting stays on the bed during a glance, lying points toward the headboard',()=>{
  update({...bed,action:'sit',progress:1});
  const hip=point(get('Trunk'));
  for(const yaw of [Math.PI/2,.4,-.6]) {
    update({...bed,posture:'sitting',action:'look',progress:.7,yaw});
    near(point(get('Trunk')),hip);
  }
  update({...bed,posture:'sitting',action:'lie',progress:1});
  const head=point(get('Head'));
  assert.ok(head.z<-1.6 && head.y>.56 && Math.abs(head.x+1.87)<.08);
  update({...bed,posture:'lying',action:'sleep'});
  near(point(get('Head')),head);
});

test('makeup prop transfers from the vanity to the hand and back',()=>{
  const product=get('Lipstick');
  update({...desk,action:'apply',target:'berry',progress:.25});
  assert.ok(product.visible);
  near(point(product),new Vector3(.32,.84,-1.97));
  update({...desk,action:'apply',target:'berry',progress:.5});
  assert.ok(point(product).distanceTo(point(get('RightHand')))<.115);
  assert.ok(point(product,0,.063,0).distanceTo(point(get('Head')))<.137);
  update({...desk,action:'apply',target:'berry',progress:.80});
  assert.ok(!product.visible);
});

test('all action paths keep finite transforms and fixed bone lengths',()=>{
  const actions=['walk','look','sit','stand','lie','sleep','wait','photo','text','read','pose','hair','dance',
    'pick_up','put_down','apply','remove','switch_lamp','open_closet','close_closet','change'];
  for(const action of actions)for(let i=0;i<=20;i++){
    const pos=['sit','stand','lie','sleep'].includes(action)?bed:
      ['open_closet','close_closet','change'].includes(action)?{x:1.92,z:-1.4,yaw:Math.PI}:desk;
    const posture=action==='lie'||action==='stand'?'sitting':action==='sleep'?'lying':'standing';
    update({...pos,action,posture,target:action==='change'?'rose':'coral',progress:i/20,distance:i*.13,
      phoneHeld:['photo','text','read','put_down','switch_lamp'].includes(action)},i/2);
    root.traverse(n=>assert.ok(n.matrixWorld.elements.every(Number.isFinite),action+' '+n.name));
    for(const side of ['Left','Right']){
      for(const [a,b,length] of [['Thigh','Shin',.429],['Shin','Foot',.415],['UpperArm','Forearm',.293],['Forearm','Hand',.264]]){
        const d=point(get(side+a)).distanceTo(point(get(side+b)));
        assert.ok(Math.abs(d-length)<1e-6,action+' '+side+a+' length '+d);
      }
    }
  }
});

// One triangle on a deliberately shorter skeleton exercises retargeting and
// replacement without redistributing a private mesh or any likeness.
function fixture(removeHead=false) {
  const nodes=[];
  function joint(name,translation,parent) {
    const id=nodes.push({name,translation})-1;
    if(parent!==undefined)(nodes[parent].children??=[]).push(id);
    return id;
  }
  const hips=joint('Pelvis',[0,.76,0]);
  joint(removeHead?'Unmapped':'Head',[0,.57,0],hips);
  for(const [l,sign] of [['L',1],['R',-1]]){
    const hip=joint('Thigh.'+l,[sign*.08,0,0],hips);
    const knee=joint('Shin.'+l,[0,-.37,0],hip);
    joint('Foot.'+l,[0,-.33,0],knee);
    const arm=joint('UpperArm.'+l,[sign*.144,.43,0],hips);
    const elbow=joint('Forearm.'+l,[0,-.26,0],arm);
    joint('Hand.'+l,[0,-.24,0],elbow);
  }
  const joints=nodes.map((_,i)=>i);
  const skin=nodes.push({name:'Fixture',skin:0,mesh:0})-1;
  const bytes=Buffer.concat([Buffer.from(new Float32Array([0,0,0,.1,0,0,0,.1,0]).buffer),
    Buffer.alloc(12),Buffer.from(new Float32Array([1,0,0,0,1,0,0,0,1,0,0,0]).buffer)]);
  const data={asset:{version:'2.0'},scene:0,scenes:[{nodes:[hips,skin]}],nodes,skins:[{joints,skeleton:hips}],
    meshes:[{primitives:[{attributes:{POSITION:0,JOINTS_0:1,WEIGHTS_0:2}}]}],
    buffers:[{byteLength:bytes.length,uri:'data:application/octet-stream;base64,'+bytes.toString('base64')}],
    bufferViews:[{buffer:0,byteOffset:0,byteLength:36},{buffer:0,byteOffset:36,byteLength:12},{buffer:0,byteOffset:48,byteLength:48}],
    accessors:[{bufferView:0,componentType:5126,count:3,type:'VEC3',min:[0,0,0],max:[.1,.1,0]},
      {bufferView:1,componentType:5121,count:3,type:'VEC4'},{bufferView:2,componentType:5126,count:3,type:'VEC4'}]};
  return 'data:model/gltf+json;base64,'+Buffer.from(JSON.stringify(data)).toString('base64');
}
test('retarget skin from measured joints and keep the active model after a failed swap',async()=>{
  globalThis.ProgressEvent??=class extends Event {};
  const b=buildBody(new Scene());
  const names=await b.loadModel(fixture());
  const pos=key=>point(b.root.getObjectByName(names[key]));
  b.update({x:1,z:-.35,yaw:.4,action:'wait'});
  assert.ok(Math.abs(pos('RightFoot').y-.061)<1e-5);
  b.update({x:1,z:-.35,yaw:.4,action:'text',phoneHeld:true,progress:.5});
  assert.ok(pos('LeftHand').distanceTo(point(b.phone))<.105);
  assert.ok(Math.abs(pos('LeftArm').distanceTo(pos('LeftForeArm'))-.26)<1e-6);
  const active=b.root.getObjectByName('Fixture');
  await assert.rejects(b.loadModel(fixture(true)),/Missing bone head/);
  assert.equal(b.root.getObjectByName('Fixture'),active);
  const incomplete=await new GLTFLoader().loadAsync(fixture());
  const missing={parts:()=>[],whole:['Surface'],wardrobe:{}};
  await assert.rejects(b.loadPortrait(incomplete,null,missing),/Missing Portrait mesh Surface/);
  assert.equal(b.root.getObjectByName('Fixture'),active);
  await b.loadModel(fixture(true),{head:'Unmapped'});
  assert.notEqual(b.root.getObjectByName('Fixture'),active);
});

// Opt in with PORTRAIT_PACK=/path/to/trusted/portrait.gz. The pack contains
// executable solver code and the owner's private model. Neither is in git.
test('Portrait renders the supplied rig, contacts, performances and outfits',
  {skip:!process.env.PORTRAIT_PACK},async()=>{
    const {readFile}=await import('node:fs/promises');
    const {gunzipSync}=await import('node:zlib');
    const pack=gunzipSync(await readFile(process.env.PORTRAIT_PACK));
    const m=12+pack.readUInt32LE(0),p=m+pack.readUInt32LE(4);
    assert.equal(p+pack.readUInt32LE(8),pack.length);
    const script=pack.toString('utf8',p).replaceAll('"three"',JSON.stringify(import.meta.resolve('three')));
    const kit=await import('data:text/javascript;base64,'+Buffer.from(script).toString('base64'));
    const bytes=(a,b)=>pack.buffer.slice(pack.byteOffset+a,pack.byteOffset+b);
    globalThis.ProgressEvent??=class extends Event {};
    globalThis.self??=globalThis;
    globalThis.createImageBitmap??=async()=>({width:1,height:1});
    const gltf=await new GLTFLoader().parseAsync(bytes(12,m),'');
    const body=buildBody(new Scene());
    let sim,waistGap;
    class MeasuredRig extends kit.Mechanics{
      constructor(...args){
        super(...args);sim=this;
        waistGap=this.fabric?.sheets?.find(s=>s.label==='Band')?.gap;
      }
    }
    await body.loadPortrait(gltf,bytes(m,p),{...kit,Mechanics:MeasuredRig});
    const model=gltf.scene,parts=kit.parts(model);
    const bone=name=>model.getObjectByName(name);
    const joint=name=>point(bone(name));
    const visible=()=>new Set(parts.filter(({o})=>o.visible).map(({k})=>k));
    const outfit=(key,hair='HairBraid')=>new Set([...kit.whole,hair,...kit.wardrobe[key]]);
    let clock=1;
    const render=state=>body.update(state,clock+=1/30);
    assert.equal(kit.segments.reduce((n,s)=>n+s.axes.length,0),81);
    assert.ok(bone('Surface_Expression').material.map);
    // Check the final solved bones, including cloth and the native joint pass.
    const dressed={outfit:'Stripe',silk:true};
    const orientation=name=>bone(name).getWorldQuaternion(bone(name).quaternion.clone());
    if(bone('Spine')&&bone('Chest')){
      render(dressed);
      const ankle=joint('FootR').y;
      const thighLength=joint('ShinR').distanceTo(joint('ThighR'));
      assert.ok(orientation('Pelvis').angleTo(orientation('Spine'))>.025);
      for(let i=0;i<=16;i++){
        const z=.46+i*.92/16;
        render({...dressed,action:'walk',moving:true,z,progress:.5,distance:z,
          walkSegment:{length:1.84,travel:z}});
        const step=Math.round(z/.46),side=step%2?'L':'R',sign=side==='L'?1:-1;
        near(joint('Foot'+side),new Vector3(.105*sign,ankle,.46*step));
        assert.ok(Math.abs(joint('ShinR').distanceTo(joint('ThighR'))-thighLength)<1e-6);
        if(i%8===0)assert.ok(sign*joint('Pelvis').x>.015,'weight over swing foot');
        if(i%8===4)assert.ok(orientation('Pelvis').y*orientation('Chest').y<0);
        assert.deepEqual(visible(),outfit('Stripe'));
      }
      render({...bed,...dressed});
      const feet=['FootL','FootR'].map(joint);
      for(const progress of [.12,.32,.5,.62]){
        render({...bed,...dressed,action:'sit',progress});
        near(joint('FootL'),feet[0]);
        near(joint('FootR'),feet[1]);
      }
      const seated={...bed,...dressed,posture:'sitting'};
      render(seated);
      const pelvis=orientation('Pelvis'),chest=orientation('Chest'),foot=joint('FootR');
      render({...seated,action:'look',progress:.5,yaw:.28});
      near(joint('FootR'),foot);
      assert.ok(pelvis.angleTo(orientation('Pelvis'))<1e-5);
      assert.ok(chest.angleTo(orientation('Chest'))>.4);
      render({...seated,action:'stand',progress:.57});
      near(joint('FootL'),feet[0]);
      near(joint('FootR'),feet[1]);
    }
    for(const key of ['Pink','Blush','Berry','Stripe','Ivory','Swim','Sport','Short','Studio']){
      render({outfit:key});
      assert.deepEqual(visible(),outfit(key));
    }
    const change={x:1.92,z:-1.4,yaw:Math.PI,outfit:'Pink',action:'change',target:'Stripe',hair:'HairLoose'};
    for(const progress of [.3,.45,.54,.55,.69,.72,.97]){
      render({...change,progress});
      if(body.fabricReady&&(progress===.55||progress===.72)){
        assert.equal(sim.lastReset,false,'exchanging one layer must preserve the other');
      }
      if(body.fabricReady&&progress>=.55&&progress<.72){
        assert.deepEqual(visible(),new Set([...kit.whole,'HairLoose','Tee','Band','Trousers']));
        const shirt=sim.list.find(item=>item.k==='Tee');
        const vertices=shirt.o.geometry.attributes.position.array;
        assert.ok(vertices.every(Number.isFinite));
        assert.ok(vertices.some((v,i)=>Math.abs(v-shirt.freeWorld[i]*.0024)>.015));
      }else assert.deepEqual(visible(),outfit(progress<.55?'Pink':'Stripe','HairLoose'));
      if(progress<=.55){
        const {x,y,z,angle}=closetPose(change.target,progress);
        const sleeve=new Vector3(x-.175*Math.cos(angle),y-.23,z+.175*Math.sin(angle));
        const hand=bone('Surface_HandL');
        let gap=Infinity;
        for(let i=0;i<hand.geometry.attributes.position.count;i+=8){
          const vertex=hand.getVertexPosition(i,new Vector3());
          gap=Math.min(gap,sleeve.distanceTo(hand.localToWorld(vertex)));
        }
        assert.ok(gap<.005,'Hand missed sleeve by '+gap+' metres');
      }
    }
    for(const progress of [.29,.54,.55,.94]){
      render({...desk,action:'hair',target:'HairBraid',hair:'HairLoose',outfit:'Berry',progress});
      assert.deepEqual(visible(),outfit('Berry',progress<.55?'HairLoose':'HairBraid'));
      for(const hand of ['HandL','HandR']){
        const distance=joint('Head').distanceTo(joint(hand));
        assert.ok(progress<.6?distance<.19:distance>.45);
      }
    }

    render({action:'wait'});
    const rest=joint('HandR'),gaze=point(body.eyes);
    const index=bone('Surface_HandR'),finger=index.geometry.attributes.position;
    const pose={action:'pose',target:'custom',progress:.5,joints:{
      Head:[10,-20,0],UpperArmR:[74,32,76],ForearmR:[60,-41],IndexR:[62,70,43,0]}};
    const before=finger.array.slice();
    render(pose);
    near(joint('HandR'),new Vector3(-.29,1.47,.234),.03);
    assert.ok(gaze.distanceTo(point(body.eyes))>.02);
    assert.ok(finger.array.some((v,i)=>Math.abs(v-before[i])>.02));
    render({...pose,joints:{Head:[10,-20,0]}});
    near(joint('HandR'),rest,.01);
    assert.ok(finger.array.every((v,i)=>Math.abs(v-before[i])<.01));
    let first;
    for(const target of ['Dance','Steps']){
      for(const progress of [0,.35,.75,1]){
        render({action:'dance',target,progress});
        if(progress===0||progress===1)near(joint('HandR'),rest,.01);
        else assert.ok(joint('HandR').distanceTo(rest)>.23);
        if(progress===.75){
          if(first)assert.ok(first.distanceTo(joint('Pelvis'))>.3);
          first=joint('Pelvis');
        }
        for(const foot of ['FootL','FootR'])assert.ok(joint(foot).y>.04);
      }
    }
    render({...bed,action:'sit',progress:1});
    near(joint('Pelvis'),new Vector3(bed.x-.454,.675,bed.z));
    render({...bed,posture:'sitting',action:'lie',progress:1});
    assert.ok(joint('Head').z<-1.6);

    // Measure the deformed fingertip itself, including skinning, against the
    // moving Android screen. This catches silent regressions in the hand IK.
    const [[,,start],[,,count]]=index.userData.ranges[0];
    for(const posture of ['standing','sitting']){
      for(const [progress,x,y] of [[.34,90,920],[.53,510,500],[.72,930,80]]){
        render({...bed,posture,action:'phone',target:'swipe',phoneHeld:true,progress,
          touch:{x:90,y:920,x2:930,y2:80}});
        const aim=new Vector3((x/1000-.5)*.069,(.5-y/1000)*.145,0);
        let distance=Infinity;
        for(let i=start;i<start+count;i++){
          const p=index.getVertexPosition(i,new Vector3());
          distance=Math.min(distance,body.screen.worldToLocal(index.localToWorld(p)).distanceTo(aim));
        }
        assert.ok(distance<.003,'Index pad missed glass by '+distance+' metres');
        assert.ok(joint('HandL').distanceTo(point(body.phone))<.11);
        assert.ok(body.eyes.worldToLocal(point(body.screen)).normalize().z<-.985);
      }
    }
    if(kit.dragPlane){
      assert.ok(body.fabricReady);
      if(waistGap){
        const fitted=sim.fabric.sheets.find(s=>s.label==='Band').gap;
        assert.notEqual(fitted,waistGap);
        assert.ok(fitted.some((v,i)=>v>waistGap[i]+2.9));
        assert.ok(fitted.every((v,i)=>waistGap[i]<0?v===waistGap[i]:
          v>=waistGap[i]+1.99&&v<=waistGap[i]+3.01));
      }
      const foundation=parts.find(item=>item.k==='Foundation').o;
      assert.equal(foundation.material.length,2);
      assert.ok(foundation.material.every(m=>!m.transparent&&m.opacity===1));
      assert.equal(foundation.material[1].map,null);
      const bands=[];
      model.traverse(o=>{if(o.userData.system==='Lace')bands.push(o)});
      assert.equal(bands.length,4);
      assert.deepEqual(new Set(bands.map(o=>o.parent.name)),new Set(['Surface','Foundation','CoveredL','CoveredR']));
      for(const band of bands){
        const {uv,position}=band.geometry.attributes;
        assert.equal(uv.count,position.count);
        assert.ok(uv.array.every(Number.isFinite)&&position.array.every(Number.isFinite));
        assert.equal(band.skeleton,band.parent.skeleton);
        assert.equal(band.morphTargetInfluences,band.parent.morphTargetInfluences);
        assert.ok(band.material.alphaTest>0);
        const v=Array.from({length:uv.count},(_,i)=>uv.getY(i));
        assert.ok(Math.min(...v)<.12&&Math.max(...v)>.9);
      }
      // Flex the knees and compare against the actual moving thigh seam.
      // The textile should stand just above the skin through the bend.
      const surface=bone('Surface'),legs=[bone('CoveredL'),bone('CoveredR')];
      const vertex=(o,i)=>o.localToWorld(o.getVertexPosition(i,new Vector3()));
      for(const progress of [0,.1,.5,.96,1]){
        render({...bed,action:'sit',posture:'standing',progress});
        // These are separate skinned meshes. Compare every shared vertex
        // after the pose, tissue and knee corrections have all run.
        for(let i=0;i<85;i++){
          near(vertex(surface,i),vertex(foundation,i<=42?10008-i:7724+i-42));
        }
        for(const [side,leg] of legs.entries()){
          for(let i=0;i<80;i++){
            near(vertex(leg,1520+i),vertex(foundation,5525+side*2242+i));
          }
        }
        if(progress===0){
          const hip=joint('Pelvis');
          for(const i of [6618,8860]){
            const depth=hip.x-vertex(foundation,i).x;
            assert.ok(depth>.085&&depth<.098,'side profile '+depth);
          }
          // Cover every row so a protrusion between the two probes is caught.
          let peak=0;
          for(let i=5525;i<foundation.geometry.attributes.position.count;i++)
            peak=Math.max(peak,hip.x-vertex(foundation,i).x);
          assert.ok(peak>.089&&peak<.1,'maximum standing depth '+peak);
        }
        for(const band of bands.filter(b=>b.parent.name.startsWith('Covered'))){
          const {uv}=band.geometry.attributes;
          const i=Array.from({length:uv.count},(_,i)=>i).find(i=>
            Math.abs(uv.getY(i)-.11)<.0001&&uv.getX(i)===0);
          const trim=band.localToWorld(band.getVertexPosition(i,new Vector3()));
          const seam=band.parent.localToWorld(band.parent.getVertexPosition(1520,new Vector3()));
          const gap=trim.distanceTo(seam);
          assert.ok(gap>.0002&&gap<.0012,'lace offset from skin '+gap);
        }
      }
      assert.equal(new Set(foundation.geometry.userData.sourceTriangles).size,foundation.geometry.index.count/3);
      const state={x:-.6,z:.3,yaw:.62,outfit:'Blush'};
      for(let n=0;n<5;n++)render(state);
      const camera=new PerspectiveCamera(39,1,.02,20);
      camera.position.copy(model.localToWorld(new Vector3(0,.95,1.45)));
      camera.lookAt(model.localToWorld(new Vector3(0,1,0)));
      camera.updateMatrixWorld();
      const shell=sim.weave.outer.garments[0];
      const cuff=shell.panels[1];
      const opening=()=>{
        const center=new Vector3();
        for(let i=0;i<cuff.w;i++)center.add(new Vector3().fromArray(shell.P,cuff.id(i,0)));
        return center.multiplyScalar(.0024/cuff.w);
      };
      const start=opening();
      const axis=model.worldToLocal(joint('ForearmL')).sub(model.worldToLocal(joint('HandL'))).normalize();
      const touch=(phase,distance=0)=>{
        const p=model.localToWorld(start.clone().addScaledVector(axis,distance)).project(camera);
        return body.fabric({id:7,phase,x:p.x,y:p.y},camera);
      };
      assert.ok(touch('start'));
      for(let n=1;n<=15;n++){
        assert.ok(touch('move',.166*Math.min(1,n/11)));
        render(state);
      }
      assert.ok(opening().sub(start).dot(axis)>.045,'cuff did not follow the projected grip');
      assert.ok(touch('end'));
      assert.ok(!body.fabricHeld&&!sim.contact15.pointer);
      let grasped=false;
      for(let n=0;n<=18;n++){
        render({...state,action:'adjust',target:'right_cuff',progress:n/18});
        if(sim.contact15.holds.L?.id==='outer')grasped=true;
      }
      assert.ok(grasped,'opposite hand missed the sleeve');
      assert.ok(!sim.contact15.holds.L,'hand did not release');
      // Measure the same captured particle from contact through the lift.
      // A crouch that never grips, or pulls the wrong leg, must fail.
      for(const [target,hands] of [['left_trouser_cuff','L'],['right_trouser_cuff','R'],
                                  ['both_trouser_cuffs','LR']]){
        const grips={};
        for(let n=0;n<=18;n++){
          render({...state,outfit:'Pink',action:'adjust',target,progress:n/18});
          for(const side of 'LR'){
            const hit=sim.contact15.holds[side];
            if(!hit)continue;
            assert.ok(hands.includes(side));
            assert.equal(hit.id,'pants');
            const {p,nl}=sim.weave.pants.current;
            assert.equal(hit.k<3*nl,side==='L');
            const y=p[hit.k+1];
            const grip=grips[side]??={k:hit.k,start:y,lift:0};
            if(grip.k===hit.k)grip.lift=Math.max(grip.lift,(y-grip.start)*.0024);
          }
        }
        for(const side of hands)assert.ok(grips[side]?.lift>.1,target+' missed '+side);
        assert.ok(!sim.contact15.holds.L&&!sim.contact15.holds.R);
      }
      if(kit.materialPoint){
        const trousers={...state,outfit:'Pink'};
        for(let i=0;i<6;i++)render(trousers);
        // Aim through the third ring up each shin. No member of either
        // patch may cross from one trouser panel to the other.
        for(const side of [0,1]){
          const {p,nl,old}=sim.weave.pants.current;
          const row=3*(side*nl+60);
          const center=()=>{
            const a=new Vector3();
            for(let j=0;j<20;j++)a.add(new Vector3().fromArray(p,row+3*j));
            return a.multiplyScalar(.0024/20);
          };
          const start=center(),axis=old[3*side+1].y.clone();
          const aim=start.clone().add(new Vector3(0,.26,0));
          camera.position.copy(model.localToWorld(aim.clone().add(new Vector3(side?-.28:.28,.1,1.46))));
          camera.lookAt(model.localToWorld(aim));
          camera.updateMatrixWorld();
          const pull=(phase,amount=0)=>{
            const q=model.localToWorld(start.clone().addScaledVector(axis,amount)).project(camera);
            return body.fabric({id:8,phase,x:q.x,y:q.y},camera);
          };
          assert.ok(pull('start'));
          const {hit}=sim.contact15.pointer;
          assert.equal(hit.id,'pants');
          assert.ok(hit.patch.length&&hit.patch.every(q=>Number(q.i>=3*nl)===side));
          for(let i=1;i<=10;i++){
            assert.ok(pull('move',i*.018));
            render(trousers);
          }
          assert.ok(center().sub(start).dot(axis)>.045);
          assert.ok(pull('end')&&!body.fabricHeld);
        }
        render({...trousers,action:'dance',target:'Dance',progress:49/299});
        assert.equal(sim.handFrame,49);
        const curled=finger.array.slice();
        render({...trousers,action:'dance',target:'Dance',progress:187/299});
        assert.equal(sim.handFrame,187);
        assert.ok(finger.array.some((v,i)=>Math.abs(v-curled[i])>.04));
      }
    }
  });

test('gaze follows the display and the tapping hand clears the view after a swipe',()=>{
  for(const action of ['read','photo'])for(const progress of [.55,1]){
    update({phoneHeld:true,action,progress},3.7);
    assert.ok(eyes.worldToLocal(point(screen)).normalize().z<-.985);
    assert.equal(get('RightPointer').visible,progress<1);
  }
});

test('room gesture uses the free hand and settles back without moving the phone',()=>{
  for(const posture of ['standing','sitting','lying']){
    const state={...bed,posture,phoneHeld:posture!=='lying'};
    update({...state,action:'wait'},1);
    const rest=point(get('RightHand')),lens=point(phone);
    update({...state,action:'style_room',progress:.5},1);
    assert.ok(rest.distanceTo(point(get('RightHand')))>.12);
    near(lens,point(phone));
    update({...state,action:'style_room',progress:1},1);
    near(rest,point(get('RightHand')));
  }
});

test('normalized Android gestures reach the glass in both postures',()=>{
  const pointer=get('RightPointer');
  const finger=()=>screen.worldToLocal(point(pointer,.024,.151,0));
  const at=(x,y)=>new Vector3((x/1000-.5)*.069,(.5-y/1000)*.145,.008);
  for(const posture of ['standing','sitting'])for(const yaw of [0,Math.PI/2,Math.PI]){
    const state={...bed,yaw,posture,action:'phone',phoneHeld:true};
    const touch={x:90,y:920,x2:930,y2:80};
    for(const [target,progress,x,y] of [
      ['tap',.5,90,920],['hold',.35,90,920],['hold',.71,90,920],
      ['swipe',.34,90,920],['swipe',.53,510,500],['swipe',.72,930,80],
    ]){
      update({...state,target,progress,touch},2.3);
      assert.ok(pointer.visible);
      near(finger(),at(x,y));
      assert.ok(eyes.worldToLocal(point(screen)).normalize().z<-.985);
      assert.ok(point(get('LeftHand')).distanceTo(point(phone))<.11);
    }
    update({...state,target:'swipe',progress:.79,touch},2.3);
    assert.ok(finger().z>.03);
    update({...state,target:'swipe',progress:1,touch},2.3);
    assert.ok(!pointer.visible);
    assert.ok(eyes.worldToLocal(point(screen)).normalize().z<-.985);
  }
});

test('other handset controls keep the live display and inspect uses only the supporting hand',()=>{
  const state={action:'phone',phoneHeld:true,progress:.5};
  const original=screen.material;
  for(const target of ['type','home','back','enter','delete','recent','open','browse','store','install','inspect']){
    update({...state,target},1.6);
    assert.equal(get('RightPointer').visible,target!=='inspect');
    assert.equal(screen.material,original);
    assert.equal(screen.parent,phone);
    assert.ok(eyes.worldToLocal(point(screen)).normalize().z<-.985);
    root.traverse(n=>assert.ok(n.matrixWorld.elements.every(Number.isFinite),target+' '+n.name));
  }
  update({...state,target:'tap',phoneHeld:false},1.6);
  assert.ok(!get('RightPointer').visible);
  near(point(phone),new Vector3(-.1,.786,-2.04));
});
