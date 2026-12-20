import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Scene} from 'three';
import {buildBedroom} from '../web/bedroom.js';

// Exercise the same Three meshes, materials and lights as the browser.
// Only skip painting the static canvas textures in Node.
function bedroom(lite){
  const gradient=()=>({addColorStop(){}});
  const ctx={createLinearGradient:gradient,createRadialGradient:gradient};
  for(const name of ['beginPath','bezierCurveTo','ellipse','fill','fillRect','lineTo',
      'moveTo','quadraticCurveTo','rotate','scale','stroke','translate']) ctx[name]=()=>{};
  globalThis.document={createElement:()=>({getContext:()=>ctx})};
  try {
    return buildBedroom(new Scene(),{domElement:{dataset:{lite:String(lite)}},shadowMap:{}});
  } finally {
    delete globalThis.document;
  }
}

for(const lite of [false,true]){
  test('Room surfaces blend in linear RGB, restore and reuse batches (lite='+lite+')',t=>{
    const {root,update,dispose}=bedroom(lite);
    t.after(dispose);
    const buffers=[],materials=[];
    root.traverse(o=>{
      if(o.geometry?.attributes.color) buffers.push(o.geometry.attributes.color);
      if(o.material) materials.push(o.material);
    });
    const rug=materials.find(m=>m.name==='Rug');
    const original=buffers.map(b=>b.array.slice());
    for(const key of ['walls','paneling','bedding','curtains']){
      const roomTarget={[key]:'#0000ff'};
      const versions=buffers.map(b=>b.version);
      update({room:roomTarget});
      const i=buffers.findIndex((b,i)=>b.version!==versions[i]);
      assert.ok(i>=0,key);
      const buffer=buffers[i],version=buffer.version;
      const j=buffer.array.findIndex((value,j)=>Math.abs(value-original[i][j])>.1);
      assert.ok(j>=0,key);
      const end=buffer.array[j];
      update({room:{...roomTarget}});
      assert.equal(buffer.version,version,'unchanged settings avoid GPU uploads');
      update({action:'style_room',progress:.5,roomTarget});
      assert.ok(Math.abs(buffer.array[j]-(end+original[i][j])/2)<1e-6,key);
      update({room:{[key]:'original'}});
      assert.deepEqual(buffer.array,original[i]);
    }
    update({room:{rug:'#00ff00'}});
    assert.equal(rug.color.r,0);
    assert.ok(rug.color.g>0);
    update({});
    assert.equal(rug.color.getHex(),0xffffff);
  });

  test('Room lights, master switch and window control (lite='+lite+')',t=>{
    const {root,update,dispose}=bedroom(lite);
    t.after(dispose);
    const points=[],sun=root.getObjectByName('window'),bulbs=[];
    root.traverse(o=>{
      if(o.isPointLight) points.push(o);
      if(o.material?.name.endsWith(' bulbs')) bulbs.push(o.material);
    });
    const room={ceiling:70,ceilingColor:'#ff0000',vanity:0,vanityColor:'#00ff00',
      string:35,stringColor:'#0000ff',daylight:0};
    const on={lamp:true,room};
    update(on);
    assert.deepEqual(new Set(points.map(l=>l.name)),new Set(['ceiling','vanity','string']));
    for(const l of points){
      assert.equal('#'+l.color.getHexString(),room[l.name+'Color']);
      assert.equal(l.intensity>0,l.name!=='vanity');
    }
    assert.equal(bulbs.find(m=>m.name==='vanity bulbs').emissiveIntensity,0);
    assert.equal(bulbs.find(m=>m.name==='string bulbs').emissive.getHex(),0x0000ff);
    assert.equal(sun.intensity,0);
    const ceiling=root.getObjectByName('ceiling'),power=ceiling.intensity;
    update({...on,action:'switch_lamp',progress:.5});
    assert.equal(ceiling.intensity,power);
    update({...on,action:'switch_lamp',progress:.51});
    assert.ok(points.every(l=>l.intensity===0));
    assert.ok(bulbs.every(m=>m.emissiveIntensity===0));
    update({...on,action:'style_room',roomTarget:{...room,ceilingColor:'#0000ff'},
      lampTarget:false,progress:.5});
    assert.equal(ceiling.intensity,power/2);
    assert.deepEqual(ceiling.color.toArray(),[.5,0,.5]);
    update({hour:14});
    const full=sun.intensity;
    update({hour:22});
    assert.ok(sun.intensity>0 && sun.intensity<full);
  });
}
