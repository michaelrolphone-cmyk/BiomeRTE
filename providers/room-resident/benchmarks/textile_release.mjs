// Prescribed homogeneous weft extension, hold and complete release.
// Zero gravity isolates material memory, motion and solver dissipation.
// This is a numerical control. KES RT measures work and cannot establish
// free-recovery time or residual strain.
import {panel,mass,locate} from '../web/textile_mesh.js';
import {beginShell,endShell,shellEnergy} from '../web/textile_shell.js';
import {constraints,stepCloth} from '../web/textile_physics.js';
import {PRESETS} from '../web/textile_presets.js';

function release(key,hz){
  const dt=1/hz,extension=.06,width=.08,length=.12;
  const material=PRESETS[key],m=panel({id:'sample',material,width,length,pitch:.04,center:[0,.2,0]});
  const s=constraints(m),kg=mass(m);
  const energy=()=>{
    const {kineticJ,membraneJ,bendingJ}=shellEnergy(s,m.stepSeconds??dt);
    return kineticJ+membraneJ+bendingJ;
  };
  const strain=()=>{
    const point=v=>locate(m,[width/2,v]).p;
    return point(0).distanceTo(point(length))/length-1;
  };
  // Drive every vertex through the loading ramp, then hold at fixed
  // displacement for one second. Restore neither q nor velocity.
  for(let i=1;i<=2*hz;i++){
    for(const [j,p] of m.p.entries()){
      m.prev[j].copy(p);
      p.z=(m.uv[j][1]-length/2)*(1+extension*Math.min(i/hz,1));
    }
    beginShell(s,dt);endShell(s,dt);
  }
  const initialJ=energy(),start=performance.now();
  let positiveJ=0,maxJ=initialJ,maxSpeed=0,lastMoving=0,substeps=0,finalSpeed;
  const recovery=[];
  const count=2*hz;
  for(let i=1;i<=count;i++){
    const r=stepCloth([m],[],[],[],{dt,gravity:0});
    if(!r.checked)throw Error('Unchecked step');
    substeps+=r.substeps;positiveJ+=r.unresolvedJ;
    maxJ=Math.max(maxJ,energy());
    finalSpeed=Math.sqrt(2*shellEnergy(s,m.stepSeconds).kineticJ/kg);
    maxSpeed=Math.max(maxSpeed,finalSpeed);
    if(finalSpeed>.001)lastMoving=i;
    if(i===1||i===hz||i===count)recovery.push({timeS:i*dt,spanStrain:strain()});
  }
  return {key,hz,extension,recovery,initialJ,maxJ,remainingJ:energy(),positiveJ,maxSpeed,finalSpeed,
    settledS:lastMoving<count?(lastMoving+1)*dt:null,substeps,elapsedMs:performance.now()-start};
}
for(const key of ['kes_plain','kes_twill','jersey','elastane']){
  for(const hz of [45,90])console.log(JSON.stringify(release(key,hz)));
}
