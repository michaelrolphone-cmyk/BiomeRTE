// The resident's pose is expressed in metres relative to her feet. +Y is up,
// +Z is forward. Both the built-in character and imported skins use this pose.
import * as T from 'three';
import {RoundedBoxGeometry} from 'three/addons/geometries/RoundedBoxGeometry.js';
import {mergeGeometries} from 'three/addons/utils/BufferGeometryUtils.js';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {MeshoptDecoder} from 'three/addons/libs/meshopt_decoder.module.js';

const V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z), Q=()=>new T.Quaternion();
const {sin,cos,PI,sqrt,max,min}=Math, clamp=x=>max(0,min(1,x));
const lerp=T.MathUtils.lerp, smooth=(a,b,x)=>T.MathUtils.smoothstep(x,a,b);
const rot=(x=0,y=0,z=0)=>Q().setFromEuler(new T.Euler(x,y,z,'YXZ'));
const vlerp=(a,b,t)=>a.clone().lerp(b,t);
const offset=(o,q,x,y,z)=>V(x,y,z).applyQuaternion(q).add(o);
const up=V(0,1,0), fwd=V(0,0,1);
function group(parent,name) {
  const g=new T.Group(); g.name=name; parent.add(g); return g;
}
function paint(color,roughness=.75,metalness=0) {
  return new T.MeshStandardMaterial({color,roughness,metalness});
}
function mesh(parent,shape,material,x=0,y=0,z=0) {
  const m=new T.Mesh(shape,material);
  m.castShadow=m.receiveShadow=true; m.position.set(x,y,z); parent.add(m); return m;
}
function oval(g,m,x,y,z,w,h,d,n=14) {
  const obj=mesh(g,new T.SphereGeometry(1,n,n),m,x,y,z);
  obj.scale.set(w,h,d); return obj;
}
function line(g,m,points,r,n=8) {
  const c=new T.CatmullRomCurve3(points.map(p=>V(...p)));
  return mesh(g,new T.TubeGeometry(c,n,r,7,false),m);
}
// Elliptical profiles with a per-ring centre and optional angular shaping.
function loft(g,m,rings,n=28,shape=null) {
  const pos=[],index=[];
  rings.forEach(([y,w,d,z=0,x=0],i)=>{
    for(let j=0;j<n;j++){
      const a=j*PI*2/n, p=V(x+w*sin(a),y,z+d*cos(a));
      shape?.(p,a,i);
      pos.push(...p.toArray());
      if(i){
        const l=i*n+j, r=i*n+(j+1)%n;
        index.push(l-n,r-n,l, r-n,r,l);
      }
    }
  });
  for(let i=1,k=(rings.length-1)*n;i<n-1;i++)index.push(0,i+1,i,k,k+i,k+i+1);
  const geometry=new T.BufferGeometry();
  geometry.setAttribute('position',new T.Float32BufferAttribute(pos,3));
  geometry.setIndex(index); geometry.computeVertexNormals(); return mesh(g,geometry,m);
}
// Batch rigid details. The two reflection passes and the phone camera also see them.
function batch(g) {
  const sets=new Map();
  for(const obj of [...g.children]) {
    if(!obj.isMesh)continue;
    const material=obj.material;
    if(!sets.has(material))sets.set(material,[]);
    obj.updateMatrix();
    const geo=obj.geometry.index ? obj.geometry.toNonIndexed() : obj.geometry;
    geo.deleteAttribute('uv'); geo.applyMatrix4(obj.matrix);
    sets.get(material).push(geo);
    g.remove(obj);
    if(geo!==obj.geometry)obj.geometry.dispose();
  }
  for(const [m,geos] of sets){
    mesh(g,mergeGeometries(geos),m);
    geos.forEach(geo=>geo.dispose());
  }
}
const outfits={
  rose:   [0xc45769,0x364158,0xf8dcc6],
  sage:   [0x5e9f89,0xb7a286,0xfcf1d6],
  indigo: [0x5964a0,0x30304c,0xa4c4ed],
};
function makeCharacter(parent){
  const figure=group(parent,'Resident');
  const skin=paint(0xbc7753), cheek=paint(0xc17052), mouth=paint(0x924539), iris=paint(0x312023);
  const hair=paint(0x352127,.65), light=paint(0x583132), white=paint(0xffeee2);
  const top=paint(0xc45769), jeans=paint(0x364158), knit=paint(0xffdfb6), gold=paint(0xeebd65,.27,.75);
  const torso=group(figure,'Trunk'), head=group(figure,'Head'), blink=group(head,'Eyelids');
  // A relaxed long-sleeved pullover with ribbed edges and pendant.
  loft(torso,skin,[[.477,.068,.06],[.50,.055,.054],[.61,.05,.052,.009]]);
  loft(torso,jeans,[[-.108,.116,.087,-.002],[-.067,.158,.108],[.014,.168,.117],[.038,.148,.105]]);
  loft(torso,top,[[-.001,.179,.129],[.029,.18,.13],[.064,.164,.125],
    [.147,.14,.113],[.233,.143,.121,.006],[.308,.162,.137,.016],[.364,.169,.136,.011],
    [.418,.175,.118],[.449,.189,.10],[.471,.152,.083],[.494,.084,.068]]);
  loft(torso,knit,[[.006,.18,.133],[.015,.182,.134],[.03,.182,.133]]);
  loft(torso,knit,[[.482,.129,.081],[.494,.091,.076],[.506,.082,.068],[.505,.058,.055]]);
  line(torso,gold,[[-.084,.496,.025],[-.077,.467,.079],[0,.379,.148],[.077,.467,.079],[.084,.496,.025]],.0021,24);
  oval(torso,gold,0,.365,.152,.012,.017,.005);
  batch(torso);

  // Head pivot is at the base of the skull. A bun and loose strands sit
  // outside the face, so the eye and mirror views share the same expression.
  loft(head,skin,[[-.015,.029,.044,.05],[-.002,.061,.067,.032],[.035,.09,.094,.019],
    [.071,.104,.108,.008],[.102,.106,.112,.003],[.146,.106,.114],[.18,.096,.101],
    [.216,.063,.07],[.226,.021,.032]],36);
  oval(head,skin,0,.068,.113,.013,.023,.012);
  oval(head,skin,0,.061,.121,.014,.009,.008);
  oval(head,mouth,0,.033,.113,.023,.005,.003);
  line(head,mouth,[[-.026,.039,.108],[0,.034,.116],[.026,.039,.108]],.0028);
  blink.position.y=.093;
  for(const s of [-1,1]){
    oval(head,skin,s*.105,.076,.001,.019,.03,.017);
    oval(head,gold,s*.112,.053,.016,.007,.009,.007);
    oval(head,cheek,s*.062,.064,.095,.019,.0065,.003).rotation.y=s*.57;
    oval(blink,white,s*.042,0,.106,.022,.012,.005).rotation.y=s*.36;
    oval(blink,iris,s*.04,0,.111,.01,.012,.005);
    oval(blink,white,s*.037,.004,.116,.0025,.003,.001);
    line(head,hair,[[s*.018,.12,.113],[s*.049,.126,.104],[s*.068,.12,.089]],.0035);
    line(head,hair,[[s*.018,.1,.114],[s*.042,.105,.109],[s*.058,.102,.101],[s*.07,.104,.093]],.0027);
  }
  loft(head,hair,[[.01,.093,.107,-.011],[.049,.119,.133,-.009],[.096,.126,.137,-.006],
    [.148,.122,.133,-.007],[.199,.10,.11,-.012],[.237,.061,.065,-.019],[.246,.007,.01,-.024]],44,
    (p,a,i)=>{const front=smooth(.08,.93,cos(a)); p.y+=front*(.153-.017*sin(3*a))*[1,.83,.57,.31,.145,.05,0][i]});
  for (const s of [-1,1]){
    line(head,hair,[[s*.066,.201,.089],[s*.107,.133,.052],[s*.108,.069,.043],[s*.10,.018,.041],[s*.109,-.013,.03]],.009);
    line(head,light,[[s*.077,.203,.093],[s*.109,.141,.064],[s*.115,.089,.05]],.0028);
    for(let i=0;i<3;i++){
      const a=(i+1)*.39;
      line(head,light,[[s*.122*sin(a),.172,.123*cos(a)],[s*.102*sin(a),.214,.089*cos(a)],
      [s*.069*sin(a),.244,-.017],[s*.04,.235,-.075]],.0021);
    }
  }
  oval(head,knit,.008,.201,-.111,.059,.054,.048);
  oval(head,hair,.008,.225,-.144,.081,.077,.08);
  for(const s of [-1,1])line(head,light,[[s*.07,.204,-.13],[s*.065,.266,-.158],[.012,.301,-.163]],.004);
  batch(head); batch(blink);

  const limbs=[];
  for(const s of [-1,1]){
    const tag=s===1?'Left':'Right', add=n=>group(figure,tag+n);
    const thigh=add('Thigh'), shin=add('Shin'), foot=add('Foot');
    const upper=add('UpperArm'), lower=add('Forearm'), hand=add('Hand'), index=add('Pointer');
    loft(thigh,jeans,[[-.04,.041,.053],[0,.074,.101,-.005],[.091,.079,.105,-.008],
      [.225,.077,.087],[.375,.062,.067],[.431,.057,.057],[.465,.029,.038]]);
    loft(shin,jeans,[[-.036,.033,.046],[0,.058,.061],[.096,.065,.069,-.011],[.195,.061,.064,-.012],
      [.314,.049,.053,-.01],[.388,.049,.053],[.398,.045,.049]]);
    loft(shin,knit,[[.36,.051,.052],[.389,.051,.054],[.396,.045,.05]]);
    loft(foot,white,[[-.071,.054,.123,.047],[-.047,.057,.124,.047],[-.035,.057,.122,.048],
      [-.012,.054,.105,.032],[.014,.051,.075,.004],[.039,.049,.059]]);
    loft(foot,knit,[[-.072,.056,.125,.046],[-.056,.057,.126,.046]]);
    for(let i=0;i<3;i++)line(foot,knit,[[-.027,.005-i*.01,.067+i*.019],[0,.014-i*.01,.068+i*.019],[.027,.005-i*.01,.067+i*.019]],.003);
    loft(upper,top,[[-.049,.021,.021],[-.022,.059,.061],[.034,.071,.071],[.164,.063,.064],[.247,.058,.059],[.293,.054,.053],[.327,.038,.035]]);
    loft(lower,top,[[-.035,.032,.029],[0,.055,.056],[.078,.058,.055],[.162,.051,.05],[.225,.038,.037]]);
    loft(lower,knit,[[.207,.043,.042],[.215,.043,.042],[.252,.034,.033]]);
    for(const h of [hand,index]){
      oval(h,skin,0,.042,0,.037,.055,.022);
      oval(h,skin,-s*.033,.05,.013,.012,.036,.013).rotation.z=-s*.43;
      for(let i=0;i<4;i++){
        const x=(i-1.5)*s*.016;
        const length=h===index && i>0 ? .107 : [.151,.156,.149,.136][i];
        line(h,skin,[[x,.072,0],[x,length-.026,.004],[x,length,h===index&&i===0?0:.015]],.008,5);
        oval(h,skin,x,length,h===index&&i===0?0:.015,.008,.008,.008,7);
      }
    }
    for(const g of [upper,lower,thigh,shin,foot,hand,index])batch(g);
    limbs.push({s,thigh,shin,foot,upper,lower,hand,index});
  }
  return {figure,torso,head,blink,limbs,skin,style(outfit,makeup){
    const [a,b,c]=outfits[outfit]||outfits.rose;
    top.color.setHex(a); jeans.color.setHex(b); knit.color.setHex(c);
    mouth.color.setHex(({coral:0xd94439,berry:0x9c1945})[makeup]||0x924539);
  }};
}
function makePhone(parent, skin) {
  const phone=group(parent,'Android handset');
  const caseMat=paint(0xa17882,.33,.33), trim=paint(0x262027,.25,.5), glass=paint(0x1f2e42,.16,.44);
  mesh(phone,new RoundedBoxGeometry(.075,.153,.009,3,.0044),caseMat);
  mesh(phone,new RoundedBoxGeometry(.072,.148,.001,2,.00045),trim,0,0,.0043);
  mesh(phone,new RoundedBoxGeometry(.027,.037,.003,2,.0015),caseMat,-.019,.052,-.0056);
  oval(phone,glass,-.023,.057,-.007,.007,.007,.001);
  oval(phone,glass,-.016,.045,-.007,.006,.006,.001);
  oval(phone,glass,0,.067,.005,.0018,.0018,.0002);
  batch(phone);
  const screen=mesh(phone,new T.PlaneGeometry(.069,.145),
    new T.MeshBasicMaterial({color:0x101116,toneMapped:false}),0,0,.00495);
  screen.name='Android display'; screen.castShadow=false;
  const grip=group(phone,'Support hand');
  oval(grip,skin,-.046,-.042,-.011,.023,.053,.018);
  for(let i=0;i<4;i++){
    const y=-.022-i*.016;
    line(grip,skin,[[-.052,y,-.011],[-.017,y,-.021],[.009-i*.004,y+.004,-.014]],.008);
    oval(grip,skin,.009-i*.004,y+.004,-.014,.008,.008,.008,8);
  }
  line(grip,skin,[[-.05,-.04,.001],[-.043,-.018,.015],[-.029,.001,.013]],.009);
  batch(grip);
  return {phone,grip,screen};
}

