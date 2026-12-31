// Fit a metrical opposition grip to the resident's articulated surface.
// Inputs are commanded pad centres, independent of the simulated object's
// position. A slip must leave a gap, even when viewed by a second camera.
import {Vector3,Quaternion,Matrix4,MathUtils} from 'three';
import {sectionOf} from './portrait_hair.js';
import {supportAtHand} from './room_fabric.js';

const v=(...p)=>new Vector3(...p), q=()=>new Quaternion();
const {clamp,lerp}=MathUtils;
const digits=['Index','Middle','Ring','Little'];

// Knuckle, middle and distal flexion, thumb curl and tip in degrees. Last
// two columns are measured centres of index and opposing thumb in the left
// wrist frame, mm. The renderer interpolates between calibration samples.
// Aperture is the projected opening perpendicular to the finger row.
// Extra measurements from the enrolled digit editor (tests/pad-profile.mjs).
// The full 3-D gap at the narrowest aperture is 14.200 mm before hand
// and body scaling. Both probes can then compress against one thin layer.
// Keep the original lower bound for rigid tools and non-textile gestures.
const thinAperture=13.670;
const calibration=[
  [thinAperture,[20,61,31,40,36],[-41.110,-71.716,24.894],[-27.569,-73.593,28.734]],
  [14.485,[22,60,31,38,32],[-41.589,-70.822,24.845],[-27.342,-73.439,29.931]],
  [16.207,[25,57,29,36,28],[-43.112,-70.745,24.841],[-27.116,-73.349,31.141]],
  [17.530,[27,55,27,34,24],[-44.244,-70.841,24.846],[-26.890,-73.322,32.360]],
  [20,[31,53,24,32,17],[-46,-70,25],[-27,-73,34]],
  [24,[20,40,15,27,15],[-45,-89,26],[-26,-74,36]],
  [31,[15,30,13,20,10],[-41,-100,26],[-25,-74,38]],
  [36,[10,20,10,13,8],[-34,-109,27],[-25,-74,39]],
  [49,[0,0,0,0,0],[-12,-123,28],[-23,-75,43]],
  [53,[-4,-8,-4,-15,-5],[-2,-124,28],[-21,-76,46]]
];
function profile(gap,s,handScale=1,cloth=false){
  const width=clamp(1000*gap/handScale,cloth?thinAperture:20,53);
  const i=Math.max(1,calibration.findIndex(p=>p[0]>=width));
  const a=calibration[i-1],b=calibration[i],f=(width-a[0])/(b[0]-a[0]);
  const mix=j=>a[j].map((x,n)=>lerp(x,b[j][n],f));
  const pad=j=>v(...mix(j)).multiply(v(.001*s,.001,.001)).multiplyScalar(handScale);
  return {angles:mix(1),index:pad(2),thumb:pad(3)};
}

function basis(axis,row){
  const x=axis.clone().normalize();
  const y=row.clone().cross(x).normalize();
  if(y.lengthSq()<1e-7)y.crossVectors(v(0,0,1),x).normalize();
  return q().setFromRotationMatrix(new Matrix4().makeBasis(x,y,v().crossVectors(x,y)));
}

