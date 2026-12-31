// Use the production cross-window publisher and display player with a small
// asymmetric mesh. Only the solver stall and model are synthetic.
import * as T from 'three';
import {publisher,presentationChannel,posePlayer,retainedPresentationDemand,presentationSchedule} from '../web/observer_scene.js';
const hash=new URLSearchParams(location.hash.slice(1)), key=hash.get('render');
history.replaceState(null,'','/');
const event=name=>fetch('/measurement',{method:'POST',body:name});
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function api(path,method,body,headers={}){
  const response=await fetch(path,{method,body,headers:{Authorization:'Bearer '+key,...headers}});
  if(!response.ok)throw Error(path+' '+response.status);
  return response.json();
}
const root=new T.Group();
root.add(new T.Mesh(new T.BoxGeometry(1.8,1.3,.6),new T.MeshNormalMaterial()));
if(hash.has('presentation')){
  const session=hash.get('localPresentationSession');
  const renderer=new T.WebGLRenderer(),scene=new T.Scene(),camera=new T.PerspectiveCamera(43,16/9,.03,65);
  renderer.setSize(1280,720,false);
  scene.add(root);
  const player=posePlayer(root),plan=presentationSchedule();
  let pose;
  // Delay readiness as in the cold-start browser regression.
  await delay(300);
  await event('childReady');
  presentationChannel(hash.get('presentation'),packet=>{
    player.accept(packet,performance.now());
    player.present(performance.now());
    pose=packet;
    void event('delivered');
  },()=>{},true);
  while(true){
    await delay(33);
    if(!pose)continue;
    const current=await api('/api/presentation-demand','POST',JSON.stringify({session}));
    const d=retainedPresentationDemand(current,pose.state,null);
    if(!d)continue;
    const draw=plan(d,pose.state.observer,pose.acceptedPose,pose.publication,performance.now(),Date.now()/1000);
    if(!draw)continue;
    camera.position.setFromSphericalCoords(4/d.zoom,Math.PI/2-d.pitch,d.yaw);
    camera.lookAt(0,0,0);renderer.render(scene,camera);
    const frame=await new Promise(resolve=>renderer.domElement.toBlob(resolve,'image/jpeg',.90));
    await api('/api/observer','PUT',frame,{
      'X-Observer':d.id,'X-Observer-Outfit':current.outfit,'X-Room-Revision':current.revision,
      'X-Observer-Pose':JSON.stringify([d.yaw,d.pitch,d.zoom,d.aspect]),'X-Presentation-Session':session,
      'X-Accepted-Presentation':JSON.stringify({...draw.receipt,session})
    });
    draw.delivered();
  }
}else{
  sessionStorage.setItem('render',key);
  const session=hash.get('session'),send=publisher({resident:true,localSession:session});
  const current=await api('/api/presentation-demand','POST',JSON.stringify({session}));
  const state={observer:current.demand,roomRevision:current.revision,presentationOutfit:current.outfit,clock:10};
  root.rotation.y=.35;
  await event('published');
  send.publish({root},state,'fixture',true,undefined,{pending:true,poseAt:Date.now()/1000,poseClock:10});
  const ack=send.waitForPose().then(ok=>event(ok?'ack':'failed'));
  if(hash.get('mode')!=='unawaited')await ack;
  await event('entered');
  if(hash.get('mode')==='wardrobe'){
    const {article}=await import('./wardrobe_article.mjs');
    const {kit,prepare,accepted}=article(48,16);
    const progress=(phase,serial)=>api('/api/physical-progress','POST',JSON.stringify({session,phase,serial}));
    await progress('wardrobe',1);
    for(let i=0;i<24;i++){
      await kit.stepAsync(...prepare(),async()=>null);
      accepted();
      if(!i)await event('firstChecked');
    }
    await progress(null,2);
  }else{
    const until=performance.now()+1800;
    while(performance.now()<until){} // block only this browsing context
  }
  await event('exited');
}