function align(y,z=fwd) {
  const x=V().crossVectors(y,z);
  if(x.lengthSq()<1e-9)x.crossVectors(y,V(.53,.21,.12));
  x.normalize();
  return Q().setFromRotationMatrix(new T.Matrix4().makeBasis(x,y,V().crossVectors(x,y)));
}
// Two-link IK. Clamp unreachable targets rather than dislocating the wrist.
function chain(a,target,hint,l1,l2,upper,lower) {
  const axis=target.clone().sub(a), dist=axis.length();
  if(dist<1e-6)axis.copy(up);else axis.divideScalar(dist);
  const d=T.MathUtils.clamp(dist,Math.abs(l1-l2)+.0001,l1+l2-.0001);
  const along=(d*d+l1*l1-l2*l2)/(2*d);
  const pole=hint.clone().addScaledVector(axis,-hint.dot(axis));
  if(pole.lengthSq()<1e-9)pole.crossVectors(axis,V(.37,.41,.23));
  const b=a.clone().addScaledVector(axis,along).addScaledVector(pole.normalize(),sqrt(max(0,l1*l1-along*along)));
  const end=a.clone().addScaledVector(axis,d);
  upper.position.copy(a); upper.quaternion.copy(align(b.clone().sub(a).normalize()));
  lower.position.copy(b); lower.quaternion.copy(align(end.clone().sub(b).normalize()));
  return end;
}
function setPose(obj,p,q){obj.position.copy(p);obj.quaternion.copy(q)}
function trajectory(start,end,t,h){
  const p=vlerp(start,end,t); p.y+=sin(PI*t)*h; return p;
}