export function fitHands(state,local,inverse,handScale=1){
  const result=[];
  for(const hand of state.grip?.hands||[]){
    const {side:s}=hand;
    // The grip transfers across the phone edge as the wrist rolls from
    // a side pinch into the optically clear support pose used by Android.
    const roll=state.grip.id==='phone'?state.grip.held:0;
    const weight=hand.weight;
    if(!(weight>0))continue;
    const axis=v(...hand.axis).applyQuaternion(inverse).normalize();
    const target=local(...hand.thumb), index=local(...hand.fingers[0]);
    const row=index.clone().sub(local(...hand.fingers[3])).normalize();
    const phone=state.grip.id==='phone';
    const cloth=hand.materialThicknessM>0;
    let gap=Math.abs(target.clone().sub(index).dot(axis));
    if(cloth){
      // Only adjust the commanded jaw aperture. Keep global object size
      // independent of the resident's hand scale. A hold still requires
      // both actual, solved surfaces against the current material point.
      const thickness=local(hand.materialThicknessM,0,0).distanceTo(local(0,0,0));
      gap=lerp(gap,Math.min(gap,thinAperture*.001*handScale+thickness),hand.close);
    }
    const pose=profile(phone ? .053*handScale : gap,s,handScale,cloth);
    // Use the measured support-hand reference once the case starts to roll.
    // Orient the hand from the line of opposition and the ordered finger row.
    const localRow=v(.004*s,-.014,.055);
    if(phone){
      pose.index.lerp(v(.002,-.124,.026).multiplyScalar(handScale),roll);
      pose.thumb.lerp(v(-.025,-.074,.038).multiplyScalar(handScale),roll);
      localRow.lerp(v(.002,-.013,.051),roll);
      axis.copy(target).sub(index).normalize();
    }
    const opposing=pose.thumb.clone().sub(pose.index);
    if(!phone){opposing.z=0;localRow.set(0,0,1)}
    const rotation=basis(axis,row).multiply(basis(opposing,localRow).invert());
    // The contact centre lies halfway between the opposing surfaces,
    // displaced toward the smaller index probe. Radii are in the same
    // unscaled wrist frame as the calibration samples.
    const bias=cloth?(8.632-6.989)*.001*handScale/(2*pose.thumb.distanceTo(pose.index)):0;
    const pads=pose.thumb.clone().lerp(pose.index,.5+bias).applyQuaternion(rotation);
    const wrist=target.clone().lerp(index,.5).sub(pads);
    const [a,b,c,d,e]=pose.angles;
    const angles={Thumb:[d,e]};
    // Each pad keeps its own spread and flexion as the fingers fan around
    // the edge. A partially closed hand approaches with an open little finger.
    for(const [i,name] of digits.entries()){
      const p=local(...hand.fingers[i]).sub(index).applyQuaternion(rotation.clone().invert()).divideScalar(handScale);
      const curl=clamp(-p.x*s*750,-5,5);
      const spread=clamp((p.z+i*.017)*900,-9,9);
      angles[name]=[a+curl,b+curl*.6,c-i*.55,spread];
    }
    if(phone){
      const support=[[18,12],[-6,-12,-9,-1.8],[-7,-12,-9,-.7],[-7.5,-12,-9,.7],[-8,-12,-9,1.8]];
      ['Thumb',...digits].forEach((name,i)=>{
        angles[name]=angles[name].map((v,j)=>lerp(v,support[i][j],roll));
      });
    }
    // Roll around the calibrated pad midpoint. The old horizontal pinch
    // could put the wrist below a supporting surface during closure.
    // Keep aperture and pad centre, solving only for the missing roll.
    const support=supportAtHand(state,hand);
    if(support){
      const limit=local(hand.center[0],support.wrist,hand.center[2]).y;
      if(wrist.y<limit){
        const mid=target.clone().lerp(index,.5),offset=wrist.clone().sub(mid);
        const vertical=v(0,1,0),turn=axis.clone().cross(vertical).normalize();
        const along=offset.dot(axis),length=Math.hypot(along,offset.y);
        if(length&&turn.lengthSq()){
          if(along<0)turn.negate();
          const phi=Math.asin(clamp((limit-mid.y)/length,-1,1))-Math.atan2(offset.y,Math.abs(along));
          const roll=q().setFromAxisAngle(turn,phi);
          rotation.premultiply(roll);
          wrist.copy(mid).add(offset.applyQuaternion(roll));
        }
      }
    }
    const fitted={side:s,weight,wrist,rotation,angles};
    if(support){
      fitted.elbowFloor=local(hand.center[0],support.elbow,hand.center[2]).y;
      // The wrist interpolates back to its free pose while the fingers
      // unroll. Allow room for the open hand on the approach and exit.
      fitted.sweepRadius=Math.max(pose.thumb.length(),pose.index.length());
    }
    result.push(fitted);
  }
  return result;
}

export function articulate(hands,edits){
  for(const {side,weight,angles} of hands){
    for(const name of ['Thumb',...digits]){
      const values=edits[name+(side===1?'L':'R')];
      angles[name].forEach((x,i)=>{values[i]=lerp(values[i],x,weight)});
    }
  }
}

