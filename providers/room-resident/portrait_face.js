// Included in the private kit by prepare_portrait.py. Paths here resolve
// inside the supplied model directory. No geometry or pigments live in git.
import {createFace, channels, colors, presets} from './expression16.js';
import {hairLight} from './shine18.js';
import faceBytes from './face16.gz';
import skinBytes from './tex16/skin.png';
import maskA from './tex16/mask1.png';
import maskB from './tex16/mask2.png';

export const roomOralContact=roomRigidJaw;
export const roomPortrait28=roomRigidJaw && !!noseProfile?.length;
export const roomPortrait29=roomPortrait28 && !!chinProfile;
export const roomPortrait30=roomPortrait29 && chinProfile.version===2;
export const roomPortrait31=roomPortrait30 && typeof bindDermis==='function';
const controls=roomArc24?[...channels,...lipFields.map(k=>[k,k])]:channels;
export const roomLipControls=roomArc24?lipFields:[];
// Secondary contractions accompany the standard actions unless a user
// specifies an absolute channel. Rest remains exactly neutral.
const recruitment={
  Joy:{stretchL:.32,stretchR:.30,upperLiftL:.24,upperLiftR:.18,dimpleL:.16,dimpleR:.14},
  Laugh:{stretchL:.48,stretchR:.42,upperLiftR:.42,upperLiftL:.35,lowerDropL:.23,lowerDropR:.21},
  Concern:{lipSeal:.81,rollLower:.23,rollUpper:.26},
  Determined:{lipSeal:1,rollLower:.57,rollUpper:.65,dimpleR:.15,dimpleL:.18},
  Wink:{dimpleR:.28,stretchR:.16,lipSeal:.91},
  Skeptical:{lipSeal:.87,dimpleL:.38,upperLiftL:.09,rollLower:.12},
  Wonder:{lipPart:.50,lowerDropL:.18,lowerDropR:.19},
  Sadness:{lowerDropR:.11,lowerDropL:.16,rollUpper:.10},
  Purse:{lipSeal:.96},Puff:{lipSeal:1}
};
const slots = ['lips','blush','shadow','liner','brows','highlight'];
const unit = (x, fallback=0, low=0) => Number.isFinite(x) ? Math.max(low, Math.min(1,x)) : fallback;
function ease(x){
  const t=unit(x);
  return t*t*(3-2*t);
}

function values(name,strength,overrides){
  const mood=Object.hasOwn(presets,name)?presets[name]:presets.Rest;
  const amount=unit(strength,1),result={};
  for(const [key,,low=0] of controls){
    result[key]=unit(overrides?.[key],(mood[key]??(roomArc24?recruitment[name]?.[key]:0)??0)*amount,low);
  }
  return result;
}

// The same clock and normalized action progress drive the owner view,
// her mirrors, the live phone and the standalone camera renderer.
function expressionAt(s,t){
  const before=values(s.expression,s.expressionStrength,s.faceChannels);
  if(s.action!=='express')return before;
  const name=s.expressionTarget??s.target;
  const after=values(name,s.expressionStrengthTarget,s.faceChannelsTarget);
  const w=ease(t);
  if(name==='Eye roll' && !Number.isFinite(s.faceChannelsTarget?.gazeX)){
    after.gazeX+=.74*unit(s.expressionStrengthTarget,1)*Math.sin(2*Math.PI*t);
  }
  for(const [key] of controls){
    const phase=roomArc24?oralProgress(key,before[key],after[key],t):w;
    before[key]+=(after[key]-before[key])*phase;
  }
  if(t>=1)return after;
  return before;
}

const pigments = /^#[\da-f]{6}$/i;
function colorMix(a,b,t){
  if(t===0||a===b)return a;
  if(t===1)return b;
  let color='#';
  for(let i=1;i<=5;i+=2){
    const v=parseInt(a.slice(i,i+2),16),w=parseInt(b.slice(i,i+2),16);
    color+=Math.round(v+(w-v)*t).toString(16).padStart(2,'0');
  }
  return color;
}
function pigment(layers,look,i){
  const layer=layers?.[slots[i]];
  // Old saves and captures only had a lipstick name.
  if(!layer && i===0 && (look==='coral'||look==='berry')){
    return {color:look==='coral'?'#d94439':'#9c1945',amount:.84};
  }
  return {color:pigments.test(layer?.color)?layer.color:colors[i][1],amount:unit(layer?.amount)};
}