// Android coordinates start in the top left. Map them onto the actual glass
// in handset space, before the handset's tilt and the body's turn are applied.
function touchPoint(screen,target,touch,t,time,padRadius){
  const {width,height}=screen.geometry.parameters;
  const slide=target==='swipe'?smooth(.34,.72,t):0;
  const key=({back:180,home:500,recent:820})[target];
  let x=key??500,y=key?963:500,lift=0;
  if(Number.isFinite(touch?.x)&&Number.isFinite(touch?.y)){
    x=lerp(touch.x,Number.isFinite(touch.x2)?touch.x2:touch.x,slide);
    y=lerp(touch.y,Number.isFinite(touch.y2)?touch.y2:touch.y,slide);
  }else if(target==='type'){
    x=500+312*sin(time*7.9);
    y=792+66*cos(time*12);
    lift=.007*(1+cos(time*23));
  }else if(target==='enter'||target==='delete'){
    x=915;y=target==='enter'?901:828;
  }
  const sustained=target==='hold'||target==='swipe'||target==='type';
  const contact=smooth(.29,sustained ? .34 : .46,t)*(1-smooth(sustained ? .72 : .55,.79,t));
  return V((clamp(x/1000)-.5)*width,(.5-clamp(y/1000))*height,
    screen.position.z+padRadius+lift+.024*(1-contact));
}