// Search hip hinges and squats with both feet still planted. Minimize the
// unreachable portion before spending effort on a deeper bend. A residual
// is clamped by the two-link arm solver, never added to arm length.
export function postureFor(hands,metrics){
  if(!hands.length)return {bend:0,squat:0,shift:0};
  const reach=(metrics?.upper??.293)+(metrics?.lower??.264)-.012;
  const hip=metrics?.height??.89, arm=metrics?.shoulder??v(.179,.443,0);
  const strain=Math.max(...hands.map(h=>h.wrist.distanceTo(v(h.side*arm.x,hip+arm.y,.011))));
  const weight=Math.max(...hands.map(h=>h.weight))*MathUtils.smoothstep(strain,reach-.04,reach+.015);
  if(!weight)return {bend:0,squat:0,shift:0};
  const shift=clamp(hands.reduce((n,h)=>n+h.wrist.x-h.side*arm.x,0)/hands.length*.78,-.20,.20);
  let sum=0,hinge=0,drop=0,best=Infinity;
  const options=[];
  for(let i=0;i<=25;i++){
    const bend=i*.05;
    const y=hip-.065*bend+arm.y*Math.cos(.024+bend);
    const z=arm.y*Math.sin(.024+bend)-.065*bend;
    const squat=clamp(y-reach-Math.min(...hands.map(h=>h.wrist.y))+.035,0,.475);
    let cost=.016*bend*bend+.50*squat*squat;
    for(const h of hands){
      const p=v(shift+arm.x*h.side,y-squat,z-.12*squat);
      const error=Math.max(0,p.distanceTo(h.wrist)-reach);
      cost+=36*error*error;
    }
    options.push({cost,bend,squat});
    best=Math.min(cost,best);
  }
  // A smooth average prevents a moving pad target from stepping between
  // adjacent candidates and disturbing the next cloth contact.
  for(const r of options){
    const w=Math.exp((best-r.cost)*420);
    sum+=w;hinge+=r.bend*w;drop+=r.squat*w;
  }
  return {bend:weight*hinge/sum,squat:weight*drop/sum,shift:weight*shift};
}

// The Portrait rig deforms the finger surfaces without separate digit bones.
// Use the same measured thumb/index pads as the cloth contacts after deform.
// They are in solver units, before positioning the actor in the room.
export function createGroomPoint(sim){
  return side=>{
    const key=side==='left'?'L':side==='right'?'R':side;
    const hand=(key==='L'||key==='R')&&sim.contact15?.hands?.[key];
    if(!hand?.thumb||!hand.index)return null;
    const p=hand.thumb.clone().lerp(hand.index,.5).multiplyScalar(.0024);
    return Number.isFinite(p.lengthSq())?p:null;
  };
}

// Guide particles use the same head frame on a walk and on the pillow.
// Acquire one reachable point on the requested section as the fingers
// approach, then hold that start through the stroke so the hand never
// chases its own pull. A cold seek starts from the reference pose.
export function bindGroomReach(sim){
  const h=sim.hair;
  if(!h?.groups||!sim.joints?.Head?.matrixWorld||!sim.root?.matrixWorld)return;
  const pivot=v().setFromMatrixPosition(sim.joints.Head.matrixWorld)
    .applyMatrix4(sim.root.matrixWorld.clone().invert());
  const p=v(),goal=v(),inv=q();
  let pickup;
  const prior=v();
  let sampled=false;
  return (state,neck,headQ)=>{
    // A seek may skip the sit and stand clips entirely. Reset only the
    // hair integrator if the base of the skull crosses more than a whole
    // head in one sample. Carrying the old velocity would fling the ends
    // out of reach. Continuous turns, walking and slow frames keep inertia.
    const jump=sampled&&prior.distanceToSquared(neck)>.32*.32;
    prior.copy(neck);
    sampled=true;
    if(jump){
      h.forceReset=true;
      pickup=null;
      return fitGroom(state,neck,headQ);
    }
    const motion=state.hairMotion??(state.action==='groom'?state:null);
    if(!motion||typeof motion.target!=='string'){pickup=null;return}
    const key=state.actionId+'|'+motion.target, t=motion.progress;
    if(pickup&&(pickup.key!==key||pickup.t>t))pickup=null;
    if(t<.34&&(!pickup||t<=.26)){
      const [side,area,gesture]=motion.target.split('_');
      if(Object.hasOwn(sections,area)){
        const s=side==='left'?1:-1;
        goal.set(...sections[area]);goal.x*=s;
        inv.copy(h.q).invert();
        let best=Infinity;
        for(const group of h.groups){
          if(!group.on||!group.it.o.visible)continue;
          for(const g of group.groom.guides){
            const part=sectionOf(g);
            if(g.parent||side!==part.side||!(area===part.section||
                area==='length'&&part.section==='side'))continue;
            // The nearest hair to the ear can be only one segment from
            // the scalp. Choose enough free length for the *end* of the
            // stroke before closing the hand, including the outward arc.
            const end=groomEnd(area,gesture);
            const anchor=v().fromArray(g.rest).multiplyScalar(.0024).sub(pivot);
            end.x*=s;
            if(state.posture==='lying')end.z=Math.max(-.068,end.z);
            const needed=(end.distanceTo(anchor)+.023)/.0024;
            const available=g.len.reduce((a,b)=>a+b,0);
            const reserve=Math.min(available-.01,Math.max(area==='length'?50:14,needed));
            let d=0;
            for(let i=1;i<g.m;i++){
              d+=g.len[i];
              if(d<reserve)continue;
              p.fromArray(g.p,3*i).sub(h.o).applyQuaternion(inv).multiplyScalar(.0024).sub(pivot);
              // Stay clear of the skull even if an inner layer is closer.
              if(s*p.x<.069&&p.y>-.12||state.posture==='lying'&&p.z<-.068)continue;
              const distance=p.distanceToSquared(goal);
              if(distance<best){best=distance;pickup={key,t,point:p.clone()}}
            }
          }
        }
      }
    }
    if(pickup)pickup.t=t;
    return fitGroom(state,neck,headQ,pickup?.point,sim.handFitFactor??1);
  };
}

