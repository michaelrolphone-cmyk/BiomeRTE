// Replay prescribed coupon strains with the workshop's own shell history.
// This fixture excludes inertia, contact, body forces and free motion.
import fs from 'node:fs';
import {pathToFileURL} from 'node:url';
import {panel} from '../web/textile_mesh.js';
import {makeShell,beginShell,endShell,responseAt,shellEnergy} from '../web/textile_shell.js';

export function replay(response, samples) {
  const side=.1, area=side*side;
  const m=panel({id:'test',width:side,length:side,pitch:side,center:[0,0,0],
    material:{density:1,thickness:.001,response}});
  const shell=makeShell(m);
  let previousTime=0, previous=[0,0,0], stored=0;
  let work=0, viscosity=0, relaxation=0, softening=0, residual=0;
  const resultants=[];
  for(const {timeS,strain} of samples){
    const dt=timeS-previousTime;
    const [u,v,g]=strain, a=1+u, b=1+v, x=g/a;
    if(!(dt>0 && Number.isFinite(dt) && a>0 && b>Math.abs(x)))
      throw RangeError('Require increasing times and a nonsingular strain metric');
    // Dot(U,W) is engineering shear only in the limit of small strain.
    const z=Math.sqrt(b*b-x*x);
    for(const [i,[s,t]] of m.uv.entries()){
      m.prev[i].copy(m.p[i]);
      m.p[i].set(s*a+t*x,0,t*z);
    }
    beginShell(shell,dt);
    const increment=strain.map((e,i)=>e-previous[i]);
    const visc=response.membrane.map(row=>response.viscosity/dt*
      row.reduce((sum,c,i)=>sum+c*increment[i],0));
    const atEnd=responseAt(response,strain,shell.tris[0].q);
    const traction=atEnd.stress.map((t,i)=>t+visc[i]);
    resultants.push(traction);
    endShell(shell,dt);
    const after=shellEnergy(shell,dt).membraneJ/area;
    // Exact work along a straight strain increment at fixed internal state
    // follows from the potential. Separate the end-point quadrature error.
    const dot=v=>v.reduce((s,c,i)=>s+c*increment[i],0);
    work+=dot(traction);
    viscosity+=dot(visc);
    if(response.tensileSoftening)softening+=atEnd.energy-after;
    else relaxation+=atEnd.energy-after;
    residual+=dot(atEnd.stress)-(atEnd.energy-stored);
    stored=after;
    previous=strain;
    previousTime=timeS;
  }
  return {resultants,energyJm2:{work,stored,viscosity,relaxation,softening,residual}};
}

if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href){
  const {response,histories}=JSON.parse(fs.readFileSync(0,'utf8'));
  console.log(JSON.stringify(histories.map(h=>replay(response,h.samples))));
}