export function buildBody(scene) {
  const root=group(scene,'Locomotion');
  const body=makeCharacter(root), {torso,head,blink,limbs}=body;
  const {phone,grip,screen}=makePhone(root,body.skin);
  const eyes=group(root,'Eye camera'), lipstick=group(root,'Lipstick');
  const lipstickColor=paint(0xd94439);
  loft(lipstick,paint(0x32212a),[[-.052,.014,.014],[.008,.014,.014]]);
  loft(lipstick,paint(0xe7bf82,.3,.7),[[.008,.011,.011],[.039,.011,.011]]);
  loft(lipstick,lipstickColor,[[.039,.009,.009],[.057,.009,.009],[.063,.005,.005]]);
  const pad=mesh(root,new T.CylinderGeometry(.033,.033,.013,20),paint(0xfff3e8));
  let rig=null,lastState={},lastTime=0;

  function update(state,time=0) {
    lastState=state;lastTime=time;
    const {action:a,posture='standing',x=0,z=0,yaw=0,target}=state;
    const dims=rig?.metrics;
    const t=clamp(state.progress||0), phase=(l,r)=>smooth(l,r,t);
    const envelope=(l=.04,r=.28,u=.72,v=.96)=>phase(l,r)*(1-phase(u,v));
    // The bed contact frame is fixed while a seated glance turns the upper body.
    const seatYaw=posture==='standing'?yaw:PI/2;
    const seatLook=T.MathUtils.clamp(Math.atan2(sin(yaw-seatYaw),cos(yaw-seatYaw)),-1.49,1.49);
    setPose(root,V(x,0,z),rot(0,seatYaw));
    const inv=root.quaternion.clone().invert();
    const local=(x,y,z)=>V(x,y,z).sub(root.position).applyQuaternion(inv);
    const walk=a==='walk'&&state.moving!==false?envelope(0,.125,.875,1):0;
    const stride=(state.distance||0)/.92;
    const sitting=posture==='standing'?(a==='sit'?phase(.01,.94):0):(a==='stand'?1-phase(.05,.99):1);
    const lying=posture==='lying'?(a==='sit'?1-phase(.02,.98):1):(a==='lie'?phase(.02,.98):0);
    const pivot=sin(PI*lying), lowering=sin(PI*sitting);
    const pose=a==='pose'?envelope():0;
    const gesture=a==='style_room'?envelope():0;
    const slide=a==='open_closet'||a==='close_closet';
    const door=a==='close_closet'?1-phase(.18,.80):phase(.18,.80);
    const change=a==='change', switching=a==='switch_lamp';
    const cosmetic=a==='apply'||a==='remove', pickup=a==='pick_up'||a==='put_down';
    const nearTable=pickup?(a==='pick_up'?1-phase(.30,.68):phase(.29,.67)):0;
    const touch=cosmetic?envelope(.02,.25,.80,.98):0;
    const face=cosmetic?envelope(.25,.44,.63,.80):0;
    const held=pickup?1-nearTable:(state.phoneHeld?1:0);
    const usingPhone=a==='phone'&&state.phoneHeld;
    const read=(usingPhone||a==='read'||a==='text')?phase(.015,.24):0, photo=a==='photo'?phase(.01,.30):0;
    const tap=usingPhone?(target==='inspect'?0:envelope(.09,.29,.79,.97)):
      a==='text'?read:a==='read'?envelope(.13,.32,.47,.76):photo*envelope(.38,.64,.78,.96);
    const look=a==='look'?envelope():0, wave=sin(2*PI*t);
    const choice=change&&Object.hasOwn(outfits,target)?target:state.outfit;
    const garment=({rose:1.24,sage:1.53,indigo:1.80})[choice]||1.53;
    const rackShift=change?(1.92-garment)*.86*envelope(0,.25,.7,1):0;
    const slideShift=slide?-.56*door*envelope(0,.22,.80,1):0;
    const lampShift=switching?(state.phoneHeld ? .492 : .29)*envelope():0;
    const side=rackShift+slideShift+lampShift;
    const bend=(touch-face)*.54 + (pickup ? .52*envelope(.01,.25,.73,.99)*nearTable : 0)
      + (switching ? .57*envelope() : 0) + (change ? .19*envelope(.06,.28,.38,.53) : 0);
    const breath=sin(time*(a==='sleep'?1.12:1.62));
    const sway=.021*walk*sin(2*PI*stride)+.006*sin(time*.86)+pose*.062;
    const pelvis=V(side+sway,(dims?.height??.89)-.019*walk*(1+cos(4*PI*stride))-.065*bend,-.065*bend);
    pelvis.lerp(V(0,.675,-.454),sitting);
    pelvis.lerp(V(.215,.704,-1.17),lying); pelvis.y+=.068*pivot;
    const pitch=.024+.009*breath+bend+.43*lowering+.078*sitting+.17*pivot;
    const twist=seatLook*.42*sitting+.13*walk*cos(2*PI*stride)+.46*pose*wave+.20*look*wave;
    const trunk=rot(pitch,twist-.5*PI*lying,-sway*.63).slerp(rot(-PI/2+.044,-PI/2),lying);
    setPose(torso,pelvis,trunk);
    const at=(x,y,z)=>offset(pelvis,trunk,x,y,z);
    const neck=dims?at(...dims.neck.toArray()):at(0,.574,.008);
    const gaze=-.14*gesture+.60*read+.095*held+.32*bend+.17*photo+(change?-.16*envelope():0);
    const headQ=trunk.clone().multiply(rot(gaze+.02*sin(.77*time),seatLook*.58*sitting*(1-read)+.20*look*wave+.122*pose+.10*held+.26*gesture*(2*t-1),.085*pose));
    setPose(head,neck,headQ);
    setPose(eyes,offset(neck,headQ,0,.093,dims ? .113 : .138),headQ.clone().multiply(rot(0,PI)));
    blink.scale.y=a==='sleep' ? .04 : 1-.95*Math.pow(max(0,cos(1.37*time)),185);
    const makeup=cosmetic&&t>.54?(a==='remove'?'none':target):state.makeup;
    body.style(change&&t>.55?choice:state.outfit,makeup);
    const handOut=change?envelope(.06,.30,.55,.67):0;
    // Follow the front sleeve as the selected garment moves off its rail.
    const pull=phase(.305,.55), railTurn=.91-.51*pull;
    const sleeve=local(garment-.193*cos(railTurn),1.49-.23*pull,-2.10+.31*pull+.193*sin(railTurn));
    const dress=change?envelope(.52,.62,.7,.90):0;

    // At rest the phone is attached to the table in world space. The left
    // palm, both lenses and Android surface share this transform throughout.
    const table=local(-.10,.786,-2.04), flat=inv.clone().multiply(rot(-PI/2));
    const routine=at(.121,.214+.009*breath,.267);
    const center=routine.lerp(at(.04,.397,.382),read).lerp(at(.036,.557,.403),photo);
    const pq=trunk.clone().multiply(rot(-.81+.21*read,PI)).slerp(rot(0,PI+seatLook*.42*sitting),photo);
    const gripMix=pickup?(a==='pick_up'?phase(.02,.3):1-phase(.67,.98)):held;
    const carry=trajectory(table,center,held,.104);
    setPose(phone,carry,flat.slerp(pq,held));
    const support=offset(carry,phone.quaternion,-.046,lerp(-.084,dims?-.071:-.084,held),
      lerp(.021,dims?-.025:-.012,held));
    grip.visible=gripMix>.94&&held>.09&&!rig;

    const tube=a==='remove'?local(.424,.765,-1.972):local(.32,.84,-1.97);
    const mouth=offset(neck,headQ,.016*sin(t*43),dims ? .019 : .034,dims ? .082 : .118);
    const tubeQ=rot(-1.22*face,0,-.12*face);
    const contact=mouth.clone().sub(V(0,.065,0).applyQuaternion(tubeQ));
    const product=trajectory(tube,contact,face,.047);
    setPose(lipstick,product,tubeQ);
    lipstickColor.color.setHex(target==='berry'?0x9c1945:0xd94439);
    lipstick.visible=a==='apply'&&t>=.25&&t<.80;
    setPose(pad,product,tubeQ);
    pad.visible=a==='remove'&&t>=.25&&t<.80;
    if(pad.visible)pad.position.addScaledVector(up.clone().applyQuaternion(tubeQ),.053);

    for(const limb of limbs){
      const {s,thigh,shin,foot,upper,lower,hand,index}=limb;
      const cycle=(stride+(s>0 ? .5 : 0))%1, swing=max(0,2*cycle-1);
      // During stance the foot travels backward by the distance the root
      // advances. During swing the toe arcs over the floor to the next plant.
      const step=walk*(cycle<.5 ? .23-.92*cycle : lerp(-.23,.23,smooth(0,1,swing)));
      const lift=.088*walk*sin(PI*swing);
      const movingFoot=sin(4*PI*t)*s;
      const sidestep=side+s*.12*sin(PI*t*4)*Math.abs(side);
      const hip=pelvis.clone().add(V(s*(dims?.hip??.086),0,0).applyQuaternion(trunk));
      const ankle=V(s*.105+sidestep,(dims?.ankle??.073)+lift+.1*Math.abs(side)*max(0,movingFoot),step+s*.038*pose);
      ankle.lerp(V(s*.103,.155,-.023),sitting);
      const legsOut=trajectory(ankle,V(dims?-.521:-.596,.657,-1.17+s*.111),lying,.373);
      const kneeHint=V(.11*s,0,1).lerp(up,lying);
      const shoeAt=chain(hip,legsOut,kneeHint,dims?.thigh??.429,dims?.shin??.415,thigh,shin);
      const shoeQ=rot(walk*.22*sin(2*PI*swing),s*.061).slerp(rot(-1.23,-PI/2),lying);
      setPose(foot,shoeAt,shoeQ);

      const shoulder=dims?at(s*dims.shoulder.x,dims.shoulder.y,dims.shoulder.z):at(s*.179,.443,0);
      let wrist=at(s*(dims ? .211 : .237),dims ? .023 : -.076,.071-step*.95), fingers=V(s*.03,-.99,.11).normalize();
      const palm=V(-s,0,.17);
      const intent=(target,dir,w)=>{
        wrist.lerp(target,w);
        fingers.lerp(dir,w);
      };
      intent(pelvis.clone().add(V(s*.126,.079,.228)),V(-s*.17,-.29,.91),sitting);
      intent(at(s*.117,.04,.142),V(-s*.47,-.87,0).applyQuaternion(trunk),lying);
      if((s===-1&&(slide||(switching&&state.phoneHeld)))||
         (s===1&&(change||(switching&&!state.phoneHeld)))){
          const handle=slide?local(1.96+.815*door,1.15,-1.778):
            switching?local(-.54,.80,-1.96):sleeve;
          const d=slide?V(-.09,.32,.76):switching?V(.32,-.61,.7):V(.08,.43,.93);
          d.normalize();
          const amount=slide?envelope(.01,.18,.80,.99):switching?envelope():handOut;
          intent(handle.addScaledVector(d,switching?-.131:-.09),d,amount);
      }
      if(s===1){
        intent(support,up.clone().applyQuaternion(phone.quaternion),gripMix);
      }else{
        intent(at(-.184,.103,.081),V(.24,-.92,-.22),pose);
        // A small outward sweep with the free hand, relative to the torso
        // so the gesture also works seated or lying on the bed.
        if(gesture)intent(at(-.18-.15*phase(.28,.72),.34,.25),
          V(-.15,.81,.58).applyQuaternion(trunk),gesture);
        if(cosmetic){
          const d=V(.18,-.81,.39).lerp(V(.37,.89,-.33),face).normalize();
          intent(product.clone().addScaledVector(d,-.088),d,touch);
        }
        if(tap&&usingPhone){
          const pixel=touchPoint(screen,target,state.touch,t,time,dims ? .0025 : .008)
            .applyQuaternion(phone.quaternion).add(carry);
          const d=V(-.64,.30,-.71).normalize().applyQuaternion(phone.quaternion);
          palm.lerp(palm.clone().applyQuaternion(trunk),tap);
          // Aim the index pad, accounting for the lateral offset from the
          // wrist. The skinned hand's pointing axis is aligned in bindSkin.
          const pad=dims?d.clone().multiplyScalar(.127):V(.024,.151,0).applyQuaternion(align(d,palm));
          intent(pixel.sub(pad),d,tap);
          // Approach from the exposed edge and clear it on withdrawal.
          // A straight reach from the lap would pass through the handset.
          wrist.addScaledVector(V(.095,0,.07).applyQuaternion(phone.quaternion),4*tap*(1-tap));
        }else if(tap){
          const txt=a==='text', taps=txt?time*19:time*4.1;
          const pixel=offset(carry,phone.quaternion,.021*sin(taps*.43),txt?-.045+.011*cos(taps*.81):photo?-.053:-.03+.067*phase(.31,.5),
            .014+.019*(1+cos(taps))*.5);
          const d=V(-.64,.30,-.71).normalize().applyQuaternion(phone.quaternion);
          intent(pixel.addScaledVector(d,dims?-.129:-.15),d,tap);
        }
      }
      intent(at(s*.106,.30,.215),V(-s*.59,.67,-.12),dress);
      const elbowHint=V(s*.55,-.91,-.64).applyQuaternion(trunk);
      const handAt=chain(shoulder,wrist,elbowHint,dims?.upper??.293,dims?.lower??.264,upper,lower);
      if(fingers.lengthSq()<1e-6)fingers.set(0,-1,0);
      const handQ=align(fingers.normalize(),palm);
      setPose(hand,handAt,handQ); setPose(index,handAt,handQ);
      index.visible=(s===-1&&tap>.55)||(s===(state.phoneHeld?-1:1)&&switching&&envelope()>.55);
      hand.visible=!index.visible&&!(s===1&&grip.visible);
    }
    rig?.apply(body,makeup,phone,gripMix*held,tap);
    root.updateMatrixWorld(true);
  }

  let version=0;
  async function loadModel(input,map={}){
    const n=++version;
    const loader=new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
    const gltf=await (input instanceof ArrayBuffer?loader.parseAsync(input,''):loader.loadAsync(input));
    if(n!==version){releaseSkin(gltf.scene);return null}
    let next;
    try{next=bindSkin(gltf.scene,map)}
    catch(error){releaseSkin(gltf.scene);throw error}
    if(rig){root.remove(rig.model);releaseSkin(rig.model)}
    root.add(next.model); body.figure.visible=false;
    rig=next; grip.visible=false; update(lastState,lastTime);
    return next.names;
  }
  update({});
  return {root,phone,screen,eyes,update,loadModel};
}

