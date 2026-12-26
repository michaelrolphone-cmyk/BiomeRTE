import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import catalog from '../web/objects.json' with {type:'json'};
import {expandWardrobe,ensureWardrobeCombination,outfitSlots,wardrobeFinish} from '../web/garments.js';
import {buildBody} from '../web/body.js';
import {loadRig} from '../train_movement.mjs';

const entries=Object.values(catalog).filter(o=>o.look);
const original={
  Pink:['Top','Band','Trousers'],Blush:['Pullover','Lime'],Berry:['BerryTop','Cargo'],
  Stripe:['Tee','Denim'],Ivory:['Ivory','DarkPants'],Swim:['Swim'],Sport:['Sport'],
  Short:['Top','Band','Shorts'],Studio:['Base']
};

test('twenty complete looks reuse the enrolled patterns and survive rebinding',()=>{
  const wardrobe=expandWardrobe(structuredClone(original));
  const first=structuredClone(wardrobe);
  expandWardrobe(wardrobe);
  assert.deepEqual(wardrobe,first);
  assert.equal(entries.length,20);
  for(const {outfit,look:{top,bottom,colors}} of entries){
    assert.deepEqual(outfitSlots(outfit),{top,bottom,custom:true});
    const expected=top===bottom?original[top]:[original[top][0],...original[bottom].slice(1)];
    assert.deepEqual(wardrobe[outfit],expected);
    assert.ok(!wardrobe['Custom~'+outfit+'~Pink']); // lazily enrolled when selected
    assert.ok(colors.every(c=>/^#[a-f0-9]{6}$/i.test(c)));
  }
  assert.equal(new Set(entries.map(e=>e.look.colors.join())).size,20);
  for(const [name,parts] of Object.entries(original))assert.deepEqual(wardrobe[name],parts);
});

test('recoloring is local and reversible even when two looks use the same panels',()=>{
  const material=new T.MeshStandardMaterial();
  const g=new T.PlaneGeometry(.2,.3,5,6).translate(0,1.15,0);
  const o=new T.Mesh(g,material),other=new T.Mesh(new T.PlaneGeometry(),material);
  const source=g.attributes.position.array.slice();
  const update=wardrobeFinish(new T.Group(),[{o,cloth:true,source,k:'Swim'}],{});
  const inks=[];
  for(const {outfit} of entries.filter(e=>e.look.top==='Swim')){
    update(outfit);
    assert.notEqual(o.material,material);
    assert.equal(other.material,material);
    inks.push(g.attributes.color.array.slice());
    assert.ok(inks.at(-1).every(Number.isFinite));
  }
  assert.equal(inks.length,3);
  assert.notDeepEqual(inks[0],inks[1]);
  assert.notDeepEqual(inks[1],inks[2]);
  update('Swim');
  assert.equal(o.material,material);
  assert.equal(g.attributes.color,undefined);
  assert.deepEqual(g.attributes.position.array,source);
});

test('enrolled Portrait wears every new preset and restores the original clothing',
  {skip:!process.env.PORTRAIT_PACK},async()=>{
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new T.Scene());
    await body.loadPortrait(gltf,physics,kit);
    const parts=kit.parts(gltf.scene).filter(p=>Object.values(original).flat().includes(p.k));
    const materials=parts.map(p=>[p.o.material,p.o.geometry.attributes.color]);
    let clock=1;
    const step=(outfit,action='wait')=>body.update({outfit,action,target:'Steps',progress:.32,
      silk:true,posture:'standing'},clock+=1/30);
    for(const {outfit,look} of entries){
      step(outfit);
      if(look.leg==='skirt'){
        const panel=gltf.scene.getObjectByName('Pleated overskirt');
        const {widthSegments:cols,heightSegments:rows}=panel.geometry.parameters;
        const p=panel.geometry.attributes.position;
        const point=i=>new T.Vector3().fromBufferAttribute(p,i);
        for(let r=0;r<=rows;r++)for(let c=0;c<cols;c++){
          const i=r*(cols+1)+c;
          const edge=point(i).distanceTo(point(i+1));
          assert.ok(edge>.00001&&edge<.09,outfit+' uneven pleat '+edge);
        }
      }
      step(outfit,'dance');
      const visible=parts.filter(p=>p.o.visible);
      assert.deepEqual(new Set(visible.map(p=>p.k)),new Set(kit.wardrobe[outfit]),outfit);
      assert.ok(visible.some(p=>p.o.material!==materials[parts.indexOf(p)][0]),outfit);
      const skirt=gltf.scene.getObjectByName('Pleated overskirt');
      const sleeves=['L','R'].map(side=>gltf.scene.getObjectByName('T-shirt sleeve '+side));
      assert.equal(!!skirt?.visible,look.leg==='skirt',outfit);
      for(const sleeve of sleeves)assert.equal(!!sleeve?.visible,look.cut==='tee',outfit);
      for(const o of [...visible.map(p=>p.o),skirt,...sleeves].filter(o=>o?.visible)){
        const {position,color}=o.geometry.attributes;
        assert.ok(position.array.every(Number.isFinite),outfit+' finite geometry');
        assert.ok(!color||color.array.every(Number.isFinite),outfit+' finite color');
        o.geometry.computeBoundingBox();
        const {min,max}=o.geometry.boundingBox;
        assert.ok(min.y>-.65&&max.y<2.45,outfit+' '+o.name+' vertical bounds '+min.y+'..'+max.y);
      }
    }
    step('Pink');
    parts.forEach(({o},i)=>{
      assert.equal(o.material,materials[i][0]);
      assert.equal(o.geometry.attributes.color,materials[i][1]);
    });
  });

test('real styled separates preserve actual authored slots, materials and geometry',
  {skip:!process.env.PORTRAIT_PACK},async()=>{
    const {gltf,physics,kit}=await loadRig(process.env.PORTRAIT_PACK);
    const body=buildBody(new T.Scene());await body.loadPortrait(gltf,physics,kit);
    const parts=kit.parts(gltf.scene);
    let clock=1;
    function step(outfit){body.update({outfit,action:'wait',target:'',progress:0,silk:true,posture:'standing'},clock+=1/30);}
    for(const [outfit,want,hidden] of [
      ['Custom~OatmealSweaterJeans~LagoonCropSkirt',['Pullover','Lime'],[]],
      ['Custom~VintageTeeJeans~HarborTankJeans',['Tee','DarkPants'],[]],
      ['Custom~SprintTrackSet~StudioMintAthleticSet',['Sport','Base'],['Sport_solid|0','Base|0']],
      ['Custom~HarborTankJeans~SprintTrackSet',['Ivory','Sport'],['Sport|0']],
      ['Custom~StudioMintAthleticSet~LagoonCropSkirt',['Base','Lime'],['Base_solid|0']]
    ]){
      step(outfit);step(outfit);
      assert.ok(kit.wardrobe[outfit],outfit);
      for(const k of want)assert.ok(parts.some(p=>p.k===k&&p.o.visible),outfit+' missing '+k);
      for(const id of hidden)assert.ok(parts.some(p=>p.id===id&&!p.o.visible),outfit+' duplicate '+id);
      const visible=parts.filter(p=>want.includes(p.k)&&p.o.visible);
      for(const item of visible){assert.ok(item.o.geometry.attributes.position.array.every(Number.isFinite));assert.ok(item.o.geometry.attributes.color?.array.every(Number.isFinite))}
      assert.equal(!!gltf.scene.getObjectByName('Pleated overskirt')?.visible,outfit.endsWith('LagoonCropSkirt'));
      assert.equal(!!gltf.scene.getObjectByName('T-shirt sleeve L')?.visible,outfit.startsWith('Custom~VintageTeeJeans'));
    }
    step('Pink');
    assert.ok(parts.some(p=>p.k==='Top'&&p.o.visible));
  });
