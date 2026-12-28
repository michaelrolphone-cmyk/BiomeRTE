// Hints for resolution selection only. A topic, a requested hand target or a
// line of sight is never a contact, a force, or evidence of accepted motion.
import {Matrix4,Quaternion,Vector3} from 'three';

const V=(...xyz)=>new Vector3(...xyz);
const unit=.0024; // native garment/pad coordinates to local metres
const xyz=p=>p?.isVector3?p.toArray():p;
const valid=p=>Array.isArray(p)&&p.length===3&&p.every(Number.isFinite);
const names=s=>typeof s==='string'?s.replace(/([a-z])([A-Z])/g,'$1 $2').toLowerCase().match(/[\p{L}\d]+/gu)??[]:[];

function cues(state){
  // spatialAttention is a region in memory, not XYZ. Resolve names against
  // this pose and the live inventory. Never reuse a remembered world point.
  const mind=state.residentMind??{},a=mind.spatialAttention??state.spatialAttention??{};
  const words=new Set([a.topic||a.eventTopic,...(Array.isArray(mind.activeAttentions)?mind.activeAttentions:[])].flatMap(names));
  const focus=new Set(),points=[];
  function match(id,label){
    if(!words.size)return false;
    const parts=names(label);
    if(!parts.length||!parts.every(k=>words.has(k)))return false;
    focus.add(id);return true;
  }
  function add(kind,p,scale=1){
    const pos=xyz(p);
    if(valid(pos))points.push({kind,p:pos.map(x=>x*scale)});
  }
  function body(joints,local){
    if(!words.size)return;
    for(const [id,node] of Object.entries(joints??{})){
      if(local&&!node?.matrixWorld)continue;
      const side=id.endsWith('L')?'left':id.endsWith('R')?'right':'';
      if(side&&words.has(side==='left'?'right':'left')&&!words.has(side))continue;
      const name=side?id.slice(0,-1):id;
      if(match(id,name)||match(id,name+'s'))add('focus',local?V().setFromMatrixPosition(node.matrixWorld):node);
    }
  }
  const result=gaze=>({points,gaze,focus:[...focus],policy:state.physicalLOD});
  return {match,add,body,result};
}

// The room's eye camera looks down its own -Z. Project signed eye channels
// onto its 79 degree square field as an attention estimate, never as a
// physical eye rotation or a change to either camera.
function gaze(origin,rotation,channels={}){
  const tangent=Math.tan(79*Math.PI/360);
  const value=k=>Number.isFinite(channels?.[k])?channels[k]:0;
  const axis=k=>tangent*Math.max(-1,Math.min(1,value('gaze'+k)+(value('offsetL'+k)+value('offsetR'+k))/2));
  const direction=V(axis('X'),axis('Y'),-1).applyQuaternion(rotation).normalize().toArray();
  return valid(origin)&&valid(direction)?{origin,direction}:null;
}