// Release GPU allocations on repeated outfit swaps in the always-on loop.
function releaseSkin(model){
  const dispose=new Set();
  model.traverse(o=>{
    if(!o.isMesh)return;
    dispose.add(o.geometry);
    if(o.skeleton)dispose.add(o.skeleton);
    for(const m of [].concat(o.material)){
      dispose.add(m);
      for(const v of Object.values(m))if(v?.isTexture)dispose.add(v);
    }
  });
  for(const asset of dispose){
    if(asset.isTexture)asset.image?.close?.();
    asset.dispose();
  }
}

// The Turn skin has single-piece hands. Generate one additive curl per hand
// in bind space, leaving the typing index extended. Angle increases along
// each finger, maintaining arc length instead of shrinking the fingertips.
function fingerShape(mesh,wrist,left) {
  if(!mesh)return ()=>{};
  const g=mesh.geometry, positions=g.attributes.position;
  const attrs=g.morphAttributes;
  if(attrs.position&&!g.morphTargetsRelative)return ()=>{};
  const delta=new T.BufferAttribute(new Float32Array(positions.count*3),3);
  const unbind=mesh.matrixWorld.clone().invert();
  for(let i=0;i<positions.count;i++){
    const rest=V().fromBufferAttribute(positions,i);
    const p=rest.clone().applyMatrix4(mesh.matrixWorld).sub(wrist);
    const travel=-p.y, start=left ? .089 : .076;
    if(left&&p.z>.031){
      const wrap=smooth(.031,.042,p.z)*smooth(.033,.069,travel);
      p.x-=.017*wrap; p.y+=.009*wrap; p.z+=.026*wrap;
    }
    // The outer edge of the middle finger reaches 15 mm from the wrist
    // plane. Curl that edge too, or a vertex can reach past the index pad.
    else if(travel>start&&(left||p.z<.017)){
      const dir=left?-1:1,radius=left ? .029 : .024;
      const angle=(travel-start)/radius, r=radius-dir*p.x;
      p.x=dir*(radius-r*cos(angle));
      p.y=-start-r*sin(angle);
    }else continue;
    p.add(wrist).applyMatrix4(unbind).sub(rest);
    delta.setXYZ(i,p.x,p.y,p.z);
  }
  g.morphTargetsRelative=true;
  delta.name=left?'Grip':'Point';
  const slot=(attrs.position??=[]).push(delta)-1;
  if(attrs.normal)attrs.normal.push(new T.BufferAttribute(new Float32Array(positions.count*3),3));
  mesh.updateMorphTargets();
  return amount=>{mesh.morphTargetInfluences[slot]=amount};
}

