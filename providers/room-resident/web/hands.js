// Fit a metrical opposition grip to the resident's articulated surface.
// Inputs are commanded pad centres, independent of the simulated object's
// position. A slip must leave a gap, even when viewed by a second camera.
import {Vector3,Quaternion,Matrix4,MathUtils} from 'three';

const v=(...p)=>new Vector3(...p), q=()=>new Quaternion();
const {clamp,lerp}=MathUtils;
const digits=['Index','Middle','Ring','Little'];

// Knuckle, middle and distal flexion, thumb curl and tip in degrees. Last
// two columns are measured centres of index and opposing thumb in the left
// wrist frame, mm. The renderer interpolates between calibration samples.
// Aperture is the projected opening perpendicular to the finger row.
const calibration=[
  [20,[31,53,24,32,17],[-46,-70,25],[-27,-73,34]],
  [24,[20,40,15,27,15],[-45,-89,26],[-26,-74,36]],
  [31,[15,30,13,20,10],[-41,-100,26],[-25,-74,38]],
  [36,[10,20,10,13,8],[-34,-109,27],[-25,-74,39]],
  [49,[0,0,0,0,0],[-12,-123,28],[-23,-75,43]],
  [53,[-4,-8,-4,-15,-5],[-2,-124,28],[-21,-76,46]]
];
function profile(gap,s){
  const width=clamp(1000*gap,20,53);
  const i=Math.max(1,calibration.findIndex(p=>p[0]>=width));
  const a=calibration[i-1],b=calibration[i],f=(width-a[0])/(b[0]-a[0]);
  const mix=j=>a[j].map((x,n)=>lerp(x,b[j][n],f));
  const pad=j=>v(...mix(j)).multiply(v(.001*s,.001,.001));
  return {angles:mix(1),index:pad(2),thumb:pad(3)};
}

function basis(axis,row){
  const x=axis.clone().normalize();
  const y=row.clone().cross(x).normalize();
  if(y.lengthSq()<1e-7)y.crossVectors(v(0,0,1),x).normalize();
  return q().setFromRotationMatrix(new Matrix4().makeBasis(x,y,v().crossVectors(x,y)));
}

export function fitHands(state,local,inverse){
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
    const pose=profile(phone ? .053 : Math.abs(target.clone().sub(index).dot(axis)),s);
    // Use the measured support-hand reference once the case starts to roll.
    // Orient the hand from the line of opposition and the ordered finger row.
    const localRow=v(.004*s,-.014,.055);
    if(phone){
      pose.index.lerp(v(.002,-.124,.026),roll);
      pose.thumb.lerp(v(-.025,-.074,.038),roll);
      localRow.lerp(v(.002,-.013,.051),roll);
      axis.copy(target).sub(index).normalize();
    }
    const opposing=pose.thumb.clone().sub(pose.index);
    if(!phone){opposing.z=0;localRow.set(0,0,1)}
    const rotation=basis(axis,row).multiply(basis(opposing,localRow).invert());
    const pads=pose.thumb.clone().lerp(pose.index,.5).applyQuaternion(rotation);
    const wrist=target.clone().lerp(index,.5).sub(pads);
    const [a,b,c,d,e]=pose.angles;
    const angles={Thumb:[d,e]};
    // Each pad keeps its own spread and flexion as the fingers fan around
    // the edge. A partially closed hand approaches with an open little finger.
    for(const [i,name] of digits.entries()){
      const p=local(...hand.fingers[i]).sub(index).applyQuaternion(rotation.clone().invert());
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
    result.push({side:s,weight,wrist,rotation,angles});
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