export function sampleRoomFace(state){
  const t=unit(state.progress);
  const change=state.action==='apply'||state.action==='remove';
  // Only recomposite the megapixel paint canvas while the applicator
  // actually touches the face. Keep full precision at either endpoint.
  const w=change ? Math.round(16*ease((t-.38)/.3))/16 : 0;
  const layers=slots.map((_,i)=>{
    const a=pigment(state.makeupLayers,state.makeup,i);
    if(!w)return a;
    const b=pigment(state.makeupLayersTarget,state.action==='remove'?'none':state.target,i);
    if(w===1)return b;
    const amount=a.amount*(1-w)+b.amount*w;
    return {amount,color:colorMix(a.color,b.color,amount ? b.amount*w/amount : 0)};
  });
  return {values:expressionAt(state,t),layers};
}

async function loadFace(scene,solver,list){
  // The standalone rig consumes one data node and three ordered images
  // synchronously, then awaits decoding. Withdraw the selectors immediately
  // so a concurrent cast cannot pick up another actor's resources.
  const container=document.createElement('div');
  container.hidden=true;
  const payload=document.createElement('span');
  payload.id='faceData';
  payload.textContent=faceBytes;
  container.append(payload);
  for(const png of [skinBytes,maskA,maskB]){
    const image=document.createElement('img');
    image.dataset.faceTexture='';
    image.src='data:image/png;base64,'+png;
    container.append(image);
  }
  document.body.append(container);
  try{
    const pending=createFace({scene,solver,list});
    for(const image of container.children)image.removeAttribute('data-face-texture');
    return await pending;
  }finally{
    container.remove();
  }
}

export async function createRoomFace({model,sim,list}){
  if(!roomArc24)for(const item of list)if(item.k.startsWith('Hair')){
    item.col=item.o.material;
    hairLight(item);
  }
  // Headless geometry tests have no image decoder or 2D canvas.
  if(typeof document==='undefined')return;
  const face=await loadFace(model,sim,list);
  if(roomPortrait28)bindNose(face,noseProfile);
  const lips=roomArc24?bindLipRig(face,drive,displace):null;
  const mandible=roomRigidJaw?bindMandible(face,jawProfile,drive):null;
  const contact=roomOralContact?createOralContact(face,sim,list):null;
  const eyes=roomRigidJaw?bindEyes(face):null;
  if(roomPortrait28)softenNose(face.objects[0]);
  if(roomRigidJaw)bindSkin(face,sim,list,model);
  const skin=face.objects[0];
  const chin=roomPortrait29?bindChin(skin,chinProfile,face.objects.find(o=>o.m.name==='Mouth lining')):null;
  const dermis=roomPortrait31?bindDermis(skin,face.root):null;
  skin.o.userData.system='Surface';
  skin.mat.name='Silk face.png';
  for(const {o,mat} of face.objects)if(!mat.name)mat.name=o.name;
  function show(){
    // Keep the original two animation channels alive as inputs only.
    face.old.visible=false;
    face.show(true,false,true);
  }
  let previousInk="[]";
  function apply(state,pads){
    const {values,layers}=sampleRoomFace(state);
    const paint=face.paint;
    let dirty=false;
    for(const [i,next] of layers.entries()){
      const layer=paint.layers[i];
      if(layer.color===next.color&&layer.amount===next.amount)continue;
      Object.assign(layer,next);
      dirty=true;
    }
    const changing=state.progress>=.55&&(state.action==='remove'||state.action==='apply');
    const strokes=changing&&state.makeupStrokesTarget ? state.makeupStrokesTarget :
      changing&&state.action==='remove' ? [] : state.makeupStrokes||[];
    const ink=JSON.stringify(strokes);
    if(ink!==previousInk){
      drawStrokes(paint.brush,strokes);
      previousInk=ink;
      dirty=true;
    }
    if(dirty)paint.refresh();
    dermis?.restore();
    chin?.restore();
    contact?.restore();
    face.render(values,true);
    lips?.(values,true);
    mandible?.(values);
    contact?.apply(values,pads);
    chin?.apply(values);
    dermis?.apply(state);
    eyes?.(values);
  }
  show();
  return {show,apply,root:face.root};
}