// Bind the 29-joint Turn rig, Mixamo-style humanoids, or an explicitly mapped
// Y-up +Z-forward GLB in metres. The user's private skin stays external.
function bindSkin(model,map) {
  const normal=s=>s.toLowerCase().replace(/^mixamorig[0-9]*/,'').replace(/[^a-z0-9]/g,'');
  const nodes=new Map(), names={}, parts=[];
  model.updateMatrixWorld(true);
  model.traverse(o=>{
    if(o.isBone)nodes.set(normal(o.name),o);
    if(o.isSkinnedMesh){parts.push(o);o.castShadow=o.receiveShadow=true;o.frustumCulled=false}
  });
  if(!parts.length)throw Error('Expected skinned GLB');
  const bone=(key,...aliases)=>{
    const b=(map[key]?[map[key]]:[key,...aliases]).map(id=>nodes.get(normal(id))).find(Boolean);
    if(!b)throw Error('Missing bone '+key);
    names[key]=b.name;
    return {node:b,position:b.getWorldPosition(V()),rotation:b.getWorldQuaternion(Q())};
  };
  const hips=bone('hips','pelvis'), head=bone('head');
  const sides=['Right','Left'].map(side=>{
    const suffix=side[0];
    return {
      thigh:bone(side+'UpLeg','Thigh'+suffix,side+'UpperLeg'),
      shin:bone(side+'Leg','Shin'+suffix,side+'LowerLeg'),
      foot:bone(side+'Foot','Foot'+suffix),
      upper:bone(side+'Arm','UpperArm'+suffix,side+'UpperArm'),
      lower:bone(side+'ForeArm','Forearm'+suffix,side+'LowerArm'),
      hand:bone(side+'Hand','Hand'+suffix),
      elbow:nodes.get('elbow'+suffix.toLowerCase()),
      knee:nodes.get('knee'+suffix.toLowerCase()),
      patella:nodes.get('patella'+suffix.toLowerCase()),
      skin:parts.find(m=>normal(m.name)==='skin'+suffix.toLowerCase()),
    };
  });
  for(const [i,r] of sides.entries()){
    r.curl=fingerShape(parts.find(m=>normal(m.name)===(i?'surfacehandl':'surfacehandr')),r.hand.position,i===1);
  }
  const ref=sides[1], len=(a,b)=>a.position.distanceTo(b.position);
  const metrics={
    height:hips.position.y-.006, ankle:ref.foot.position.y+.001,
    hip:ref.thigh.position.x, thigh:len(ref.thigh,ref.shin), shin:len(ref.shin,ref.foot),
    shoulder:ref.upper.position.clone().sub(hips.position),
    upper:len(ref.upper,ref.lower), lower:len(ref.lower,ref.hand),
    neck:head.position.clone().sub(hips.position),
  };
  if(metrics.height<.4||metrics.height>1.6||metrics.hip<=0||metrics.shoulder.x<=0)
    throw Error('Expected metre scale, feet on ground and left side at +X');
  const face=parts.find(m=>m.morphTargetDictionary?.Eyelids!==undefined);
  const lip=[];
  if(face&&normal(face.name)==='surfaceexpression'&&!face.geometry.attributes.color){
    const positions=face.geometry.attributes.position;
    const colors=new T.BufferAttribute(new Float32Array(positions.count*3).fill(1),3);
    for(let i=0;i<positions.count;i++){
      const p=V().fromBufferAttribute(positions,i).applyMatrix4(face.matrixWorld).sub(head.position);
      const r=(p.x/.023)**2+((p.y-.019)/.007)**2;
      if(r<1&&p.z>.064)lip.push([i,1-smooth(.33,1,r)]);
    }
    face.geometry.setAttribute('color',colors);
    face.material.vertexColors=true;
  }
  let previousMakeup=null;
  function set(node,rotation) {
    const parent=node.parent.getWorldQuaternion(Q()).invert();
    node.quaternion.copy(parent.multiply(rotation));
  }
  function pose(ref,rotation){set(ref.node,rotation.clone().multiply(ref.rotation))}
  function boneDirection(ref,child,segment,base){
    const axis=child.position.clone().sub(ref.position).normalize().applyQuaternion(base);
    const desired=up.clone().applyQuaternion(segment.quaternion).applyQuaternion(model.parent.quaternion);
    const turn=Q().setFromUnitVectors(axis,desired).multiply(base);
    pose(ref,turn);
    return turn;
  }
  function apply(body,makeup,phone,hold,tap) {
    const parent=model.parent;
    parent.updateWorldMatrix(true,false);
    const base=parent.quaternion.clone();
    hips.node.position.copy(hips.node.parent.worldToLocal(parent.localToWorld(body.torso.position.clone())));
    const trunk=base.clone().multiply(body.torso.quaternion);
    pose(hips,trunk);
    pose(head,base.clone().multiply(body.head.quaternion));
    if(face)face.morphTargetInfluences[face.morphTargetDictionary.Eyelids]=1-body.blink.scale.y;
    if(previousMakeup!==makeup&&lip.length){
      const colors=face.geometry.attributes.color;
      const color=makeup==='coral'?[1.28,.47,.38]:makeup==='berry'?[1,.31,.65]:[1,1,1];
      for(const [i,w] of lip)colors.setXYZ(i,...color.map(c=>lerp(1,c,w)));
      colors.needsUpdate=true; previousMakeup=makeup;
    }
    for(let i=0;i<2;i++){
      const r=sides[i], l=body.limbs[i];
      const thigh=boneDirection(r.thigh,r.shin,l.thigh,trunk);
      const shin=boneDirection(r.shin,r.foot,l.shin,thigh);
      const upper=boneDirection(r.upper,r.lower,l.upper,trunk);
      const lower=boneDirection(r.lower,r.hand,l.lower,upper);
      pose(r.foot,base.clone().multiply(l.foot.quaternion));
      const palm=V(0,-1,0).applyQuaternion(lower);
      const fingers=up.clone().applyQuaternion(l.hand.quaternion).applyQuaternion(base);
      const handQ=Q().setFromUnitVectors(palm,fingers).multiply(lower);
      if(l.s===1 && hold>0) {
        // Palm behind the screen, thumb around the near edge. The optical
        // path stays clear of the fingers throughout a photo.
        const gripQ=align(V(-.79,-.6131,0).normalize(),V(-.6131,.79,0).normalize());
        handQ.slerp(base.clone().multiply(phone.quaternion).multiply(gripQ),hold);
      } else if(l.s===-1 && l.index.visible){
        const pointer=V(.0075,-.124,.025).normalize().applyQuaternion(handQ);
        handQ.premultiply(Q().setFromUnitVectors(pointer,fingers));
      }
      pose(r.hand,handQ);
      r.curl(l.s===1?hold:tap);
      if(r.elbow)set(r.elbow,upper.clone().slerp(lower,.5));
      const knee=thigh.clone().slerp(shin,.5);
      if(r.knee)set(r.knee,knee);
      if(r.patella)set(r.patella,knee);
      const angles=[0,15,30,45,60,76,92], flex=thigh.angleTo(shin)*180/PI;
      if(r.skin?.morphTargetDictionary)for(let j=1;j<angles.length;j++){
        const k=r.skin.morphTargetDictionary['Elastic '+angles[j]];
        if(k!==undefined)r.skin.morphTargetInfluences[k]=smooth(angles[j-1],angles[j],flex)*(j===6?1:1-smooth(angles[j],angles[j+1],flex));
      }
    }
  }
  return {model,names,metrics,apply};
}