// Author the finger contact path relative to the neck so that the hand can
// follow a turning head, including on the pillow. The two-link arm solver
// in body.js still controls reach and every intermediate elbow position.
const sections={
  temple:[.088,.066,.046],side:[.098,-.002,.046],
  length:[.114,-.153,.105],back:[.088,-.059,-.071]
};
function groomEnd(section,gesture){
  const ends={
    tuck:[.091,.020,-.039],sweep:[.113,-.066,-.095],drape:[.119,-.126,.118],
    lift:[.166,Math.min(.145,sections[section][1]+.109),section==='back'?-.038:.075]
  };
  return v(...(ends[gesture]??sections[section]));
}
export function fitGroom(state,neck,headQ,pickup,handScale=1){
  const motion=state.hairMotion??(state.action==='groom'?state:null);
  if(!motion)return;
  const [side,section,gesture]=String(motion.target).split('_');
  const s=side==='left'?1:side==='right'?-1:0;
  if(!s||!Object.hasOwn(sections,section)||(s===1&&state.phoneHeld))return;
  const t=motion.progress,step=(a,b)=>MathUtils.smoothstep(t,a,b);
  const weight=step(.01,.26)*(1-step(.76,.99));
  if(!(weight>0))return;
  const grip=step(.26,.34)*(1-step(.69,.76)),move=step(.34,.69);
  const from=state.hairSet?.[side+'_'+section];
  const start=groomEnd(section,from);
  if(pickup)start.set(Math.abs(pickup.x),pickup.y,pickup.z);
  const p=start.lerp(groomEnd(section,gesture),move);
  // Route long transfers over the shoulder, outside the ear and skull.
  const arc=Math.sin(Math.PI*move);
  p.x=s*(p.x+arc*(section==='temple'?.014:.035));
  p.y+=arc*(section==='length'||section==='back'?.078:.031);
  if(state.posture==='lying')p.z=Math.max(-.068,p.z);
  const turn=new Quaternion().setFromAxisAngle(v(1,0,0),2.59+.94*p.z);
  const rotation=headQ.clone().multiply(turn);
  const pose=profile(lerp(.047,.020,grip),s,handScale),[a,b,c,d,e]=pose.angles;
  const center=pose.index.lerp(pose.thumb,.5).applyQuaternion(rotation);
  const wrist=p.applyQuaternion(headQ).add(neck).sub(center);
  const angles={Thumb:[d,e]};
  for(const [i,name] of digits.entries()){
    const curl=1-.135*i;
    angles[name]=[a*curl,b*curl,c*curl,(1.5-i)*(2-grip)];
  }
  return {side:s,weight,wrist,rotation,angles};
}
