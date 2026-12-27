// Same-fabric cross-method check. Rui Miguel et al. (2020), Tables 1–2,
// DOI 10.18502/keg.v5i6.7060. Keep KES and FAST results separate.
import {panel} from '../web/textile_mesh.js';
import {constraints,stepCloth} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';

const ramp=process.argv[3]==='ramp';
const jaw=process.argv[4]==='jaw';
// Static, inextensible planar strip. This is a numerical check on the
// fixture independent of XPBD. Integrate from the free tip to the jaw
// using normalised distance t. phi'' = -load t cos(phi), phi'(0)=0,
// phi(1)=0. Shoot for the tip tangent and report the *chord* angle.
function strip(load){
  const dt=1/1024;
  let lo=0,hi=Math.PI/2,x,y;
  for(let k=0;k<48;k++){
    const angle=(lo+hi)/2;
    let phi=angle,v=0;
    x=y=0;
    for(let t=0;t<1;t+=dt){
      const mid=phi+v*dt/2;
      x+=Math.cos(mid)*dt;y+=Math.sin(mid)*dt;
      phi+=dt*(v-load*t*Math.cos(phi)*dt/2);
      v-=dt*load*(t+dt/2)*Math.cos(mid);
    }
    if(phi>0)hi=angle;else lo=angle;
  }
  return Math.atan2(y,x)*180/Math.PI;
}
const fabrics=[
  {name:'single', density:.34, thickness:.000767, KES:[16.01,14.03], FAST:[.3,.4], C:[4.4,4.8]},
  {name:'double', density:.34, thickness:.001162, KES:[36.36,23.16], FAST:[.6,.4], C:[5.7,4.8]},
];
function hang(sample,axis,n,hz,passes){
  const {density,thickness,C}=sample, source=process.argv[2]??'KES';
  if(!['KES','FAST'].includes(source))throw Error('Choose KES or FAST');
  const B=sample[source];
  // Use provisional cotton in-plane and rate terms. FAST rigidity
  // is a same-method control, derived from bending length.
  const material=structuredClone(PRESETS.cotton);
  Object.assign(material,{density,thickness,name:sample.name});
  // Unknown coupling. Use the same uncoupled assumption as the KES
  // coupons. Copying absolute cotton coupling can make FAST indefinite.
  material.response.bending=[[1e-6*B[0],0,0],[0,1e-6*B[1],0],
    [0,0,.25e-6*Math.sqrt(B[0]*B[1])]];
  const overhang=2*C[axis]*.001, pitch=overhang/n, size=overhang+pitch;
  const stripDeg=strip(density*9.81*overhang**3/(1e-6*B[axis]));
  const m=panel({id:'coupon',material,width:axis ? .025 : size,length:axis?size:.025,
    pitch:pitch*(1+1e-10),center:[0,1,0]});
  const grips=[], tip=[];
  for(let i=0;i<m.p.length;i++){
    if(m.uv[i][axis]<=pitch*1.01)
      grips.push({id:m.id,uv:m.uv[i],goal:m.p[i].clone(),stiffnessNPerM:1e5});
    if(m.uv[i][axis]>.99*size)tip.push(i);
  }
  // A rigid jaw prescribes the tangent at the boundary. The centroid
  // of the first free segment is half a pitch from that tangent. Use
  // the half-width dual cell there only, without changing fabric B.
  // Keep the original two-row grip available as a separate control.
  let jawEdges=0;
  if(jaw){
    for(const h of constraints(m).bends){
      const onEdge=i=>Math.abs(m.uv[i][axis]-pitch)<1e-10;
      if(onEdge(h.a)&&onEdge(h.b)){h.k*=2;jawEdges++;}
    }
    if(jawEdges!==tip.length-1)throw Error('Clamp boundary does not span coupon');
  }
  const dt=1/hz;
  const seconds=ramp?1:.1;
  for(let i=0;i<hz*seconds;i++){
    // Remove the initial shock for the slower experiment. Full gravity
    // over the entire second half. Report motion, even on a near match.
    const fraction=ramp?.5*(1-Math.cos(Math.min(1,2*(i+1)*dt)*Math.PI)):1;
    stepCloth([m],[],[],grips,{dt,passes,gravity:9.81*fraction});
  }
  const distance=i=>(axis?m.p[i].z:m.p[i].x)+size/2-pitch;
  const angles=tip.map(i=>Math.atan2(1-m.p[i].y,distance(i))*180/Math.PI);
  const angleDeg=angles.reduce((a,b)=>a+b)/angles.length;
  const maxSpeedMPerS=Math.max(...m.p.map((p,i)=>p.distanceTo(m.prev[i])/(m.stepSeconds??dt)));
  return {source,ramp,jaw,jawEdges,seconds,name:sample.name,axis:axis?'weft':'warp',n,hz,passes,overhangMm:1000*overhang,
    angleDeg,stripDeg,targetDeg:41.5,maxSpeedMPerS,maxClampErrorM:Math.max(...grips.map(g=>g.slipM)),
    impliedFastLengthMm:1000*Math.cbrt(B[axis]*1e-6/(9.81*density)),targetLengthMm:C[axis]};
}
if(process.argv[2]==='reference'){
  for(const sample of fabrics)for(let axis=0;axis<2;axis++){
    const load=sample.density*9.81*(.002*sample.C[axis])**3/1e-6;
    console.log(JSON.stringify({name:sample.name,axis:axis?'weft':'warp',
      kesDeg:strip(load/sample.KES[axis]),fastDeg:strip(load/sample.FAST[axis]),
      fromLengthDeg:strip(8)}));
  }
}else for(const sample of fabrics)for(let axis=0;axis<2;axis++)
  for(const args of ramp?[[4,360,16],[5,360,16]]:[[4,180,16],[4,360,16],[4,1440,64],[5,1440,64]])
    console.log(JSON.stringify(hang(sample,axis,...args)));
