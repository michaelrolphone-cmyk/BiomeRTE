import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Box3,Scene,Vector3} from 'three';
import {buildBedroom} from '../web/bedroom.js';
import catalog from '../web/objects.json' with {type:'json'};

function bedroom(lite){
  const gradient=()=>({addColorStop(){}});
  const ctx={createLinearGradient:gradient,createRadialGradient:gradient};
  for(const name of ['beginPath','bezierCurveTo','ellipse','fill','fillRect','lineTo',
      'moveTo','quadraticCurveTo','rotate','scale','stroke','translate'])ctx[name]=()=>{};
  globalThis.document={createElement:()=>({getContext:()=>ctx})};
  try{return buildBedroom(new Scene(),{domElement:{dataset:{lite:String(lite)}},shadowMap:{}})}
  finally{delete globalThis.document}
}
for(const lite of [false,true]){
  test('Hairbrush is an independently movable physical paddle with matching native dimensions, lite='+lite,t=>{
    const room=bedroom(lite);t.after(room.dispose);
    const brush=room.root.getObjectByName(catalog.hairbrush.name);
    const makeup=room.root.getObjectByName(catalog.brush.name);
    assert.ok(brush&&makeup&&brush!==makeup);
    assert.equal(brush.userData.roomObject,'hairbrush');
    const bounds=new Box3().setFromObject(brush),size=bounds.getSize(new Vector3());
    assert.ok(Math.abs(size.x-catalog.hairbrush.size[0])<.004);
    assert.ok(Math.abs(size.y-catalog.hairbrush.size[1])<.004);
    assert.ok(Math.abs(size.z-catalog.hairbrush.size[2])<.006);
    assert.ok(Math.abs(bounds.min.y-.780)<.004,'brush back touches native work surface');
    let vertices=0;brush.traverse(x=>{if(x.isMesh)vertices+=x.geometry.attributes.position.count});
    assert.ok(vertices>500,'distinct handle, head, bristle geometry');
    const original=makeup.position.clone(),goal=[.817,.023,1.113,.32,1.1];
    room.update({room:{},lamp:true,hour:12,objects:{hairbrush:goal}});
    assert.deepEqual(brush.position.toArray(),goal.slice(0,3));
    assert.equal(brush.rotation.y,goal[3]);assert.equal(brush.rotation.x,goal[4]);
    assert.ok(makeup.position.distanceTo(original)<1e-9);
  });
}