export function wardrobeAttention(state,sim,{plan,readings,seams,goals}={}){
  const {add,match,body,result}=cues(state),c=sim.contact15??{},joints=sim.joints??{};
  body(joints,true);
  // At this point the rig is in its local physical frame. The head already
  // includes direct joint edits. The room eye camera is posed later.
  const head=joints.Head?.matrixWorld;
  let ray=null;
  if(head){
    const q=new Quaternion().setFromRotationMatrix(new Matrix4().extractRotation(head));
    const p=V(0,.057,.103).applyQuaternion(q).add(V().setFromMatrixPosition(head));
    ray=gaze(p.toArray(),q.multiply(new Quaternion().setFromAxisAngle(V(0,1,0),Math.PI)),
      Number.isFinite(readings?.gazeX)||Number.isFinite(readings?.gazeY)?readings:state.faceChannels);
  }
  for(const side of ['L','R']){
    const h=c.hands?.[side];
    if(!h)continue;
    add('hand',h.index,unit);add('hand',h.thumb,unit);
    if(!h.index&&!h.thumb)add('hand',h.pinch,unit);
    if(c.intent?.[side]!=null)add('intent',h.pinch,unit);
    const hit=c.holds?.[side];
    if(hit)add('touch',h.probes?.[hit.probe]?.p??h.pinch,unit);
  }
  if(c.pointer?.hit){
    add('touch',c.pointer.prev,unit);add('intent',c.pointer.cursor,unit);
  }
  // Fit corrections retain joint-relative material targets during the reach.
  const seam=plan?.seam,frame=joints[seam?.joint]?.matrixWorld;
  if(frame&&!plan.cancelled){
    const rot=new Quaternion().setFromRotationMatrix(new Matrix4().extractRotation(frame));
    for(const target of [plan.L,plan.R])if(target?.isVector3)
      add('intent',target.clone().applyQuaternion(rot).add(V().setFromMatrixPosition(frame)));
  }
  if(state.motor?.layer)for(const goal of goals??[])add('intent',goal);
  // Reproject actual measured material samples, including named straps,
  // cuffs and hems, from their adjacent joint's frame. The mean of a closed
  // waistband is inside the resident and is not itself a surface point.
  for(const [id,region] of seams??[]){
    const m=joints[region.joint]?.matrixWorld;
    if(!m||!region.points?.length||!match(id,id))continue;
    let point=region.points[0];
    for(const q of region.points)if(q.distanceToSquared(region.mean)<point.distanceToSquared(region.mean))point=q;
    add('focus',point.clone().applyMatrix4(m));
  }
  // Ground an item name to its current body region. Keep this a local hint
  // even when the topic names the entire garment.
  const worn=state.wardrobeItems;
  for(const [slot,joint] of [['top','Chest'],['bottom','Pelvis']]){
    const id=worn?.[slot],label=worn?.[slot+'s']?.[id];
    if(!id||id==='none')continue;
    if(!joints[joint]?.matrixWorld||!(match(id,id)||match(id,slot)||match(id,label)))continue;
    const origin=V().setFromMatrixPosition(joints[joint].matrixWorld);
    const article=sim.wardrobeTextiles?.articles?.find(a=>a.slot===slot);
    let anchor=origin,nearest=Infinity;
    for(const p of article?.dense?.p??article?.m?.p??[]){
      const d=p.distanceToSquared(origin);
      if(d<nearest){anchor=p;nearest=d;}
    }
    add('focus',anchor);
  }
  return result(ray);
}

// Match Workshop.act's actual cutting stroke and piercing points. The
// pressing tool may have moved since the last saved state.
function toolPoints(t,add){
  if(!valid(t.p)||!Number.isFinite(t.yaw??0))return;
  const tip=(x,y=0)=>add('construction',V(x,y,0).applyAxisAngle(V(0,1,0),t.yaw??0).add(V(...t.p)));
  switch(t.kind){
    case 'scissors':for(const x of [.03,.057,.084,.111,.138])tip(x);break;
    case 'clip':case 'needle':tip(.032,-.008);break;
    case 'machine':tip(0,.009);break;
    case 'ripper':tip(.047);break;
  }
}

// All points below belong to the room in metres. Re-evaluate at the actual
// substep so moving hands and tool tips are not tied to the render cadence.
export function roomAttention(state,pose={},shop=state.textiles,eyes){
  const {add,match,body,result}=cues(state);
  body(pose.joints,false);
  for(const side of ['left','right']){
    const pads=pose.pads?.[side];
    add('hand',pads?.index);add('hand',pads?.thumb);
    const wrist=pose.joints?.[side==='left'?'HandL':'HandR'];
    if(!pads)add('hand',pose.hands?.[side]??wrist);
  }
  for(const cmd of [state.fabricOperation,state.textileOperation])if(cmd){
    add('intent',cmd.start);add('intent',cmd.goal);
  }
  for(const hand of state.grip?.hands??[])add('intent',hand.center);
  add('touch',state.fabricHold?.handPosition);
  if(match('quilt','quilt')){
    const quilt=state.quiltSurface?.positions;
    if(quilt?.length>=3){
      const i=3*Math.floor(quilt.length/6);
      add('focus',quilt.slice(i,i+3),.001);
    }
  }
  const held=new Set();
  for(const h of Object.values(shop?.holds??{})){
    if(!h)continue;
    held.add(h.id);add('touch',h.at);add('intent',h.intent);
  }
  for(const tool of shop?.tools??[]){
    const focused=match(tool.id,tool.id)||match(tool.id,tool.kind);
    if(focused)add('focus',tool.p);
    if(focused||tool.id===state.textileOperation?.id||held.has(tool.id)||tool.press>0)toolPoints(tool,add);
  }
  for(const m of shop?.meshes??shop?.pieces??[])if(match(m.id,m.id)){
    add('focus',m.p?.[Math.floor(m.p.length/2)]??m.center);
  }
  const ray=eyes?gaze(eyes.getWorldPosition(V()).toArray(),eyes.getWorldQuaternion(new Quaternion()),state.faceChannels):pose.physicalAttention?.gaze??null;
  return result(ray);
}
