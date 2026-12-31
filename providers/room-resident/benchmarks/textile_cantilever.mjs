// Same-fabric cross-method check. Rui Miguel et al. (2020), Tables 1–2,
// DOI 10.18502/keg.v5i6.7060. Keep KES and FAST results separate.
import {panel} from '../web/textile_mesh.js';
import {constraints,stepCloth} from '../web/textile_physics.js';
import {shellEnergy} from '../web/textile_shell.js';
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
// Ancutiene et al., Materials Science 16 (2010), Tables 1-2. No
// regressions trained on these fabrics are used. B is in micro N m.
const outerwear=[
  {name:'ST8', density:.251, KES:[30.01,22.48], FAST:[25,18.58]},
  {name:'ST10',density:.244, KES:[17.93,11.57], FAST:[17.11,11.19]},
  {name:'SM',  density:.211, KES:[12.85,8.22],  FAST:[10.60,7.62]},
  {name:'R',   density:.398, KES:[73.53,41.34], FAST:[55.64,32.20]},
];

function crossMethod(sample,axis){
  // SI conversions are explicit to distinguish the length c from the
  // actual overhang 2c. Use the paper's g for its unit round trip.
  const {density,KES,FAST,C}=sample;
  const weight=density*9.807;
  const length=B=>1e3*Math.cbrt(B*1e-6/weight);
  const c=C?C[axis]:length(FAST[axis]);
  const fromLength=weight*(c*.001)**3*1e6;
  return {name:sample.name,axis:axis?'weft':'warp',lengthSource:C?'reported':'derived from FAST',
    fastLengthMm:c,kesLengthMm:length(KES[axis]),fastMicroNm:FAST[axis],kesMicroNm:KES[axis],
    fromLengthMicroNm:fromLength,rigidityDifferencePercent:100*(KES[axis]/FAST[axis]-1),
    kesChordDeg:strip(8*fromLength/KES[axis])};
}

function rigidJaw(shell,axis,pitch){
  let count=0;
  for(const h of shell.bends){
    const onEdge=i=>Math.abs(shell.m.uv[i][axis]-pitch)<1e-10;
    if(onEdge(h.a)&&onEdge(h.b)){h.k*=2;count++;}
  }
  return count;
}

// One-dimensional static fixture control using the actual shell's discrete
// energy. Restrict the strip to parallel, inextensible rows and take the
// moment balance of each segment. The last row carries half a cell of
// mass. The first hinge spans half a pitch to the horizontal tangent.
// No claim of unconstrained 3D equilibrium follows from this test.
function checkJaw(sample,axis,n,source){
  const width=.025, L=.002*sample.C[axis], pitch=L/n, size=L+pitch;
  const D=sample[source][axis]*1e-6;
  const load=sample.density*9.81*L**3/D;
  const angles=new Float64Array(n);
  let lo=0,hi=Math.PI/2;
  for(let k=0;k<52;k++){
    let phi=(lo+hi)/2, moment=0;
    for(let i=n-1;i>=0;i--){
      angles[i]=phi;
      moment+=load*(n-i-.5)*Math.cos(phi)/n**3;
      phi-=i?moment:moment/2;
    }
    if(phi>0)hi=angles[n-1];else lo=angles[n-1];
  }
  // Across the width the shape is translationally invariant. Use two
  // intervals there for this restricted energy check regardless of n.
  const material=couponMaterial(sample,source);
  // Build the desired regular chart without changing the workshop mesher.
  // panel chooses one pitch for both axes. Reuse it on a narrow chart
  // then dilate the undeformed transverse coordinate before making a shell.
  const chart=panel({id:'jaw',material,width:axis?2*pitch:size,length:axis?size:2*pitch,
    pitch:pitch*(1+1e-10),center:[0,0,0]});
  chart[axis?'width':'length']=width;
  for(const uv of chart.uv)uv[1-axis]*=width/(2*pitch);
  const shell=constraints(chart);
  if(rigidJaw(shell,axis,pitch)!==2)throw Error('Missing jaw hinge');
  let x=0,y=0,bendingJ=0,gravityJ=0;
  const rows=[[-pitch,0],[0,0]];
  for(let i=0;i<n;i++){
    const theta=angles[i];
    bendingJ+=.5*width*D/pitch*(i?1:2)*(theta-(angles[i-1]??0))**2;
    x+=pitch*Math.cos(theta); y-=pitch*Math.sin(theta);
    gravityJ+=sample.density*9.81*width*pitch*(i===n-1 ? .5 : 1)*y;
    rows.push([x,y]);
  }
  chart.uv.forEach((uv,i)=>{
    const [a,b]=rows[Math.round(uv[axis]/pitch)],v=uv[1-axis];
    chart.p[i].set(axis?v:a,b,axis?a:v);
    chart.prev[i].copy(chart.p[i]);
  });
  const energy=shellEnergy(shell,1/45);
  return {name:sample.name,axis:axis?'weft':'warp',source,n,
    discreteDeg:Math.atan2(-y,x)*180/Math.PI,continuumDeg:strip(load),
    membraneJ:energy.membraneJ,bendingErrorJ:energy.bendingJ-bendingJ,
    gravityErrorJ:energy.gravityJ-gravityJ};
}
function couponMaterial(sample,source){
  const {density,thickness}=sample;
  const B=sample[source];
  const material=structuredClone(PRESETS.cotton);
  Object.assign(material,{density,thickness,name:sample.name});
  material.response.bending=[[1e-6*B[0],0,0],[0,1e-6*B[1],0],
    [0,0,.25e-6*Math.sqrt(B[0]*B[1])]];
  return material;
}
function hang(sample,axis,n,hz,passes){
  const {density,C}=sample, source=process.argv[2]??'KES';
  if(!['KES','FAST'].includes(source))throw Error('Choose KES or FAST');
  const B=sample[source];
  // Use provisional cotton in-plane and rate terms. FAST rigidity
  // is a same-method control, derived from bending length.
  const material=couponMaterial(sample,source);
  // Retain the uncoupled bending assumption for both control runs.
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
    jawEdges=rigidJaw(constraints(m),axis,pitch);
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
if(process.argv[5]==='sweeps'){
  for(const passes of [16,32,64,128])
    console.log(JSON.stringify(hang(fabrics[0],0,4,360,passes)));
}else if(process.argv[2]==='methods'){
  for(const sample of [...fabrics,...outerwear])for(let axis=0;axis<2;axis++)
    console.log(JSON.stringify(crossMethod(sample,axis)));
}else if(process.argv[2]==='boundary'){
  for(const sample of fabrics)for(let axis=0;axis<2;axis++)for(const source of ['KES','FAST'])
    for(const n of [4,5,8,16,32,64])console.log(JSON.stringify(checkJaw(sample,axis,n,source)));
}else if(process.argv[2]==='reference'){
  for(const sample of fabrics)for(let axis=0;axis<2;axis++){
    const load=sample.density*9.81*(.002*sample.C[axis])**3/1e-6;
    console.log(JSON.stringify({name:sample.name,axis:axis?'weft':'warp',
      kesDeg:strip(load/sample.KES[axis]),fastDeg:strip(load/sample.FAST[axis]),
      fromLengthDeg:strip(8)}));
  }
}else for(const sample of fabrics)for(let axis=0;axis<2;axis++)
  for(const args of ramp?[[4,360,16],[5,360,16]]:[[4,180,16],[4,360,16],[4,1440,64],[5,1440,64]])
    console.log(JSON.stringify(hang(sample,axis,...args)));
