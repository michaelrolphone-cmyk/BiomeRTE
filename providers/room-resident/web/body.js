import {encodePhysicalValue,decodePhysicalValue,checkpointNative,installCheckpointNative,equalPhysicalValue} from './host_checkpoint.js';
import {AcceptedBodyBoundary} from './accepted_body_boundary.js';
// The resident's pose is expressed in metres relative to her feet. +Y is up,
// +Z is forward. Both the built-in character and imported skins use this pose.
import * as T from 'three';
import {RoundedBoxGeometry} from 'three/addons/geometries/RoundedBoxGeometry.js';
import {mergeGeometries} from 'three/addons/utils/BufferGeometryUtils.js';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {MeshoptDecoder} from 'three/addons/libs/meshopt_decoder.module.js';
import {performTrack,plantTrack} from './motion.js';
import {fitHands,articulate,postureFor,createGroomPoint,bindGroomReach} from './hands.js';
import {closetPose,portrait,ringPose} from './bedroom.js';
import catalog from './objects.json' with {type:'json'};
import {selfieAim} from './optics.js';
import {roomAttention} from './physical_attention.js';
import {textileReading} from './textile_physics.js';
import {wardrobeFinish,garmentControls,prepareBodySurface,expandWardrobe,ensureWardrobeCombination,wardrobeItemVisible,outfitSlots,motorBones} from './garments.js';
import {preparePortraitHair,prepareHairPigment,measureHair,bindLocks,hairContactSites} from './portrait_hair.js';
import * as direct from './articulation.js';
import {measureTactile,ownerDermisGrip,dermisInspection} from './body_tactile.js';

