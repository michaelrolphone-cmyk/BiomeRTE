// Same-fabric cross-method check. Rui Miguel et al. (2020), Tables 1–2,
// DOI 10.18502/keg.v5i6.7060. Keep KES and FAST results separate.
import {panel} from '../web/textile_mesh.js';
import {stepCloth} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';

const fabrics=[
  {name:'single', density:.34, thickness:.000767, B:[16.01,14.03], C:[4.4,4.8]},
  {name:'double', density:.34, thickness:.001162, B:[36.36,23.16], C:[5.7,4.8]},
];
function hang(sample,axis,n,hz,passes){
  const {density,thickness,B,C}=sample;
  // Copy provisional in-plane and rate terms, replacing *only* the fields
  // measured for these specimens. No FAST calibration of bending stiffness.
  const material=structuredClone(PRESETS.cotton);
  Object.assign(material,{density,thickness,name:sample.name});
  material.response.bending[0][0]=1e-6*B[0];
  material.response.bending[1][1]=1e-6*B[1];
  const overhang=2*C[axis]*.001, pitch=overhang/n, size=overhang+pitch;
  const m=panel({id:'coupon',material,width:axis ? .025 : size,length:axis?size:.025,
    pitch:pitch*(1+1e-10),center:[0,1,0]});
  const grips=[], tip=[];
  for(let i=0;i<m.p.length;i++){
    if(m.uv[i][axis]<=pitch*1.01)
      grips.push({id:m.id,uv:m.uv[i],goal:m.p[i].clone(),stiffnessNPerM:1e5});
    if(m.uv[i][axis]>.99*size)tip.push(i);
  }
  const dt=1/hz;
  for(let i=0;i<hz/10;i++)stepCloth([m],[],[],grips,{dt,passes});
  const distance=i=>(axis?m.p[i].z:m.p[i].x)+size/2-pitch;
  const angles=tip.map(i=>Math.atan2(1-m.p[i].y,distance(i))*180/Math.PI);
  const angleDeg=angles.reduce((a,b)=>a+b)/angles.length;
  const maxSpeedMPerS=Math.max(...m.p.map((p,i)=>p.distanceTo(m.prev[i])/(m.stepSeconds??dt)));
  return {name:sample.name,axis:axis?'weft':'warp',n,hz,passes,overhangMm:1000*overhang,
    angleDeg,targetDeg:41.5,maxSpeedMPerS,maxClampErrorM:Math.max(...grips.map(g=>g.slipM)),
    impliedFastLengthMm:1000*Math.cbrt(B[axis]*1e-6/(9.81*density)),targetLengthMm:C[axis]};
}
for(const sample of fabrics)for(let axis=0;axis<2;axis++)
  for(const args of [[4,180,16],[4,360,16],[4,1440,64],[5,1440,64]])
    console.log(JSON.stringify(hang(sample,axis,...args)));
