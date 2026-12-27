// Evaluate the runtime material law separately from mesh and solver error.
// Compare the memoryless baseline, a per-axis cyclic fit and the prediction
// made when only the other axis supplies measured return energy (RT).
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {PRESETS} from '../web/textile_presets.js';
import {panel} from '../web/textile_mesh.js';
import {responseAt, directionalBending, makeShell, shellEnergy} from '../web/textile_shell.js';
import {replay} from './textile_history.mjs';

const raw=spawnSync(process.env.PYTHON||'python3',
  ['-c','import json,textile_materials as t; print(json.dumps(t.KES))'],
  {cwd:fileURLToPath(new URL('..',import.meta.url)),encoding:'utf8'});
if(raw.status!==0)throw Error(raw.error||raw.stderr);

// Prescribed kinematics isolate discretization error from integration and
// physical response. The free outer half-cells have no bending hinges.
function coupon(material, axis, strain, n) {
  const side=.1, pitch=side/n, area=side*side;
  const m=panel({id:'coupon',width:side,length:side,center:[0,0,0],pitch,material});
  const shell=makeShell(m);
  function impose(fn){
    for (let i=0;i<m.p.length;i++){
      const u=m.uv[i][axis], v=m.uv[i][1-axis];
      fn(m.p[i],u,v);
      m.prev[i].copy(m.p[i]);
    }
    return shellEnergy(shell,1/45);
  }
  const work=e=>impose((p,u,v)=>p.set((1+e)*u,0,v)).membraneJ/area;
  const eps=1e-7;
  const peakNPerM=(work(strain+eps)-work(strain-eps))/(2*eps);
  const gamma=2*Math.PI/180;
  const shear=impose((p,u,v)=>p.set(u+v*Math.sin(gamma),0,v*Math.cos(gamma)));
  const shearNPerM=2*shear.membraneJ/(area*gamma**2);
  // Inscribed polygon with prescribed per-hinge angle and isometric chords.
  const curvature=50, radius=pitch/(2*Math.sin(curvature*pitch/2));
  const curve=impose((p,u,v)=>p.set(radius*Math.sin(curvature*u),radius*(1-Math.cos(curvature*u)),v));
  return {n,peakNPerM,shearNPerM,bendingNm:2*curve.bendingJ/(area*curvature**2),
    spuriousMembraneJ:curve.membraneJ};
}

// replay calls begin/endShell on a real coupon and integrates its
// internal history at every sample on both branches of a cycle.
function cycle(response, axis, max, steps){
  const samples=[];
  for(let i=1;i<=2*steps;i++){
    const strain=[0,0,0];
    strain[axis]=max*(steps-Math.abs(steps-i))/steps;
    samples.push({timeS:i/steps,strain});
  }
  const {resultants,energyJm2}=replay(response,samples);
  let prior=0,loading=0,returned=0;
  for(const [i,t] of resultants.entries()){
    const area=.5*(prior+t[axis])*max/steps;
    if(i<steps)loading+=area;else returned+=area;
    prior=t[axis];
  }
  return {loading,returned,returnedPercent:100*returned/loading,
    peakNPerM:resultants[steps-1][axis],energyJm2};
}

for (const [name,test] of Object.entries(JSON.parse(raw.stdout))) {
  const r=PRESETS[name].response;
  const directions=test.EM.map((percent,axis)=>{
    const e=[0,0,0], max=percent/100, steps=400;
    // Retain the original zero-history diagnostic as a matched control.
    function work(from,to) {
      const step=(to-from)/steps;
      let sum=0;
      for(let i=0;i<=steps;i++){
        e[axis]=from+i*step;
        sum+=responseAt(r,e).stress[axis]*(i===0||i===steps ? .5 : 1);
      }
      return sum*step;
    }
    const workJm2=work(0,max), peak=responseAt(r,e);
    const returnedPercent=-100*work(max,0)/workJm2;
    const bendingNm=directionalBending(r.bending,1-axis,axis);
    const shearNPerM=responseAt(r,[0,0,0]).diagonal[2];
    // Table 2. Two-branch gaps at fixed curvature or shear. cN cm/cm
    // is 0.01 N. cN/cm is 1 N/m. No time axis was reported, so a rate
    // dependent gap cannot be evaluated here. The two purely elastic
    // presets give identical forces on the forward and return branches.
    const elastic=r.relaxationFraction===0 && r.viscosity===0;
    const heldOut={
      lostWorkJm2:test.WT[axis]*(1-test.RT[axis]/100),
      modelLostWorkJm2:workJm2*(1-returnedPercent/100),
      bendingGapN:.01*test.twoHB[axis],shearGapNPerM:test.twoHG[axis],
      shearGap5NPerM:test.twoHG5[axis],modelGaps:elastic?[0,0,0]:null
    };
    const cyclic=cycle(r,axis,max,steps);
    const transfer=cycle({...r,tensileSoftening:Array(2).fill(r.tensileSoftening[1-axis])},axis,max,steps);
    cyclic.errorPoints=cyclic.returnedPercent-test.RT[axis];
    transfer.errorPoints=transfer.returnedPercent-test.RT[axis];
    return {cyclic,transfer,control:'virgin response with no state advance',heldOut,
      axis:axis?'weft':'warp',peakStrain:max,peakNPerM:peak.stress[axis],
      workJm2,targetWorkJm2:test.WT[axis],integralErrorJm2:workJm2-peak.energy,
      returnedPercent,targetReturnedPercent:test.RT[axis],recoveryErrorPoints:returnedPercent-test.RT[axis],
      bendingNm,targetBendingNm:test.B[axis]*1e-4,shearNPerM,targetShearNPerM:test.G[axis]*180/Math.PI,
      coupons:[8,16,32].map(n=>coupon(PRESETS[name],axis,max,n))};
  });
  console.log(JSON.stringify({name,directions}));
}