const V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z), Q=()=>new T.Quaternion();
const {sin,cos,PI,sqrt,max,min}=Math, clamp=x=>max(0,min(1,x));
const lerp=T.MathUtils.lerp, smooth=(a,b,x)=>T.MathUtils.smoothstep(x,a,b);
const rot=(x=0,y=0,z=0)=>Q().setFromEuler(new T.Euler(x,y,z,'YXZ'));
const vlerp=(a,b,t)=>a.clone().lerp(b,t);
const offset=(o,q,x,y,z)=>V(x,y,z).applyQuaternion(q).add(o);
const up=V(0,1,0), fwd=V(0,0,1);
// The neutral Portrait skin measures 1.54102 m from sole to crown, excluding
// hair, with 1 mm of sole clearance. The procedural preview has a different
// skeleton and a 226 mm crown above its head pivot. Scale both in room space
// so the cloth, tissue and joints still solve in their authored coordinates.
const stature=54*.0254, portraitScale=stature/1.54102;
const previewScale=stature/(.89+.574+.226-.001);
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
function makeCharacter(parent,preview){
  const figure=group(parent,'Resident');
  const skin=paint(0xbc7753), cheek=paint(0xc17052), mouth=paint(0x924539), iris=paint(0x312023);
  const hair=paint(0x352127,.65), light=paint(0x583132), white=paint(0xffeee2);
  if(preview){
    skin.color.setHex(0xefbd9c);cheek.color.setHex(0xe49781);iris.color.setHex(0x5c7888);
    hair.color.setHex(0xceaa69);light.color.setHex(0xf5dfad);
  }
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
    const [a,b,c]=(preview&&portrait[outfit])||outfits[outfit]||outfits.rose;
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
function chain(a,target,hint,l1,l2,upper,lower,jointFloor) {
  const axis=target.clone().sub(a), dist=axis.length();
  if(dist<1e-6)axis.copy(up);else axis.divideScalar(dist);
  const d=T.MathUtils.clamp(dist,Math.abs(l1-l2)+.0001,l1+l2-.0001);
  const along=(d*d+l1*l1-l2*l2)/(2*d);
  const pole=hint.clone().addScaledVector(axis,-hint.dot(axis));
  if(pole.lengthSq()<1e-9)pole.crossVectors(axis,V(.37,.41,.23));
  const height=sqrt(max(0,l1*l1-along*along));
  const b=a.clone().addScaledVector(axis,along);
  pole.normalize();
  if(jointFloor!=null&&height&&b.y+height*pole.y<jointFloor){
    // The elbow lies on a circle normal to the shoulder–wrist chord.
    // Pick the closest feasible pole on that circle, retaining both
    // segment lengths and the solved hand endpoint.
    const lift=V(0,1,0).addScaledVector(axis,-axis.y);
    const rise=lift.length();
    if(rise>1e-9){
      lift.normalize();
      const tangent=V().crossVectors(axis,lift).normalize();
      const y=T.MathUtils.clamp((jointFloor-b.y)/(height*rise),-1,1);
      const t=(tangent.dot(pole)<0?-1:1)*sqrt(max(0,1-y*y));
      pole.copy(lift).multiplyScalar(y).addScaledVector(tangent,t);
    }
  }
  b.addScaledVector(pole,height);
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

// Place complete steps between turns. At each end one foot has only half
// a swing to cover, starting and finishing beside its partner. Deriving the
// anchors from travelled metres also works when the viewer joins mid-step.
function walkingSegment(segment){
  if(!(segment?.length>0)||!Number.isFinite(segment.travel))return;
  const {length}=segment,steps=Math.ceil(length/.46),spacing=length/steps;
  const travel=T.MathUtils.clamp(segment.travel,0,length);
  const phase=travel/spacing,index=Math.round(phase);
  const start=max(index-.5,0),end=min(index+.5,steps);
  const swing=(phase-start)/(end-start);
  const from=max(0,index-1),to=min(steps,index+1);
  const scale=spacing/.46;
  return {
    stride:(phase+.5)/2,stance:index%2?1:-1,
    weight:scale*smooth(0,.5,min(phase,steps-phase)),
    plant:index*spacing-travel,
    step:lerp(from,to,smooth(0,1,swing))*spacing-travel,
    swing,clearance:scale*(end-start)
  };
}

// Resolve the current wearer on each call. A release callback stays bound to
// the original pattern even if the resident changes outfits while it is held.
export function bodyResolution(getPattern){
  return {
    requestFullResolution(){
      const pattern=getPattern();
      if(!pattern?.articles?.length||typeof pattern.requestFullResolution!=='function')
        throw Error('No built wardrobe pattern available for full resolution');
      return pattern.requestFullResolution();
    },
    inspectPhysicalLOD(){
      const pattern=getPattern();
      return pattern?.articles?.length?pattern.inspectPhysicalLOD():null;
    }
  };
}

export function buildBody(scene,{preview=false,nativeContact=null,capture=false}={}) {
  const root=group(scene,'Locomotion');
  const body=makeCharacter(root,preview), {torso,head,blink,limbs}=body;
  const {phone,grip,screen}=makePhone(root,body.skin);
  const eyes=group(root,'Eye camera'), lipstick=group(root,'Lipstick');
  const lipstickColor=paint(0xd94439);
  loft(lipstick,paint(0x32212a),[[-.052,.014,.014],[.008,.014,.014]]);
  loft(lipstick,paint(0xe7bf82,.3,.7),[[.008,.011,.011],[.039,.011,.011]]);
  loft(lipstick,lipstickColor,[[.039,.009,.009],[.057,.009,.009],[.063,.005,.005]]);
  const pad=mesh(root,new T.CylinderGeometry(.033,.033,.013,20),paint(0xfff3e8));
  let rig=null,lastState={},lastTime=0,measuredFabricHands={};

  let writing=false,localPhysicalDriver=null;
  function update(state,time=0,compute=false) {
    if(writing&&!compute)throw Error('Body transaction already in progress');
    lastState=state;lastTime=time;
    const {action:a,posture='standing',x=0,z=0,yaw=0,target}=state;
    const dims=rig?.metrics,handScale=dims?.handScale??1;
    const scale=rig?.wardrobe?portraitScale:!rig&&preview?previewScale:1;
    const units=1/scale;
    root.scale.setScalar(scale);
    // The room, cameras, phone and other props retain their physical size.
    for(const prop of [eyes,phone,lipstick,pad])prop.scale.setScalar(units);
    const t=clamp(state.progress||0), phase=(l,r)=>smooth(l,r,t);
    const envelope=(l=.04,r=.28,u=.72,v=.96)=>phase(l,r)*(1-phase(u,v));
    // The bed contact frame is fixed while a seated glance turns the upper body.
    const seatYaw=posture==='standing'?yaw:PI/2;
    const seatLook=T.MathUtils.clamp(Math.atan2(sin(yaw-seatYaw),cos(yaw-seatYaw)),-1.49,1.49);
    setPose(root,V(x,state.platform??0,z),rot(0,seatYaw));
    const inv=root.quaternion.clone().invert();
    const local=(x,y,z)=>V(x,y,z).sub(root.position).applyQuaternion(inv).multiplyScalar(units);
    const fixture=(id,x,y,z)=>{
      const pose=state.objects?.[id];
      if(!pose)return local(x,y,z);
      const [cx,cy,cz]=catalog[id].center;
      const p=V(x-cx,y-cy,z-cz).applyQuaternion(rot(0,pose[3])).add(V(...pose));
      return local(p.x,p.y,p.z);
    };
    const tools=fitHands(state,local,inv,handScale);
    // Lean toward the clamp during handoff. The left hand already has a
    // handset grip, so use its support point only for the stance solver.
    let reaches=tools;
    const transfer=state.ringPhoneMix;
    // Match the 1.1 second approach/withdrawal of the four second clamp
    // motion. Support continues through seating, including the shared frame
    // where the clamp and the solved left pads both touch the handset.
    const handoff=Number.isFinite(transfer)?(target==='mount'?1-phase(1-1.1/4,1):phase(0,1.1/4)):null;
    if(transfer>0&&handoff>0){
      const pose=ringPose(state.ringLight);
      const wrist=offset(local(...pose.position.toArray()),inv.clone().multiply(pose.quaternion),
        -.0645*units*handScale,-.082*units*handScale,-.026*units*handScale);
      reaches=[...tools,{side:1,wrist,weight:smooth(0,.5,transfer)*handoff}];
    }
    const stance=postureFor(reaches,dims);
    const phoneGrip=state.grip?.id==='phone'&&state.objects?.phone;
    const walking=!!state.moving;
    const segment=walking?walkingSegment(state.walkSegment):null;
    const walk=segment?.weight??(walking?envelope(0,.125,.875,1):0);
    const stride=segment?.stride??(state.distance||0)/.92;
    const sitting=posture==='standing'?(a==='sit'?phase(.01,.94):0):(a==='stand'?1-phase(.05,.99):1);
    const lying=posture==='lying'?(a==='sit'?1-phase(.02,.98):1):(a==='lie'?phase(.02,.98):0);
    const pivot=sin(PI*lying), lowering=sin(PI*sitting);
    const pose=a==='pose'&&!rig?.wardrobe?envelope():0;
    const groom=a==='hair'?envelope(.01,.26,.76,.99):0;
    const gesture=a==='style_room'?envelope():0;
    const slide=a==='open_closet'||a==='close_closet';
    const door=state.closetSlide??(a==='close_closet'?1-phase(.18,.80):phase(.18,.80));
    const change=a==='change'&&!state.motor, switching=a==='switch_lamp';
    const cosmetic=a==='apply'||a==='remove', pickup=a==='pick_up'||a==='put_down';
    const nearTable=pickup?(a==='pick_up'?1-phase(.30,.68):phase(.29,.67)):0;
    const touch=cosmetic&&!state.grip?envelope(.02,.25,.80,.98):0;
    const face=cosmetic&&!state.grip?envelope(.25,.44,.63,.80):0;
    const held=phoneGrip?(state.grip.held??0):pickup?1-nearTable:(state.phoneHeld||handoff!==null?1:0);
    const usingPhone=a==='phone'&&state.phoneHeld;
    const mounted=state.ringLight?.mounted;
    const mountMix=state.ringPhoneMix??(mounted?1:0);
    const read=(usingPhone||(!state.directRoom&&(a==='read'||a==='text')))?phase(.015,.24):0, photo=a==='photo'&&!mounted?phase(.01,.30):0;
    const selfie=state.lens==='front'?photo:0;
    const recording=state.captureKind==='video'?photo:0;
    const tap=usingPhone?(target==='inspect'?0:envelope(.09,.29,.79,.97)):
      !state.directRoom&&a==='text'?read:!state.directRoom&&a==='read'?envelope(.13,.32,.47,.76):photo*envelope(.38,.64,.78,.96);
    const look=a==='look'?envelope():0, wave=sin(2*PI*t);
    if(rig?.wardrobe){ensureWardrobeCombination(rig.wardrobe,state.outfit);if(change)ensureWardrobeCombination(rig.wardrobe,target);}
    const choice=change&&Object.hasOwn(rig?.wardrobe??outfits,target)?target:state.outfit;
    const rackShift=change?(1.92-closetPose(choice).x)*.86*envelope(0,.25,.7,1):0;
    const slideShift=slide?-.56*door*envelope(0,.22,.80,1):0;
    const lampShift=switching?(state.phoneHeld ? .492 : .29)*envelope():0;
    const side=rackShift+slideShift+lampShift+stance.shift;
    const bend=stance.bend+(touch-face)*.54 + (pickup&&!state.grip ? .52*envelope(.01,.25,.73,.99)*nearTable : 0)
      + (switching ? .57*envelope() : 0) + (change ? .19*envelope(.06,.28,.38,.53) : 0);
    const breath=sin(time*(a==='sleep'?1.12:1.62));
    // The right foot (-X) bears weight in the first half stride. The
    // opposite hip drops slightly as that leg swings through.
    const loadSide=-walk*sin(2*PI*stride), lead=walk*cos(2*PI*stride);
    const sway=.029*loadSide+.006*(1-walk)*sin(time*.86)+pose*.062;
    const sole=scale===1?0:.001;
    const pelvis=V(side+sway,(dims?.height??.89)-sole-.019*walk*(1+cos(4*PI*stride))-.065*bend-stance.squat,-.065*bend-.12*stance.squat);
    pelvis.lerp(V(0,.675,-.454).multiplyScalar(units),sitting);
    // Fold at the hips before transferring the load back to the mattress.
    // The same path in reverse brings the shoulders over the feet to rise.
    pelvis.z+=.066*lowering;
    pelvis.lerp(V(.215,.704,-1.17).multiplyScalar(units),lying); pelvis.y+=.068*pivot;
    const hinge=sin(PI*(sitting+.09*lowering));
    const pitch=.024+.009*breath+bend+.46*hinge+.078*sitting+.17*pivot;
    const twist=seatLook*.42*sitting-.067*lead+.46*pose*wave+.20*look*wave;
    const trunk=rot(pitch,twist-.5*PI*lying,-sway*.63).slerp(rot(-PI/2+.044,-PI/2),lying);
    let chestFrame=pelvis,hipTurn=trunk;
    if(dims?.axis){
      // A seated glance belongs to the spine. Keep the hip sockets facing
      // the seat and let the shoulders turn against the leading leg in gait.
      const {lumbar,ribs}=dims.axis;
      hipTurn=rot(.076+bend+.32*hinge-.13*sitting+.17*pivot,
        .084*lead,.036*loadSide+.003*(1-walk)*(1-sitting)*sin(time*.86)).slerp(trunk,lying);
      const spineTurn=hipTurn.clone().slerp(trunk,.48);
      spineTurn.multiply(rot(-.069*(1-sitting)*(1-lying)));
      body.hipTurn=hipTurn;
      body.spineTurn=spineTurn;
      // Evaluate both rest offsets around their own pivots. Translate
      // chest-local IK targets by exactly the same change as the skeleton.
      const delta=lumbar.clone().applyQuaternion(hipTurn)
        .add(ribs.clone().applyQuaternion(spineTurn))
        .sub(lumbar.clone().add(ribs).applyQuaternion(trunk));
      // The two-hand reach planner works from a calibrated shoulder frame.
      // Shift the root as the grasp closes, keeping the curve and arm length.
      if(tools.length){
        const gripWeight=Math.max(...tools.map(h=>h.weight));
        pelvis.addScaledVector(delta,-gripWeight);
      }
      chestFrame=pelvis.clone().add(delta);
      // The crouch estimate uses a neutral shoulder. Spend a final, bounded
      // weight shift on any reach lost to the actual stride and spine twist.
      // Move hip and chest together so the IK keeps both arm lengths intact.
      for(const hand of tools){
        const {x,y,z}=dims.shoulder;
        const toward=hand.wrist.clone().sub(offset(chestFrame,trunk,hand.side*x,y,z));
        const missing=toward.length()-(dims.upper+dims.lower-.001);
        if(missing<=0)continue;
        toward.setLength(min(.015,missing)*hand.weight);
        toward.y=min(toward.y,stance.squat);
        pelvis.add(toward);
        chestFrame.add(toward);
      }
    }
    setPose(torso,pelvis,trunk);
    const at=(x,y,z)=>offset(chestFrame,trunk,x,y,z);
    const neck=dims?at(...dims.neck.toArray()):at(0,.574,.008);
    const gaze=-.14*gesture+(rig?.wardrobe ? .48 : .60)*read+.095*held+.32*bend+.17*photo-(rig?.wardrobe ? .25 : .15)*selfie
      +(change?-.16*envelope():0)+.13*groom;
    const headQ=trunk.clone().multiply(rot(gaze+.02*sin(.77*time),seatLook*.58*sitting*(1-read)*(1-selfie)+.20*look*wave+.122*pose+.10*held+.26*gesture*(2*t-1),.085*pose));
    setPose(head,neck,headQ);
    const gather=rig?.groomReach?.(state,neck,headQ);
    // The first-person camera sits out in front of the face to avoid
    // clipping through the hair. Focus photographs on the eyes themselves.
    eyes.userData.eyeRelief=rig?.wardrobe ? .040 : dims ? 0 : .022;
    setPose(eyes,offset(neck,headQ,0,.093,dims ? .113 : .138),headQ.clone().multiply(rot(0,PI)));
    blink.scale.y=a==='sleep' ? .04 : 1-.95*Math.pow(max(0,cos(1.37*time)),185);
    const makeup=cosmetic&&t>.54?(a==='remove'?'none':target):state.makeup;
    const outfit=state.motor?.incoming?target:change&&t>=.55?choice:state.outfit;
    body.style(outfit,makeup);
    const handOut=change?envelope(.06,.30,.55,.67):0;
    // Follow the front sleeve as the selected garment moves off its rail.
    const rack=closetPose(choice,t,state.objects), width=rig?.wardrobe ? .175 : .193;
    const sleeve=local(rack.x-width*cos(rack.angle),rack.y-.23,rack.z+width*sin(rack.angle));
    const dress=change?envelope(.55,.65,.7,.90):0;

    // Both lenses and Android surface share the integrated handset pose.
    const restPhone=state.objects?.phone??catalog.phone.center;
    const table=state.objects?.phone?local(...restPhone):fixture('vanity',...restPhone);
    const flat=inv.clone().multiply(rot(-PI/2,restPhone[3]??state.objects?.vanity?.[3]??0));
    const routine=at(.121,.214+.009*breath,.267);
    const center=routine.lerp(at(.04,.397,.382),read).lerp(at(.036,.557,.403),photo);
    // Leave headroom for the taller bun on the built-in character.
    if(!dims && selfie)center.addScaledVector(fwd.clone().applyQuaternion(trunk),.045*selfie);
    if(recording){
      // A small, continuous handheld drift, solved through both arms below.
      center.addScaledVector(V(.006*sin(1.9*time),.004*breath,.003*sin(2.5*time)),recording);
    }
    const aim=selfie?selfieAim(center.clone().multiplyScalar(scale),
      (rig?.wardrobe?offset(neck,headQ,0,.057,.103):eyes.position.clone()).multiplyScalar(scale)):rot(0,PI+seatLook*.42*sitting);
    const pq=trunk.clone().multiply(rot(-.81+.21*read,PI)).slerp(aim,photo);
    if(recording)pq.multiply(rot(.006*breath,.007*sin(1.9*time),.008*sin(2.3*time)));
    const gripMix=phoneGrip?(state.grip.hands[0]?.weight??0):pickup?(a==='pick_up'?phase(.02,.3):1-phase(.67,.98)):(handoff??held);
    const carry=phoneGrip?table:trajectory(table,center,held,.104);
    const orientation=flat.slerp(pq,held);
    if(mountMix>0){
      // The Android screen and both lens nodes stay on the same handset.
      // Cancel the resident's evolving transform, including her platform.
      const pose=ringPose(state.ringLight);
      carry.lerp(local(...pose.position.toArray()),mountMix);
      orientation.slerp(inv.clone().multiply(pose.quaternion),mountMix);
    }
    setPose(phone,carry,orientation);
    const support=rig?.wardrobe?
      offset(carry,phone.quaternion,lerp(-.046,-.0645,held)*units*handScale,-.082*units*handScale,lerp(.021,-.026,held)*units*handScale):
      offset(carry,phone.quaternion,-.046,lerp(-.084,dims?-.071:-.084,held),lerp(.021,dims?-.025:-.012,held));
    grip.visible=gripMix>.94&&held>.09&&!rig;

    const tube=a==='remove'?local(.424,.765,-1.972):local(.32,.84,-1.97);
    const mouth=offset(neck,headQ,.016*sin(t*43),dims ? .019 : .034,dims ? .082 : .118);
    const tubeQ=rot(-1.22*face,0,-.12*face);
    const contact=mouth.clone().sub(V(0,.065*units,0).applyQuaternion(tubeQ));
    const product=trajectory(tube,contact,face,.047);
    setPose(lipstick,product,tubeQ);
    lipstickColor.color.setHex(target==='berry'?0x9c1945:0xd94439);
    lipstick.visible=!state.grip&&a==='apply'&&t>=.25&&t<.80;
    setPose(pad,product,tubeQ);
    pad.visible=!state.grip&&a==='remove'&&t>=.25&&t<.80;
    if(pad.visible)pad.position.addScaledVector(up.clone().applyQuaternion(tubeQ),.053);

    for(const limb of limbs){
      const {s,thigh,shin,foot,upper,lower,hand,index}=limb;
      const cycle=(stride+(s>0 ? .5 : 0))%1;
      const planted=segment?.stance===s;
      const swing=segment?(planted?0:segment.swing):max(0,2*cycle-1);
      // During stance the foot travels backward by the distance the root
      // advances. During swing the toe arcs over the floor to the next plant.
      // Match the stance velocity at both ends of swing, so the foot
      // leaves and meets the floor at zero velocity in world space.
      const step=segment?(planted?segment.plant:segment.step):
        walk*(cycle<.5 ? .23-.92*cycle : -.23+.46*(2*smooth(0,1,swing)-swing));
      const arc=sin(PI*swing);
      const clearance=segment?.clearance??walk;
      const lift=.08*clearance*arc*arc*(1.6-.6*arc*arc);
      const movingFoot=sin(4*PI*t)*s;
      const sidestep=side-stance.shift+s*.12*sin(PI*t*4)*Math.abs(side-stance.shift);
      const hip=pelvis.clone().add(V(s*(dims?.hip??.086),0,0).applyQuaternion(hipTurn));
      const ankle=V(s*.105*units+sidestep,(dims?.ankle??.073)-sole+lift+.1*Math.abs(side-stance.shift)*max(0,movingFoot),step*units+s*.038*pose);
      if(s>0&&state.step)ankle.y+=state.step*units;
      ankle.lerp(V(s*.103,.155,-.023),smooth(.76,1,sitting));
      const legsOut=trajectory(ankle,V(dims?-.521:-.596,.657,-1.17+s*.111).multiplyScalar(units),lying,.373);
      const kneeHint=V(.11*s,0,1).lerp(up,lying);
      const shoeAt=chain(hip,legsOut,kneeHint,dims?.thigh??.429,dims?.shin??.415,thigh,shin);
      const shoeQ=rot(clearance*.22*arc*sin(2*PI*swing),s*.061).slerp(rot(-1.23,-PI/2),lying);
      setPose(foot,shoeAt,shoeQ);

      const shoulder=dims?at(s*dims.shoulder.x,dims.shoulder.y,dims.shoulder.z):at(s*.179,.443,0);
      let wrist=at(s*(dims ? .211 : .237),dims ? .023 : -.076,.071-step*.95), fingers=V(s*.03,-.99,.11).normalize();
      const palm=V(-s,0,.17);
      const intent=(target,dir,w)=>{
        wrist.lerp(target,w);
        fingers.lerp(dir,w);
      };
      if(groom){
        // Raise the hands outside the shoulders, gather behind the ears,
        // then comb down the loose lengths or follow the left-side braid.
        const sweep=phase(.23,.5),release=phase(.54,.8);
        const braid=target==='HairBraid'&&s===1;
        const p=V(s*.121,.025,.112).lerp(V(s*.128,-.045,-.005),sweep)
          .lerp(V(s*.145,braid?-.191:-.127,braid ? .128 : .107),release);
        p.x+=s*.013*sin(PI*sweep);
        const dir=V(-s*.18,.83,-.55).lerp(V(-s*.30,.41,-.77),sweep)
          .lerp(V(-s*.44,.88,-.14),release).normalize();
        intent(p.applyQuaternion(headQ).add(neck),dir.applyQuaternion(headQ),groom);
        wrist.addScaledVector(V(s*.14,0,.19).applyQuaternion(trunk),4*groom*(1-groom));
      }
      intent(pelvis.clone().add(V(s*.126,.079,.228)),V(-s*.17,-.29,.91),sitting);
      intent(at(s*.117,.04,.142),V(-s*.47,-.87,0).applyQuaternion(trunk),lying);
      if((s===-1&&(slide||(switching&&state.phoneHeld)))||
         (s===1&&(change||(switching&&!state.phoneHeld)))){
          const handle=slide?fixture('closet',1.96+.815*door,1.15,-1.778):
            switching?fixture('vanity',-.54,.80,-1.96):sleeve;
          const d=slide?V(-.09,.32,.76):switching?V(.32,-.61,.7):V(.08,.43,.93);
          d.normalize();
          const amount=slide?envelope(.01,.18,.80,.99):switching?envelope():handOut;
          const reach=switching ? .131 : change&&rig?.wardrobe ? .081 : .09;
          intent(handle.addScaledVector(d,-reach*handScale),d,amount);
      }
      if(s===1){
        intent(support,up.clone().applyQuaternion(phone.quaternion),gripMix);
      }else{
        intent(at(-.184,.103,.081),V(.24,-.92,-.22),pose);
        // A small outward sweep with the free hand, relative to the torso
        // so the gesture also works seated or lying on the bed.
        if(gesture)intent(at(-.18-.15*phase(.28,.72),.34,.25),
          V(-.15,.81,.58).applyQuaternion(trunk),gesture);
        if(cosmetic&&!state.grip){
          const d=V(.18,-.81,.39).lerp(V(.37,.89,-.33),face).normalize();
          intent(product.clone().addScaledVector(d,-.088*handScale),d,touch);
        }
        if(tap&&usingPhone){
          const pixel=touchPoint(screen,target,state.touch,t,time,rig?.wardrobe ? .0056 : dims ? .0025 : .008)
            .multiplyScalar(units).applyQuaternion(phone.quaternion).add(carry);
          const d=V(-.64,.30,-.71).normalize().applyQuaternion(phone.quaternion);
          palm.lerp(palm.clone().applyQuaternion(trunk),tap);
          // Aim the index pad, accounting for the lateral offset from the
          // wrist. The skinned hand's pointing axis is aligned in bindSkin.
          const pad=dims?d.clone().multiplyScalar(.127*handScale):V(.024,.151,0).applyQuaternion(align(d,palm));
          intent(pixel.sub(pad),d,tap);
          // Approach from the exposed edge and clear it on withdrawal.
          // A straight reach from the lap would pass through the handset.
          wrist.addScaledVector(V(.095,0,.07).applyQuaternion(phone.quaternion),4*tap*(1-tap));
        }else if(tap){
          const txt=a==='text', taps=txt?time*19:time*4.1;
          const pixel=offset(carry,phone.quaternion,.021*sin(taps*.43),txt?-.045+.011*cos(taps*.81):photo?-.053:-.03+.067*phase(.31,.5),
            .014+.019*(1+cos(taps))*.5);
          const d=V(-.64,.30,-.71).normalize().applyQuaternion(phone.quaternion);
          intent(pixel.addScaledVector(d,dims?-.129*handScale:-.15),d,tap);
        }
      }
      intent(at(s*.106,.30,.215),V(-s*.59,.67,-.12),dress);
      const gathering=gather?.side===s?gather:null;
      const contact=tools.find(h=>h.side===s)??gathering;
      limb.contact=contact;
      if(contact){
        intent(contact.wrist,V(0,-1,0).applyQuaternion(contact.rotation),contact.weight);
        if(contact.sweepRadius){
          const w=contact.weight;
          wrist.y+=4*w*(1-w)*contact.sweepRadius;
        }
      }
      const elbowHint=V(s*.55,-.91,-.64).applyQuaternion(trunk);
      if(groom)elbowHint.lerp(V(s,.06,.83).applyQuaternion(trunk),groom);
      if(gathering){
        const w=gathering.weight;
        wrist.addScaledVector(V(s*.112,0,.136).applyQuaternion(trunk),4*w*(1-w));
        elbowHint.lerp(V(s,-.18,.58).applyQuaternion(trunk),w);
      }
      const handAt=chain(shoulder,wrist,elbowHint,dims?.upper??.293,dims?.lower??.264,upper,lower,contact?.elbowFloor);
      if(fingers.lengthSq()<1e-6)fingers.set(0,-1,0);
      const handQ=align(fingers.normalize(),palm);
      setPose(hand,handAt,handQ); setPose(index,handAt,handQ);
      index.visible=(s===-1&&tap>.55)||(s===(state.phoneHeld?-1:1)&&switching&&envelope()>.55);
      hand.visible=!index.visible&&!(s===1&&grip.visible);
    }
    measuredFabricHands={};
    if(state.grip?.id==='quilt'){
      root.updateMatrixWorld(true);
      for(const h of tools){
        const limb=limbs.find(l=>l.s===h.side),command=state.grip.hands.find(a=>a.side===h.side);
        if(!limb||!command)continue;
        // The solved wrist, NOT its IK target: residual reach error moves
        // the opposition point equally. An unreachable attempt cannot stick.
        const offset=root.localToWorld(limb.hand.position.clone()).sub(root.localToWorld(h.wrist.clone()));
        const midpoint=V(...command.thumb).lerp(V(...command.fingers[0]),.5).add(offset);
        measuredFabricHands[h.side===1?'left':'right']=midpoint.toArray();
      }
    }
    const pending=rig?.apply(body,makeup,phone,gripMix*held,tap,state,time,eyes,outfit,compute);
    if(pending)return pending.then(()=>root.updateMatrixWorld(true));
    root.updateMatrixWorld(true);
  }

  let version=0;
  async function loadModel(input,map={}){
    const n=++version;
    const loader=new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
    const gltf=await (input instanceof ArrayBuffer?loader.parseAsync(input,''):loader.loadAsync(input));
    if(n!==version){releaseSkin(gltf.scene);return null}
    return install(gltf.scene,()=>bindSkin(gltf.scene,map));
  }
  async function loadPortrait(gltf,physics,kit,{cooperative=false}={}){
    const n=++version;
    let prepared;
    try{
      prepared=await bindPortrait(gltf,physics,kit,nativeContact);
    }catch(error){
      releaseSkin(gltf.scene);
      throw error;
    }
    if(n!==version){releaseSkin(gltf.scene);return null}
    return install(gltf.scene,()=>prepared,cooperative);
  }
  // A bad field file can fail on the first deformation. Keep the previous
  // model until the new model is fully dressed and has solved a frame.
  async function install(model,bind,cooperative=false){
    if(writing){releaseSkin(model);throw Error('Body transaction already in progress');}
    const previous=rig;
    try{
      rig=bind();
      root.add(model);body.figure.visible=false;
      // The initial garment placement can itself be an expensive solve.
      // Retain the same first sample, once, before exposing the new rig.
      if(cooperative)await updateAsync(lastState,lastTime);
      else update(lastState,lastTime);
    }catch(error){
      root.remove(model);releaseSkin(model);
      rig=previous;body.figure.visible=!rig;
      update(lastState,lastTime);
      throw error;
    }
    if(previous){root.remove(previous.model);releaseSkin(previous.model)}
    return rig.names;
  }
  update({});
  function posePoints(surfaceDetail=true){
    // The same evaluated joints used by the actual renderer; do not infer
    // the body from its RGB image or use a different animation clock.
    if(rig?.poseJoints){
      const points=Object.fromEntries(Object.entries(rig.poseJoints).filter(([,node])=>node?.isObject3D)
        .map(([name,node])=>[name,node.getWorldPosition(V()).toArray()]));
      // The actual facial rig's first 468 vertices are its authored anatomical
      // landmarks, after lips, jaw, eyes, contacts and dermis have deformed them.
      // No detector is substituted when this rig is absent.
      let surface;
      if(surfaceDetail)rig.model.traverse(o=>{if(o.isMesh&&o.material?.name==='Silk face.png'&&o.geometry?.attributes.position?.count>=468)surface=o});
      if(surface){
        surface.updateWorldMatrix(true,false);
        for(let i=0;i<468;i++){
          const pt=surface.getVertexPosition(i,V());points['Face'+String(i).padStart(3,'0')]=surface.localToWorld(pt).toArray();
        }
        points.Nose=points.Face001;points.EyeL=points.Face263.map((v,i)=>(v+points.Face362[i])/2);points.EyeR=points.Face033.map((v,i)=>(v+points.Face133[i])/2);
      }
      return points;
    }
    const points={Pelvis:torso.getWorldPosition(V()).toArray(),Head:head.getWorldPosition(V()).toArray(),
      Nose:head.localToWorld(V(0,.068,.113)).toArray()};
    for(const l of limbs){
      const suffix=l.s===1?'L':'R';
      for(const [name,node] of Object.entries({Thigh:l.thigh,Shin:l.shin,Foot:l.foot,UpperArm:l.upper,Forearm:l.lower,Hand:l.hand}))
        points[name+suffix]=node.getWorldPosition(V()).toArray();
    }
    return points;
  }
  function fabricBody(){
    const all=posePoints(false), joints={};
    for(const key of ['Pelvis','Spine','Neck','Head','Nose',...['L','R'].flatMap(s=>['Thigh','Shin','Foot','UpperArm','Forearm','Hand'].map(k=>k+s))])if(all[key])joints[key]=all[key];
    if(!joints.Neck&&joints.UpperArmL&&joints.UpperArmR)joints.Neck=V(...joints.UpperArmL).lerp(V(...joints.UpperArmR),.5).toArray();
    const pads={};if(rig?.quiltPads)for(const side of ['left','right']){
      const pair=rig.quiltPads(side);if(pair)pads[side]=pair;
    }
    const pose={joints,hands:measuredFabricHands,pads,physicalFrame:rig?.physicalFrame?.(lastState),garmentSurface:rig?.quiltClothing,textileSurfaces:rig?.textileSurfaces};
    pose.physicalAttention=roomAttention(lastState,pose,lastState.textiles,eyes);
    return pose;
  }
  // The Mac simulation awaits the exact contact result before publishing
  // this pose or sampling sensors. Desktop, editor and replay remain synchronous.
  const acceptedBoundary=new AcceptedBodyBoundary();
  function applyWardrobePose(pose){
    let i=0;root.traverse(o=>{
      const saved=pose[i++];
      if(o.name!==saved?.name||o.type!==saved.type||!saved.position?.isVector3||!saved.quaternion?.isQuaternion||!saved.scale?.isVector3||
        o.morphTargetInfluences?.length!==saved.morph?.length)throw RangeError('Durable body node topology changed');
      o.position.copy(saved.position);o.quaternion.copy(saved.quaternion);o.scale.copy(saved.scale);o.visible=saved.visible;
      if(saved.morph)for(let j=0;j<saved.morph.length;j++)o.morphTargetInfluences[j]=saved.morph[j];
    });
    if(i!==pose.length)throw RangeError('Durable body node count changed');
    root.updateMatrixWorld(true);rig?.restoreWardrobeSkeleton?.();
  }
  function rememberAcceptedWardrobe(raw,state){
    const {wardrobeCheckpoint,...retained}=state;
    const phase=rig?.physiologyClock?.()??lastTime;
    return acceptedBoundary.remember(raw,retained,phase,encodePhysicalValue({hands:measuredFabricHands,reading:rig?.acceptedArticulationReading?.()}));
  }
  async function rollbackAcceptedWardrobe(){
    const parent=acceptedBoundary.parent;
    if(writing||!rig||!parent)return false;
    const encoded=JSON.parse(parent.raw),row=decodePhysicalValue(encoded);
    localPhysicalDriver?.invalidate();
    try{
      rig.restoreAcceptedPattern(row);
      applyWardrobePose(row.pose);
      rig.restoreAcceptedNative(row,parent.state);
      rig.verifyAcceptedWardrobe(encoded);
    }catch(error){
      // A genuine layer/rig change may require the existing exact
      // zero-time rebind. It is never a physical candidate or acceptance.
      try{
        await updateAsync({...parent.state,wardrobeCheckpoint:row,physicalRecoveryRestored:true,
          physicalRecoveryReconstructed:true,shutter:null,viewCapture:null},parent.time);
        rig.verifyAcceptedWardrobe(encoded);
      }catch(rebind){console.warn('Accepted body restore requires rebind',rebind.message);return false;}
    }
    const small=decodePhysicalValue(parent.small);
    lastState=parent.state;lastTime=parent.time;
    measuredFabricHands=small.hands;rig.restoreAcceptedArticulationReading?.(small.reading,parent.state);
    return true;
  }
  async function updateAsync(state,time=0){
    if(writing)throw Error('Body transaction already in progress');
    writing=true;
    const owner=rig;
    owner?.setLocalPhysicalCandidate?.(localPhysicalDriver?(...args)=>localPhysicalDriver.propose(...args,state):null);
    try{
      await update(state,time,true);
      const pose=state.wardrobeCheckpoint?.pose;
      if(pose)applyWardrobePose(pose);
    }finally{owner?.setLocalPhysicalCandidate?.(null);writing=false;}
  }
  function checkpoint(ops){
    const pose=[];
    root.traverse(o=>!ops.exclude?.(o)&&pose.push({name:o.name,type:o.type,visible:o.visible,position:o.position,
      quaternion:o.quaternion,scale:o.scale,morph:o.morphTargetInfluences}));
    return {lastTime,measuredFabricHands,pose,native:rig?.checkpoint?.(ops)};
  }
  function restoreCheckpoint(row,state,ops,shift){
    if(!!row.native!==!!rig?.checkpoint)throw RangeError('Body rig mismatch');
    let index=0;
    root.traverse(o=>{
      if(ops.exclude?.(o))return;
      const item=row.pose[index++];
      if(o.name!==item?.name||o.type!==item.type||!item.position?.isVector3||
        !item.quaternion?.isQuaternion||!item.scale?.isVector3||
        o.morphTargetInfluences?.length!==item.morph?.length)throw RangeError('Body topology mismatch');
      o.position.copy(item.position);o.quaternion.copy(item.quaternion);o.scale.copy(item.scale);
      o.visible=item.visible;
      if(item.morph)for(let i=0;i<item.morph.length;i++)o.morphTargetInfluences[i]=item.morph[i];
    });
    if(index!==row.pose.length)throw RangeError('Body topology mismatch');
    lastState=state;({lastTime,measuredFabricHands}=row);
    root.updateMatrixWorld(true);
    rig?.restoreCheckpoint?.(row.native,state,ops,shift);
  }
  function durableWardrobe(){
    const row=rig?.wardrobeCheckpoint?.();if(!row)return null;
    const pose=[];root.traverse(o=>pose.push({name:o.name,type:o.type,visible:o.visible,position:o.position,quaternion:o.quaternion,scale:o.scale,morph:o.morphTargetInfluences}));
    return {...row,pose};
  }
  return {root,phone,screen,eyes,update,updateAsync,loadModel,loadPortrait,posePoints,fabricBody,
    rememberAcceptedWardrobe,rollbackAcceptedWardrobe,physiologyClock:()=>rig?.physiologyClock?.()??lastTime,provisionalBodyTarget:(state,cursor)=>acceptedBoundary.target(state,cursor),
    wardrobeRecovery:()=>rig?.wardrobeRecovery?.(lastState),
    wardrobeCheckpoint:durableWardrobe,
    wardrobeCheckpointRevision:()=>rig?.wardrobeCheckpointRevision?.(),
    wardrobeCheckpointFrame:()=>rig?.physicalFrame?.(lastState,true),
    get writing(){return writing;},setLocalPhysicalDriver(driver){localPhysicalDriver=driver;},checkpoint,restoreCheckpoint,
    captureSimulation(){return capture?rig?.captureSimulation?.():undefined},
    refreshPresentation(){return rig?.refreshHair?.()},
    get fabricReady(){return !!rig?.fabric},
    ...bodyResolution(()=>rig?.physicalPattern),
    get fabricHeld(){return !!rig?.fabric?.held},
    get dermisAwake(){return !!rig?.dermis?.awake()},
    dermis(command,camera,scene){return rig?.dermis?.input(command,camera,scene)??false;},
    dermisEvidence(){return rig?.dermis?.evidence()??null;},
    inspectDermis(enabled,paint){return rig?.inspectDermis?rig.inspectDermis(enabled,paint):paint();},
    clothingFit(){return rig?.fabric?.fit()??null},
    hairFit(){return rig?.hairFit?.()??null},
    toolSense(state){return rig?.toolSense?.(state)??null},
    articulationSense(state,shapes,external,profile){
      const r=rig?.articulationSense?.(state,shapes,external,profile);
      if(!r)return null;
      r.phonePose={position:phone.getWorldPosition(V()).toArray(),rotation:phone.getWorldQuaternion(Q()).toArray()};
      return r;
    },
    fabric(command,camera,occluders=[]){
      return rig?.fabric?.input(command,camera,[phone,...occluders])??false;
    }};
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
function bindSkin(model,map,nativeHands=false) {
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
  const articulated=nativeHands&&nodes.get('spine')?.parent===hips.node&&
    nodes.get('chest')?.parent===nodes.get('spine');
  const spine=articulated&&bone('Spine'),chest=articulated&&bone('Chest');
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
  if(!nativeHands)for(const [i,r] of sides.entries()){
    r.curl=fingerShape(parts.find(m=>normal(m.name)===(i?'surfacehandl':'surfacehandr')),r.hand.position,i===1);
  }
  const ref=sides[1], len=(a,b)=>a.position.distanceTo(b.position);
  const metrics={
    axis:articulated&&{lumbar:spine.position.clone().sub(hips.position),
      ribs:chest.position.clone().sub(spine.position)},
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
    const hipTurn=articulated?base.clone().multiply(body.hipTurn):trunk;
    pose(hips,hipTurn);
    if(articulated){
      pose(spine,base.clone().multiply(body.spineTurn));
      pose(chest,trunk);
    }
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
      const thigh=boneDirection(r.thigh,r.shin,l.thigh,hipTurn);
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
        if(nativeHands)gripQ.multiply(rot(-.097,-.016,-.152));
        handQ.slerp(base.clone().multiply(phone.quaternion).multiply(gripQ),hold);
      } else if(l.index.visible && (nativeHands||l.s===-1)){
        const pointer=V(-l.s*.0075,-.124,.025).normalize().applyQuaternion(handQ);
        handQ.premultiply(Q().setFromUnitVectors(pointer,fingers));
      }
      if(l.contact)handQ.slerp(base.clone().multiply(l.contact.rotation),l.contact.weight);
      pose(r.hand,handQ);
      r.curl?.(l.s===1?hold:tap);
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
  const poseJoints={...Object.fromEntries(nodes),Pelvis:hips.node,Head:head.node};
  if(spine)poseJoints.Spine=spine.node;
  if(chest)poseJoints.Chest=chest.node;
  for(const [i,side] of sides.entries()){
    const suffix=i?'L':'R';
    for(const [key,value] of Object.entries({Thigh:side.thigh,Shin:side.shin,Foot:side.foot,UpperArm:side.upper,Forearm:side.lower,Hand:side.hand}))
      poseJoints[key+suffix]=value.node;
  }
  return {model,names,metrics,apply,poseJoints};
}

// Portrait's animation contains two consecutive performances and a joint
// calibration sequence. Sample only the performances. Sampling by absolute
// time also works when the renderer joins an already-running action.
function performances(clip,joints,face){
  if(!clip || clip.duration<539/30)throw Error('Missing Portrait dance tracks');
  const tracks=[];
  for(const track of clip.tracks){
    const [name,channel]=track.name.split('.');
    const bone=joints[name],curve=track.createInterpolant();
    if(name===face.name&&channel==='morphTargetInfluences'){
      const weights=face.morphTargetInfluences;
      tracks.push((time,w)=>{
        const sample=curve.evaluate(time);
        for(let i=0;i<weights.length;i++)weights[i]=lerp(weights[i],sample[i],w);
      });
    }else if(bone&&!/^(Knee|Patella)/.test(name)){
      // The native joint solver rebuilds the kneecaps and corrective shapes.
      const v=V(),q=Q();
      if(channel==='position')tracks.push((t,w)=>bone.position.lerp(v.fromArray(curve.evaluate(t)),w));
      if(channel==='quaternion')tracks.push((t,w)=>bone.quaternion.slerp(q.fromArray(curve.evaluate(t)).normalize(),w));
    }
  }
  return (frame,weight)=>{
    for(const sample of tracks)sample(frame/30,weight);
  };
}

// Align the lowest heel, ball or toe with the floor when an angle edit
// changes the length of the supporting leg. Preserve jumps in the recording.
function ground(joints,pose){
  let height=Infinity;
  for(const foot of [joints.FootL,joints.FootR]){
    foot.updateWorldMatrix(true,false);
    for(const z of [-.034,.044,.111])for(const x of [-.023,.023]){
      height=min(height,V(x,-.067,z).applyMatrix4(foot.matrixWorld).y);
    }
  }
  // An extreme bilateral hip bend can put both feet above the hips. Keep
  // the pelvic floor clear of the rug even when neither leg can support it.
  const hips=joints.Pelvis.position;
  hips.y=max(.15,hips.y-min(0,height)-pose*max(0,height));
}

// Portrait rest coordinates in metres. Use the same continuous field on
// both sides of each seam, including the garment's corresponding pattern.
const bell=t=>Math.exp(-t*t);
export function contourPelvis(p){
  const {x,y,z}=p;
  if(y<=.62||y>=1)return p;
  const fade=smooth(.62,.69,y)*(1-smooth(.94,1,y));
  if(z<0){
    // Preserve the authored width, height and curved cross sections. Ease
    // the transition between the two leg loops and the single torso loop
    // over a broad span. The correction fades at the sides and is <=16 mm.
    const span=smooth(.655,.766,y)*(1-smooth(.766,.902,y));
    const depth=.006+.010*smooth(0,.067,Math.abs(x));
    p.z-=span*depth*smooth(0,.084,-z);
  }else{
    const join=bell((y-.778)/.013)*smooth(.02,.077,Math.abs(x));
    p.z+=smooth(0,.041,z)*.0028*join*fade;
    // Lower abdomen, sloping hip folds and the two upper thigh planes.
    const abdomen=.006*bell((y-.877)/.071)*bell(x/.094);
    const fold=.0048*bell((y-.722-.69*Math.hypot(x,.014))/.026)*smooth(.003,.042,Math.abs(x));
    const thigh=.008*bell((y-.703)/.06)*(bell((x-.07)/.053)+bell((x+.07)/.053));
    // The central panel bridges the two thigh loops. Soften the cusp
    // where their cylindrical cross sections merge into the torso.
    const plane=.084+.17*(y-.78)-2.9*x*x-10*max(0,.774-y)**2;
    const bridge=smooth(.713,.741,y)*smooth(.035,.062,z)*(1-smooth(.781,.815,y))*bell(x/.056);
    p.z+=fade*(smooth(0,.067,z)*(abdomen-fold+thigh)+.98*bridge*(plane-z));
  }
  return p;
}

function fitPelvis(list,fabric){
  const base=list.find(it=>it.k==='Foundation');
  if(base?.labels?.[1]?.[0]!=='Pelvic foundation.L'||base.o.geometry.attributes.position.count!==10009)return;
  // Some Portrait packs offset the first foundation row from the matching
  // thigh ring by a fraction of a millimetre. Give the paired skin weights
  // one rest position before contouring, so both sides flex together.
  for(const [side,key] of ['CoveredL','CoveredR'].entries()){
    const leg=list.find(it=>it.k===key);
    if(leg?.source?.length!==1600*3)continue;
    base.source.set(leg.source.subarray(1520*3),(5525+side*2242)*3);
  }
  const p=V(),fitted=['Shorts','Lime','Sport','Base','Swim'];
  // Long trousers construct their own pattern from the live body collider.
  const surfaces=['Foundation','CoveredL','CoveredR','Surface','Band',...fitted];
  for(const {k,o,source,labels} of list){
    if(k==='Surface'&&labels?.[0]?.[0]!=='Midriff')continue;
    if(!source||!surfaces.includes(k))continue;
    const g=o.geometry,{position}=g.attributes;
    for(let i=0;i<position.count;i++){
      contourPelvis(p.fromArray(source,3*i)).toArray(source,3*i);
    }
    position.copyArray(source);
    position.needsUpdate=true;
    g.computeVertexNormals();
    g.computeBoundingSphere();
    if(g.boundingBox)g.computeBoundingBox();
  }
  // The packed contact normals predate the small change in depth. Keep the
  // fitted layers close and allow the folded shorts a little more room.
  // Negative gaps mark unbound cloth. Keep the shared pack data untouched.
  for(const sheet of fabric?.sheets??[]){
    const casing=sheet.label==='Band';
    if(!casing&&!fitted.includes(sheet.label))continue;
    // Lengthen the swimsuit's lower panels and their leg bindings together.
    // The third entry of each spring is its relaxed length.
    if(sheet.label==='Swim'&&sheet.part.startsWith('Pants.')){
      sheet.edges=sheet.edges.slice();
      for(let i=2;i<sheet.edges.length;i+=3)sheet.edges[i]*=1.05;
    }
    const ease=casing||sheet.label==='Shorts' ? 1 : .6; // 2.4 mm per contact unit
    sheet.gap=sheet.gap.slice();
    for(const {it,begin,count,i} of sheet.blocks){
      for(let j=0;j<count;j++){
        if(sheet.gap[i+j]<0)continue;
        const {y,z}=p.fromArray(it.source,3*(begin+j));
        // The elastic wraps the shorts. It needs the same rear clearance
        // as the panels plus room for the fabric gathered underneath.
        const rear=ease*smooth(.01,.06,-z);
        sheet.gap[i+j]+=casing ? 2+rear : rear*smooth(.65,.72,y)*(1-smooth(.845,.93,y));
      }
    }
  }
}

export function environmentWind(state){
  const wind=state.environmentAirflow?.wind;
  return Number.isFinite(wind)?wind:0;
}
async function bindPortrait(gltf,physics,kit,nativeContact){
  const {scene:model,animations}=gltf;
  const {parts,wardrobe,whole,segments,Mechanics,JointPose,Editor}=kit;
  expandWardrobe(wardrobe);
  const list=parts(model),systems=new Set(list.map(item=>item.k));
  for(const key of [...whole,'HairLoose','HairBraid',...Object.values(wardrobe).flat()]){
    if(!systems.has(key))throw Error('Missing Portrait mesh '+key);
  }
  const skin=bindSkin(model,{},true);
  prepareBodySurface(list);
  const sim=new Mechanics(model,list,physics),editor=new Editor(sim,new JointPose(sim));
  if(nativeContact)sim.nativeContactSolver=nativeContact;
  // Only separately enrolled packs that explicitly carry the hand fit
  // revision opt in. Existing selectable model bundles remain unchanged.
  const handProfile=kit.roomHandFitProfile;
  if(handProfile?.schema===1){
    const fittedHands=direct.fitResidentHands(sim,handProfile.scale);
    skin.metrics.handScale=fittedHands[0]?.factor??1;
  }
  // Bind authored tissue anchors first. Mechanics restores each surface
  // from its source every frame, then samples it for clothing collisions.
  fitPelvis(list,sim.fabric);
  const joints=sim.joints,face=sim.lip;
  if(!face?.morphTargetInfluences)throw Error('Missing Portrait expression mesh');
  const dance=performances(animations[0],joints,face);
  const rest=Object.values(joints).map(b=>[b,b.position.clone(),b.quaternion.clone()]);
  for(const {o,k} of list){
    o.visible=false;
    if(k!=='Foundation')o.material.roughness=k.startsWith('Hair') ? .71 : /^(Skin|Covered|Surface|Arms)/.test(k) ? .69 : .81;
  }
  if(face.material.map)face.material.map.anisotropy=4;
  const facial=await kit.createRoomFace?.({model,sim,list});
  let refinedDermis=null;
  model.traverse(o=>{if(o.isMesh&&o.material?.name==='Silk face.png')refinedDermis=o;});
  const dermis=ownerDermisGrip(sim,refinedDermis),inspectDermis=dermisInspection(model,list);
  const groomPoint=createGroomPoint(sim);
  const settleHair=bindLocks(sim,groomPoint);
  const refreshHair=preparePortraitHair(kit,model,list,facial);
  await prepareHairPigment(model,list,kit.roomHairPaletteProfile);
  const fabric=garmentControls(kit,sim);
  const finishClothes=wardrobeFinish(model,list,joints,sim);

  let physicalEpoch,currentHair,previousTime,currentLayers,previousChange,previousProgress,articulationReading=null;
  // Keep the physical-space transform and the existing finally block
  // across GPU readback, native IPC and cooperative garment sweeps.
  function apply(...args){
    const pose=solvePose(...args),step=pose.next();
    if(!step.done)return step.value.then(()=>pose.next(),error=>pose.throw(error));
  }
  function* solvePose(body,makeup,phone,hold,tap,state,time,eyes,outfit,compute){
    ensureWardrobeCombination(wardrobe,outfit);
    ensureWardrobeCombination(wardrobe,state.outfit);
    if(state.action==='change')ensureWardrobeCombination(wardrobe,state.target);
    if(!Object.hasOwn(wardrobe,outfit))outfit='Pink';
    // Ambient indoor airflow is zero. The native simulation remains
    // available when a future physical fan/outdoor environment supplies
    // an explicit wind value; never manufacture idle breeze.
    if(sim.fabric)sim.fabric.wind=environmentWind(state);
    const hairState=state.hairMotion?{...state,action:'groom',...state.hairMotion}:state;
    const style=state.action==='hair'&&state.progress>=.55?state.target:state.hair;
    const hair=style==='HairLoose'?'HairLoose':'HairBraid';
    const pieces=fabric?.layers(state,outfit)??wardrobe[outfit];
    const mixed=!state.motor?.layer&&state.action==='change'&&state.progress>=.55&&state.progress<.72&&wardrobe[state.outfit]?.length>1&&wardrobe[state.target]?.length>1;
    const lowerKey=mixed?state.outfit:outfit;
    const slotSignature=pieces.some(k=>k==='Sport'||k==='Base')?'|'+outfitSlots(outfit).top+'|'+outfitSlots(lowerKey).bottom:'';
    const layers=pieces.join('|')+slotSignature+(state.motor?.layer==='lower'&&!state.motor.shared?'|lower':'');
    const change=layers!==currentLayers||hair!==currentHair;
    // The garment solvers initialize each newly visible pattern. A global
    // reset here would also discard the other layer's drape and velocity.
    const sequence=fabric&&state.action==='change'?
      JSON.stringify([state.actionId,state.outfit,state.target]):null;
    const continuing=sequence!==null&&sequence===previousChange&&hair===currentHair&&
      state.progress>=previousProgress;
    previousChange=sequence;
    previousProgress=state.progress;
    if(change){
      const visible=new Set([...whole,hair,...pieces]);
      for(const it of list)it.o.visible=visible.has(it.k)&&wardrobeItemVisible(wardrobe,it,outfit,lowerKey)&&
        !(state.motor?.layer==='lower'&&!state.motor.shared&&it.cloth&&fabric.upperPanel(it));
      facial?.show();
      currentHair=hair;currentLayers=layers;
    }

    // Reconstruct the room IK before applying offsets. No unmentioned digit,
    // spine, cloth driver or expression carries over from a previous action.
    kit.restoreReach?.(sim);
    for(const [b,p,q] of rest)setPose(b,p,q);
    face.morphTargetInfluences.fill(0);
    skin.apply(body,makeup,phone,hold,tap);
    const {action,target}=state, t=clamp(state.progress||0);
    const policy=state.motor?.pose;
    const nativeBody=Array.isArray(state.nativeBodyPose)&&state.nativeBodyPosture===state.posture;
    const directActive=!!state.directArticulation||nativeBody||Object.keys(state.jointOffsets||{}).length>0;
    const pose=!state.directArticulation&&!policy&&action==='pose'?smooth(.04,.28,t)*(1-smooth(.72,.96,t)):0;
    const motion=!policy&&action==='dance'?smooth(0,.06,t)*(1-smooth(.94,1,t)):0;
    const frame=target==='Steps'?300+239*t:299*t;
    if(motion)dance(frame,motion);
    const edits=editor.values;
    for(const {key,axes} of segments){
      const angles=pose&&state.joints?.[key];
      for(let i=0;i<axes.length;i++){
        const [,hi,lo]=axes[i];
        const value=Number.isFinite(angles?.[i])?angles[i]:0;
        edits[key][i]=pose*T.MathUtils.clamp(value,lo,hi);
      }
    }
    if(pose&&target==='wave')edits.HandR[0]=T.MathUtils.clamp(edits.HandR[0]+13*pose*sin(8*PI*t),-74,74);

    // Finger edits are offsets from the native solver's relaxed hand.
    const setDigit=(key,w,...angles)=>angles.forEach((angle,i)=>{edits[key][i]=w*angle});
    const fingers=['Index','Middle','Ring','Little'];
    const grasp=(side,w)=>{
      setDigit('Thumb'+side,w,27,23);
      for(const name of fingers)setDigit(name+side,w,18,54,26,0);
    };
    if(action==='open_closet'||action==='close_closet')grasp('R',smooth(.15,.22,t)*(1-smooth(.76,.83,t)));
    if(action==='change'&&!state.motor)grasp('L',smooth(.25,.32,t)*(1-smooth(.53,.62,t)));
    if(action==='apply'||action==='remove')grasp('R',smooth(.2,.28,t)*(1-smooth(.75,.83,t)));
    if(action==='hair'){
      const comb=smooth(.13,.32,t)*(1-smooth(.7,.9,t)),gather=sin(PI*smooth(.3,.68,t));
      for(const side of ['L','R']){
        setDigit('Thumb'+side,comb,16*gather,10);
        for(const name of fingers){
          setDigit(name+side,comb,10*gather,14*gather,7*gather,name==='Index'?4:name==='Little'?-4:0);
        }
      }
    }
    if(hold){
      // Thumb over the bezel, four pads laid on the back. The small negative
      // deltas counter the solver's natural curl in its relaxed hand pose.
      setDigit('ThumbL',hold,18,12);
      setDigit('IndexL',hold,-6,-12,-9,-1.8);
      setDigit('MiddleL',hold,-7,-12,-9,-.7);
      setDigit('RingL',hold,-7.5,-12,-9,.7);
      setDigit('LittleL',hold,-8,-12,-9,1.8);
    }
    if(tap||action==='switch_lamp'){
      // Straighten the index and keep the other fingers clear of the glass.
      const side=tap||hold?'R':'L',weight=tap||smooth(.04,.28,t)*(1-smooth(.72,.96,t));
      setDigit('Index'+side,weight,-2.37,-4.69,-2.78,-3.13);
      for(const name of ['Middle','Ring','Little'])setDigit(name+side,weight,45,62,30,0);
    }
    const detail=state.motor?.controls;
    const readings={},channels={},headAngles={};
    if(detail){
      for(const [key,value] of Object.entries(detail)){
        const [name,axis]=key.split('.');
        if(name.startsWith('head_')){
          const n=T.MathUtils.clamp(value,-.65,.65);
          headAngles[name]=n;readings[name]=n;continue;
        }
        if(axis===undefined){channels[name]=value;continue}
        if(!edits[name]||axis>=edits[name].length)continue;
        const range=name.startsWith('Thumb')?[40,45]:[60,80,55,22];
        const [,hi,lo]=segments.find(s=>s.key===name).axes[axis];
        edits[name][axis]=T.MathUtils.clamp(value*range[axis],lo,hi);
        readings[key]=edits[name][axis]/range[axis];
      }
    }
    const coat=outfitSlots(outfit).top==='Blush',elapsed=time-previousTime;
    // A slow live renderer can take longer than a playback seek threshold.
    // Bound its integration step below, preserving the current drape even
    // if every frame takes longer than 1.5 seconds.
    const relocated=physicalEpoch!==undefined&&physicalEpoch!==state.physicalEpoch;
    physicalEpoch=state.physicalEpoch;
    if(relocated)sim.contact15?.drop?.();
    const reset=relocated||(change&&!continuing)||elapsed<0||
      (!(fabric&&state.silk)&&elapsed>(fabric?1.5:.3));
    const dt=dermis.frameTime(fabric?.firstInterval??elapsed,fabric?.stepTime(elapsed,reset)??(reset?1/30:T.MathUtils.clamp(elapsed,1/240,1/15)),reset);
    previousTime=time;
    // Silk writes free vertices directly in the same frame as its joint
    // matrices. Apply the room transform just once, after all contacts,
    // including the face, hair, hand probes and clothing have been solved.
    // Preserve the actual actor transform before the private rig enters
    // its local physics frame. Tool geometry belongs to the room frame.
    let physicalModelMatrix;
    if(directActive||state.toolContact){model.updateWorldMatrix(true,false);physicalModelMatrix=model.matrixWorld.clone();}
    const auto=model.matrixWorldAutoUpdate;
    if(fabric){
      model.matrixWorldAutoUpdate=false;
      model.matrixWorld.identity();
      model.updateMatrixWorld(true);
    }
    try{
      if(!state.fitMotion)fabric?.prepare(state,outfit,t);
      const training=!policy&&state.motionTrack&&performTrack(state.motionTrack,t,rest,editor.values);
      // Ballistic height is measured in the room, independent of body size.
      if(training?.flight)training.flight/=portraitScale;
      articulate(body.limbs.map(l=>l.contact).filter(Boolean),edits);
      // Preserve planted/gripping hands through the native shoulder solver.
      sim.contact=!(training||state.grip||hold||tap||hairState.action==='groom'||['pick_up','put_down','switch_lamp','adjust','change','apply','remove','open_closet','close_closet'].includes(action));
      let controlPlan,measuredSupport,basePhoneHand,bodyTarget,bodyPoseConstraints={};
      if(directActive){
        const native=direct.copyControls(edits);
        const initial=Object.values(joints).filter(b=>b?.isObject3D).map(b=>[b,b.position.clone(),b.quaternion.clone()]);
        const rotations=Object.fromEntries(Object.entries(joints).filter(([,b])=>b?.isObject3D).map(([k,b])=>[k,b.quaternion.clone()]));
        controlPlan=direct.controls(state,segments,body,hold,tap,policy,training,nativeBody?motorBones:[]);
        bodyTarget=direct.bodyTarget(state,motorBones,joints,controlPlan,initial);
        if(bodyTarget)for(const [k,v] of Object.entries(bodyTarget.targets))rotations[k]=v;
        direct.jointLimits(controlPlan,rotations,segments);
        const grounding=state.posture==='standing'&&!state.moving&&!['sit','lie','stand'].includes(action)&&!training&&!policy;
        // Solve the actual native rig at the physically supported baseline
        // and candidate. No trial ever advances the tissue/cloth integrator.
        const matrix=fabric?physicalModelMatrix:new T.Matrix4();
        const solve=fraction=>{
          for(const [b,p,q] of initial)setPose(b,p,q);
          direct.applyBodyTarget(joints,bodyTarget,controlPlan,fraction);
          direct.applyControls(editor,native,controlPlan,segments,fraction);
          editor.apply();
          if(motion||pose||grounding)ground(joints,grounding&&!bodyTarget?1:pose);
          sim.pose(dt,reset,coat);
          return direct.supportGeometry(joints,matrix,state);
        };
        const baseline=solve(0);
        if(controlPlan.mobilePhone)basePhoneHand=matrix.clone().multiply(joints.HandL.matrixWorld);
        const fit=direct.fitSupport(solve,baseline,solve(1),controlPlan,joints);
        measuredSupport=fit.geometry;
        direct.limited(controlPlan,native,editor,fit.fraction);
        bodyPoseConstraints=direct.noteBodyConstraints(controlPlan,bodyTarget,fit.fraction);
        if(basePhoneHand){
          // A held handset follows the actual solved hand as a rigid body,
          // retaining its established grip frame, both lenses and display.
          phone.updateWorldMatrix(true,false);
          const worldHand=matrix.clone().multiply(joints.HandL.matrixWorld);
          const moved=worldHand.multiply(basePhoneHand.invert()).multiply(phone.matrixWorld);
          phone.parent.updateWorldMatrix(true,false);
          moved.premultiply(phone.parent.matrixWorld.clone().invert()).decompose(phone.position,phone.quaternion,phone.scale);
          phone.updateMatrixWorld(true);
        }
      }else{
        editor.apply();
        if(motion||pose)ground(joints,pose);
        sim.pose(dt,reset,coat);
      }

      if(training)plantTrack(training,sim);
      if(state.fitMotion&&fabric){
        // Apply a short reach to the solved pose. This leaves the gait,
        // planted feet and the other arm's own motion on their original clock.
        fabric.prepare(state,outfit,t);
        sim.root.updateMatrixWorld(true);
        sim.skel.update();
      }
      if(policy){
        // Network outputs local rotations and the pelvis translation. The
        // renderer only reconstructs the skeleton and resolves contact.
        motorBones.forEach((k,i)=>joints[k].quaternion.fromArray(policy,4*i).normalize());
        joints.Pelvis.position.fromArray(policy,4*motorBones.length);
        if(Object.keys(headAngles).length){
          const {head_pitch=0,head_yaw=0,head_roll=0}=headAngles;
          joints.Head.quaternion.multiply(Q().setFromEuler(new T.Euler(head_pitch,head_yaw,head_roll,'YXZ')));
        }
        sim.root.updateMatrixWorld(true);
        ground(joints,0);
        sim.root.updateMatrixWorld(true);
        sim.skel.update();
      }
      // Interrupted motion ends at the solved skeleton, including the
      // crouch. Start subsequent motion from it in local joint space,
      // before tissue, pad and garment integration.
      const stop=state.physicalStop;
      if(stop?.posture===state.posture&&stop?.pose?.length===4*motorBones.length+3){
        const elapsed=state.physicalElapsed??0;
        const u=1-smooth(0,Math.max(1e-6,state.motionDuration??1),elapsed);
        if(u>0){
          motorBones.forEach((k,i)=>joints[k].quaternion.slerp(Q().fromArray(stop.pose,4*i),u));
          joints.Pelvis.position.lerp(V().fromArray(stop.pose,4*motorBones.length),u);
          sim.root.updateMatrixWorld(true);
          sim.skel.update();
          measuredSupport=null;
        }
      }
      const recoveryPose=state.physicalRecoveryReconstructed&&state.physicalRecoveryPose;
      if(recoveryPose?.length===4*motorBones.length+3&&recoveryPose.every(Number.isFinite)){
        // Reconstruct at the durable solved body, not the current wall-time
        // target. Tissue, actual posed-skin and fabric still solve normally.
        motorBones.forEach((k,i)=>joints[k].quaternion.fromArray(recoveryPose,4*i).normalize());
        joints.Pelvis.position.fromArray(recoveryPose,4*motorBones.length);
        sim.root.updateMatrixWorld(true);sim.skel.update();measuredSupport=null;
      }
      sim.contact=true;
      sim.integrate(dt,reset);
      sim.handFrame=motion?frame:540;
      sim.deform(true,coat);
      settleHair?.(hairState,dt,reset,physicalModelMatrix);
      const look=detail?{...state,expression:'Rest',expressionStrength:1,faceChannels:channels}:state;
      dermis.beforeFace();
      facial?.apply(look,time);
      dermis.afterFace();
      if(detail&&kit.sampleRoomFace){
        const sampled=kit.sampleRoomFace(look).values;
        for(const key of Object.keys(channels))if(Number.isFinite(sampled[key]))readings[key]=sampled[key];
      }
      const pending=fabric?.finish(state,t,dt,readings,outfit,lowerKey,compute);
      if(pending)yield pending;
      // During a staged swap the incoming top precedes the new lower panel.
      finishClothes(outfit,lowerKey,layers,state.motor?.layer==='upper',state,dt,fabric?.openPanelContact);
      if(state.wardrobeCheckpoint?.native){
        const saved=state.wardrobeCheckpoint.native,undo=[];
        installCheckpointNative(sim,saved,undo);
        if(!equalPhysicalValue(encodePhysicalValue(checkpointNative(sim)),encodePhysicalValue(saved)))
          throw RangeError('Durable native wardrobe contact readback differs');
        const controller=state.wardrobeCheckpoint.controller;
        if(!controller)throw RangeError('Durable garment-controller history unavailable');
        if(currentLayers!==controller.currentLayers||currentHair!==controller.currentHair)throw RangeError('Durable enrolled wardrobe layers changed');
        ({previousTime,previousChange,previousProgress}=controller);
        const shift=performance.now()/1000-controller.wall;
        fabric?.restoreController(controller.garment,shift);
        dermis.restoreCheckpoint(controller.tissue,shift);settleHair?.restoreCheckpoint(controller.locks);
        // Rebind fresh process authority only; physical histories are exact.
        physicalEpoch=state.physicalEpoch;
      }
      // After native integration, measure true rig geometry; do not report
      // the numerical command as if it were the resulting physical pose.
      articulationReading={progress:state.actionId?t:1,policyGeneration:state.policyGeneration,policyFaceRequest:state.policyFaceRequest,bodyPoseRequest:bodyTarget?.raw??null,bodyPoseConstraints,
        requested:controlPlan?.requested||{},applied:controlPlan?.applied||{},
        constraints:controlPlan?.constraints||{},measuredSupport,
        nativeControls:direct.copyControls(edits),look,
        nativeFlex:Object.fromEntries(['L','R'].flatMap((s,i)=>[['Forearm'+s,0,i,4,135],['Shin'+s,2,2+i,0,92]].map(([k,j,o,lo,hi])=>{
          const raw=editor.rig?.save?.[i*3+j]?.[1],offset=editor.rig?.offsets?.[o];
          if(!raw||!Number.isFinite(offset))return [k,null];
          const a=raw.angleTo(Q())*180/PI;return [k,offset?T.MathUtils.clamp(a+offset,lo,hi):a];
        })))};

    }finally{
      if(fabric){
        model.matrixWorldAutoUpdate=auto;
        model.updateMatrixWorld(true);
      }
    }

    refreshHair?.();
    // Use the final head transform, including torso, neck and gaze edits.
    const head=joints.Head,parent=model.parent;
    const q=parent.getWorldQuaternion(Q()).invert().multiply(head.getWorldQuaternion(Q()));
    const p=parent.worldToLocal(head.getWorldPosition(V()));
    setPose(eyes,offset(p,q,0,.057,.103),q.multiply(rot(0,PI)));
  }
  function quiltClothing(add){
    // These buffers are the posed, deformed particles, not the rest mesh or
    // the native IK target. The rig's solved local metres enter room space once.
    const point=V();model.parent.updateWorldMatrix(true,false);const m=model.parent.matrixWorld;
    for(const it of sim.list){
      const a=it.freeWorld;if(!it.cloth||!it.o.visible||!a)continue;
      const n=Math.floor(a.length/3),stride=Math.max(1,Math.floor(n/1400));
      for(let i=0;i<n;i+=stride){point.fromArray(a,i*3).multiplyScalar(.0024).applyMatrix4(m);add(point.x,point.y,point.z);}
    }
  }
  function quiltPads(side){
    const h=sim.contact15?.hands?.[side==='left'?'L':'R'];
    if(!h?.index||!h.thumb)return null;
    // contact15 records solved pads in the same pre-room metric frame as hair
    // and clothing. Apply the actor transform only after sim.deform completed.
    const tips=(h.probes??[]).filter(p=>p.tip&&p.p?.isVector3&&p.r>0);
    const radiusFor=point=>tips.reduce((a,p)=>!a||point.distanceToSquared(p.p)<point.distanceToSquared(a.p)?p:a,null)?.r;
    const scale=model.parent.getWorldScale(V());
    const unit=.0024*Math.min(scale.x,scale.y,scale.z);
    const indexRadiusM=radiusFor(h.index)*unit,thumbRadiusM=radiusFor(h.thumb)*unit;
    const radiusM=Math.min(indexRadiusM,thumbRadiusM);
    return {...(radiusM>0?{radiusM,indexRadiusM,thumbRadiusM}:{}),index:model.parent.localToWorld(h.index.clone().multiplyScalar(.0024)).toArray(),
      thumb:model.parent.localToWorld(h.thumb.clone().multiplyScalar(.0024)).toArray()};
  }
  function physicalFrame(state,allowIdle=false){
    if(!allowIdle&&(!state.actionId||!Number.isFinite(state.physicalElapsed)))return;
    return {id:state.actionId||'',epoch:state.physicalEpoch,clock:state.clock,elapsed:state.actionId&&Number.isFinite(state.physicalElapsed)?state.physicalElapsed:null,
      pose:[...motorBones.flatMap(k=>joints[k].quaternion.clone().normalize().toArray()),...joints.Pelvis.position.toArray()]};
  }
  return {...skin,wardrobe,apply,fabric,dermis,inspectDermis,quiltClothing,quiltPads,refreshHair,physicalFrame,
    wardrobeCheckpointRevision(){return sim.wardrobeTextiles?.pattern?.checkpointRevision;},
    wardrobeCheckpoint(){
      const pattern=sim.wardrobeTextiles?.pattern?.captureDurable();
      return pattern?{format:'wardrobe-native/1',pattern,native:checkpointNative(sim),
        controller:{wall:performance.now()/1000,currentLayers,currentHair,previousTime,previousChange,previousProgress,
          garment:fabric?.checkpointController(),tissue:dermis.checkpoint(),locks:settleHair?.checkpoint()}}:null;
    },
    physiologyClock(){return previousTime;},
    acceptedArticulationReading(){
      if(!articulationReading)return articulationReading;
      const {look,...reading}=articulationReading;
      return {...reading,look:look&&{expression:look.expression,expressionStrength:look.expressionStrength,faceChannels:look.faceChannels}};
    },
    restoreAcceptedArticulationReading(value,state){articulationReading=value&&{...value,look:{...state,...value.look}};},
    restoreAcceptedPattern(row){
      const controller=row?.controller;
      if(!controller||controller.currentLayers!==currentLayers||controller.currentHair!==currentHair||!sim.wardrobeTextiles?.pattern?.restoreAccepted)throw RangeError('Accepted wardrobe rebind required');
      sim.wardrobeTextiles.pattern.restoreAccepted(row.pattern);
      sim.wardrobeTextiles.report=sim.wardrobeTextiles.pattern.report;
    },
    restoreAcceptedNative(row,state){
      const controller=row.controller,undo=[];
      installCheckpointNative(sim,row.native,undo);
      ({previousTime,previousChange,previousProgress}=controller);
      const shift=performance.now()/1000-controller.wall;
      fabric?.restoreController(controller.garment,shift);
      dermis.restoreCheckpoint(controller.tissue,shift);
      settleHair?.restoreCheckpoint(controller.locks);
      physicalEpoch=state.physicalEpoch;
    },
    verifyAcceptedWardrobe(encoded){
      if(!equalPhysicalValue(encodePhysicalValue(checkpointNative(sim)),encoded.native)||
        !equalPhysicalValue(encodePhysicalValue(sim.wardrobeTextiles.pattern.captureDurable()),encoded.pattern))
        throw RangeError('Accepted body/material readback differs after controller restore');
      const tissue=encodePhysicalValue(dermis.checkpoint());
      tissue.lastTime=encoded.controller.tissue.lastTime; // only wall-time anchor may be rebased
      if(!equalPhysicalValue(tissue,encoded.controller.tissue)||
        !equalPhysicalValue(encodePhysicalValue(settleHair?.checkpoint()),encoded.controller.locks)||
        !equalPhysicalValue(encodePhysicalValue(previousTime),encoded.controller.previousTime))
        throw RangeError('Accepted tissue/hair/clock readback differs');
    },
    restoreWardrobeSkeleton(){sim.skel.update();},
    // Called only by the isolated capture stage after restoring the accepted pose.
    captureSimulation(){return {sim,matrix:model.parent.matrixWorld.clone(),locks:settleHair?.checkpoint()}},
    wardrobeRecovery(state){
      const report=sim.wardrobeTextiles?.pattern?.report,frame=physicalFrame(state,true);
      if(!state.physicalRecoveryReconstructed||!frame||!report?.accepted||!report.result?.checked||report.result.unresolvedJ!==0)return null;
      return {frameElapsed:frame.elapsed,frameClock:frame.clock,pose:frame.pose,patternVersion:state.outfitPatternVersion,
        material:{checked:true,unresolvedJ:0,reconstructionIntervalS:state.physicalRecoveryRestored?0:report.dt},
        ...(state.physicalRecoveryRestored?{checkpointDigest:state.wardrobeCheckpointDigest}:{})};
    },
    setLocalPhysicalCandidate(fn){if(sim.wardrobeTextiles)sim.wardrobeTextiles.localPhysicalCandidate=fn;},
    checkpoint({mesh,native}){
      const {look,...reading}=articulationReading??{};
      // Keep the raw private kit and its render resources on the enrolled host.
      // Dynamic buffers, contact histories and solved geometry transfer by value.
      return {physicalEpoch,currentHair,previousTime,currentLayers,previousChange,previousProgress,
        reading:articulationReading&&reading,look:look&&{expression:look.expression,
          expressionStrength:look.expressionStrength,faceChannels:look.faceChannels},
        native:native(sim),garments:fabric?.checkpoint(mesh),tissue:dermis.checkpoint(),
        locks:settleHair?.checkpoint()};
    },
    restoreCheckpoint(row,state,{installMesh,installNative},shift){
      if(currentLayers!==row.currentLayers||currentHair!==row.currentHair)
        throw RangeError('Enrolled layers differ from checkpoint');
      ({physicalEpoch,previousTime,previousChange,previousProgress}=row);
      articulationReading=row.reading&&{...row.reading,look:{...state,...row.look}};
      sim.skel.update();
      fabric?.restoreCheckpoint(row.garments,installMesh,shift);
      installNative(sim,row.native);
      dermis.restoreCheckpoint(row.tissue,shift);
      settleHair?.restoreCheckpoint(row.locks);
    },
    get physicalPattern(){return sim.wardrobeTextiles?.pattern;},
    get textileSurfaces(){return fabric?.textileSurfaces&&(()=>{
      model.parent.updateWorldMatrix(true,false);
      return fabric.textileSurfaces(model.parent.matrixWorld);
    })},poseJoints:{...skin.poseJoints,...joints},groomReach:bindGroomReach(sim),hairFit:()=>measureHair(list,joints,currentHair),
    toolSense:state=>({sites:hairContactSites(sim,state),contact:settleHair?.evidence?.()??null}),
     articulationSense:(state,shapes,external,profile)=>{
       if(!articulationReading)return null;
       const {measuredSupport,look,...reading}=articulationReading,geometry=direct.geometry(joints,skin.poseJoints);
       const support=measuredSupport||direct.supportGeometry(joints,new T.Matrix4(),state);
       const landmarks={};let surface=null;
       model.traverseVisible(o=>{if(o.isMesh&&o.material?.name==='Silk face.png'&&o.geometry?.attributes.position?.count>=468)surface=o;});
       // Browser's enrolled refined facial mesh replaces the original
       // expression surface. Never measure an invisible ghost receiver.
       if(!surface&&face.visible&&face.geometry.attributes.position.count>=468)surface=face;
       if(surface){
         surface.updateWorldMatrix(true,false);
         const toHead=joints.Head.matrixWorld.clone().invert();
         for(let i=0;i<468;i++)landmarks[i]=surface.getVertexPosition(i,V()).applyMatrix4(surface.matrixWorld).applyMatrix4(toHead).toArray();
       }
       // Keep profiling local to the caller, outside sensory evidence.
       const readingWithGeometry={...reading,...geometry,...direct.mechanicsReading(sim),face:kit.sampleRoomFace?.(look)?.values||{},localPelvis:joints.Pelvis.position.toArray(),
         physicalFrame:physicalFrame(state),physicalEpoch:state.physicalEpoch,
         rigidPads:{left:quiltPads('left'),right:quiltPads('right')},gripPhaseId:state.gripPhaseId,
         faceLandmarks:landmarks,objectPoses:state.objects||{},support:direct.supportReceipt(support),
         environment:shapes?direct.environmentReading(geometry.positions,shapes):null};
       const start=profile&&performance.now();
       readingWithGeometry.tactile=measureTactile(sim,joints,model.parent,external);
       if(profile)profile.tactileMs=performance.now()-start;
       model.parent.updateWorldMatrix(true,false);
       const worn=fabric?.textileSurfaces?.(model.parent.matrixWorld)?.meshes??[];
       readingWithGeometry.textileSurfaces=[...worn.map(m=>textileReading(m)).filter(Boolean),...(external?.readings?.()??[])];
       if(external?.padFeedback)readingWithGeometry.padFeedback=external.padFeedback(state)??null;
       return readingWithGeometry;
     }};


}
