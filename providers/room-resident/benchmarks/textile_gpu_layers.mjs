// Same calibrated two-sleeve, two-seam moving contact as textile_parity.
import {V,pack} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {authoredTube} from '../web/textile_shell.js';
import {H,capsule,describeCollider} from '../web/room_fabric.js';

function sleeve(id,material,radius){
  const xyz=[];
  for(let row=0;row<=6;row++)for(let col=0;col<24;col++){
    const angle=2*Math.PI*col/24;
    xyz.push(radius*Math.sin(angle),.94-.18*(row/6),radius*Math.cos(angle));
  }
  const {m}=authoredTube(xyz,24,6,[1,1,1],1,material);
  m.p=m.referenceP.map(p=>p.clone());m.prev=m.p.map(p=>p.clone());
  return Object.assign(m,{id,root:id,revision:0,stepSeconds:H});
}
const meshes=[sleeve('under',PRESETS.jersey,.055),sleeve('over',PRESETS.cotton,.05561)];
const seams=[0,12].map(u=>({a:{id:'under',uv:[u,0]},b:{id:'over',uv:[u,0]},slack:.00061}));
const a=i=>V(.0008*Math.sin(.4*i),.94-.26,0), b=i=>V(.0008*Math.sin(.4*i),.94,0);
const inputs=Array.from({length:4},(_,i)=>({
  bodyFrame:'layers-'+i,dt:H,handles:[],
  shapes:[describeCollider(capsule('body',a(i+1),b(i+1),.0541,a(i),b(i)))]
}));
console.log(JSON.stringify({asset:{meshes:meshes.map(m=>pack(m)),seams},inputs,
  vertices:meshes.reduce((n,m)=>n+m.p.length,0),faces:meshes.reduce((n,m)=>n+m.faces.length,0)}));
