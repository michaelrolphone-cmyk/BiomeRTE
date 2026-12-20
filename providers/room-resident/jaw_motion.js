// Rigid lower arch. The private profile supplies the pivot and range in
// face-local coordinates. Positive X is the resident's left. Upper teeth
// stay fixed to the skull. Both rows retain their sculpted crown spacing.
const clamp=x=>Math.max(0,Math.min(1,x));
const smooth=x=>{x=clamp(x);return x*x*(3-2*x)};
export function jawPose(profile,w){
  const {pivot:[x,y,z],angle,slide,excursion,yaw,clearance}=profile;
  const side=w.jawLeft-w.jawRight;
  const open=w.jawOpen;
  const wide=clamp((w.smileL+w.smileR)*.59);
  // In a tight grin, lip motion supplies most of the visible opening.
  // When it opens further the mandible begins to glide as well as rotate.
  const small=(1-smooth((open-.14)/.19));
  // A lower-lip depressor can uncover the teeth with little rotation.
  // Lip separation in an open smile allows the jaw to travel farther.
  const reveal=smooth(w.lowerLip)*(1-w.tongueOut);
  const release=smooth((open-.193)/.165)*smooth((wide-.379)/.158);
  const base=clamp(open*(1-.27*wide*small-.54*reveal*(1-open))+
    release*.78*(1-open)*(1-.41*reveal));
  // Make space behind the lips before the blade arrives at the incisors.
  // The jaw can open under a partly sealed mouth without pulling the lip
  // down with it. Hand back to the ordinary hinge at full extension.
  const reach=clamp(w.tongueOut);
  const clearanceArc=.34*smooth(reach/.42)*(1-smooth((reach-.53)/.47));
  const arc=base+(1-base)*clearanceArc;
  const pitch=angle*arc,turn=side*yaw*(1-.33*arc);
  const sx=Math.sin(pitch),cx=Math.cos(pitch),sy=Math.sin(turn),cy=Math.cos(turn);
  const tx=side*(excursion-yaw*(profile.incisorZ-z));
  const ty=-clearance*smooth(Math.abs(side)*2.8)*(1-arc);
  const tz=slide*arc*(.40+.60*arc);
  // T(pivot + glide) Ry(turn) Rx(pitch) T(-pivot), evaluated from rest.
  return {pitch,turn,release,position:[
    tx+x-cy*x-sy*(sx*y+cx*z),
    ty+y-cx*y+sx*z,
    tz+z+sy*x-cy*(sx*y+cx*z)
  ]};
}
export function bindMandible(face,profile,drive){
  const row=['Lower teeth','Lower gum'].map(name=>face.objects.find(m=>m.m.name===name));
  if(row.some(part=>!part||part.m.keys.length))throw Error('Expected a rigid mandibular pair');
  const tongue=face.objects.find(m=>m.m.name==='Tongue')?.o;
  return values=>{
    const [blink,lip]=face.old.morphTargetInfluences||[0,0];
    const weights=drive(values,blink,lip);
    const motion=jawPose(profile,weights);
    if(tongue){
      // Follow the mouth floor while retaining the tongue's own flexion.
      // As it extends the authored tip controls take over completely.
      const free=1-weights.tongueOut;
      tongue.position.y=free*(-3.3*weights.jawOpen+3.15*motion.release);
      tongue.position.z=free*(-1.2*weights.jawOpen-.75*motion.release);
    }
    for(const {o} of row){
      o.position.fromArray(motion.position);
      o.rotation.set(motion.pitch,motion.turn,0,'YXZ');
    }
  };
}
