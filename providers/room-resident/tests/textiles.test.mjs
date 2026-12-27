import test from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {V,cut,panel,locate,mass,pack,unpack} from '../web/textile_mesh.js';
import {box} from '../web/room_fabric.js';
import {Workshop} from '../web/textile_shop.js';
import {stepCloth} from '../web/textile_physics.js';
import {textileController} from '../web/textile_view.js';
import {measureTactile} from '../web/body_tactile.js';
import {inventory,encode} from '../web/film.js';

const mat={density:.16,warp:.92,weft:.83,shear:.49,bend:.064,thickness:.00052,friction:.48,damping:.032,roughness:.8,color:'#4860ac',pattern:'stripe',name:'cotton'};
const original=(id='cloth-1',y=0,material=mat)=>panel({id,material,width:.4,length:.3,center:[0,y,0],pitch:.05});
const up=V(0,1,0),near=(x,y,tol=1e-9)=>assert.ok(Math.abs(x-y)<tol,[x,y].join(' vs '));
let serial=1;
function stroke(ms,a,b){
 return ms.flatMap(m=>cut(m,V(a[0],0,a[1]),V(b[0],0,b[1]),up,.01,()=>'cloth-'+(++serial)));
}
const sum=ms=>ms.reduce((s,m)=>s+mass(m),0);
const table=box('support',[0,-.025,0],[1,.05,1]);
const state=(pieces,tools=[])=>({seq:0,serial:25,epoch:'abc',pieces:pieces.map(pack),tools,holds:{},seams:[],events:[]});
const tool=(kind,p)=>({kind,p,yaw:0,press:0,pitch:.004,id:kind+'-4',size:[.06,.008,.01],thread:3,bottom:.004,grip:.004});
const pad=(p,d=.032)=>({thumb:[p[0]-d/2,p[1],p[2]],index:[p[0]+d/2,p[1],p[2]]});
function cycle(shop,id,action,at,gap,op,extra={}){
 shop.step({pads:{right:pad(at,gap)},joints:{}},[table],{action,hand:'right',id,pressure:1,...extra},1,op);
 return shop.observation.effect;
}
test('partial, curved and repeated cuts conserve material, velocity, UVs and untouched faces across restart',()=>{
 const m=original();for(const p of m.prev)p.x-=.003;
 const f=m.faces[0],corners=f.map(i=>m.uv[i]);
 const originalMass=mass(m),path=i=>[-.25+i*.05,.044*Math.sin(i*.66)+.013];
 let pieces=[m];
 for(let i=0;i<6;i++)pieces=stroke(pieces,path(i),path(i+1));
 assert.equal(pieces.length,1);assert.ok(pieces[0].p.length>m.p.length);
 for(let i=6;i<10;i++)pieces=stroke(pieces,path(i),path(i+1));
 assert.equal(pieces.length,2);assert.equal(pieces[1].parent,m.id);
 assert.ok(pieces.some(m=>m.faces.some(t=>JSON.stringify(t.map(i=>m.uv[i]))===JSON.stringify(corners))));
 pieces=stroke(pieces,[.011,-.2],[.011,.2]);assert.equal(pieces.length,4);
 const saved=JSON.parse(JSON.stringify(pieces.map(pack)));
 pieces=saved.map(unpack);
 assert.equal(new Set(pieces.map(m=>m.id)).size,4);near(sum(pieces),originalMass);
 for(const m of pieces){
   assert.deepEqual(m.material,mat);
   m.p.forEach((p,i)=>{near(p.x-m.prev[i].x,.003);near(p.z,m.uv[i][1]-.15);near(p.x,m.uv[i][0]-.2);});
 }
});
test('an interior slit has two lips; misses and an already open boundary are inert',()=>{
 const m=original();
 assert.equal(stroke([m],[1,1],[2,1])[0],m);
 const [q]=stroke([m],[.011,.017],[.016,.021]);assert.ok(q.p.length>m.p.length);
 const halves=stroke([m],[-1,0],[1,0]);assert.equal(halves.length,2);
 assert.deepEqual(stroke(halves,[-1,0],[1,0]),halves);
});
test('off-grid and rotated passes through a deformed surface',()=>{
 for(let i=0;i<40;i++){
   const m=original(),angle=i*.373,a=Math.cos(angle),b=Math.sin(angle);
   for(const p of m.p)p.y=.006*Math.cos(17*p.x);
   const pieces=stroke([m],[-a+.011,-b+.008],[a+.011,b+.008]);
   assert.equal(pieces.length,2);near(sum(pieces),mass(m));
 }
});
test('gravity, support and material anisotropy, then free fall',()=>{
 const a=original('cloth-1',.24),b=original('cloth-2',.24,{...mat,warp:.22,weft:.36,bend:.012,shear:.13});
 for(const m of [a,b]){
   for(let i=0;i<45;i++)stepCloth([m],[table],[],[]);
   assert.ok(m.contacts.support);assert.ok(m.p.every(p=>p.y>=.00899));
   for(let i=0;i<14;i++)stepCloth([m],[table],[],[{id:m.id,uv:[.2,.15],goal:V(.12,.15,0)}]);
 }
 assert.ok(a.p.some((p,i)=>p.distanceTo(b.p[i])>.003));
 for(let i=0;i<40;i++)stepCloth([b],[],[],[]);
 assert.ok(b.contacts.floor);
});
test('physical pad closure, blade reach and measured miss',()=>{
 const p=[-.231,.012,.011],t=tool('scissors',p),s=new Workshop(state([original('cloth-1',.009)],[t]));
 assert.equal(cycle(s,t.id,'take_textile',[1,1,1],.032,'miss'),false);
 assert.equal(cycle(s,t.id,'take_textile',p,.032,'take'),true);
 const initial=s.meshes[0].faces.length;
 assert.equal(cycle(s,t.id,'operate_tool',p,.032,'open'),false);
 assert.equal(cycle(s,t.id,'operate_tool',p,.019,'close'),true);
 assert.ok(s.meshes[0].faces.length>initial);assert.equal(s.events.at(-1).kind,'cut');
});
test('join two layered swatches as a stitched patch, persist it, recut and remove a stitch',()=>{
 const needle=tool('needle',[-.032,.018,0]),s=new Workshop(state([original('cloth-1',.009),original('cloth-2',.0104)],[needle]));
 const t=s.tools[0];
 assert.ok(cycle(s,t.id,'take_textile',t.p,.032,'hold'));
 assert.ok(cycle(s,t.id,'operate_tool',t.p,.019,'pierce'));
 assert.equal(s.seams.length,1);assert.ok(t.thread<3);assert.ok(s.meshes[0].contacts['cloth-2']);
 for(let i=1;i<=4;i++){
   const pos=[-.032+.016*i,.018,.004*i];
   cycle(s,t.id,'operate_tool',pos,.032,'lift'+i);
   cycle(s,t.id,'operate_tool',pos,.019,'pierce'+i);
 }
 assert.ok(s.seams.length>=3);
 const resumed=new Workshop(JSON.parse(JSON.stringify(s.snapshot())));assert.deepEqual(resumed.seams,s.seams);
 resumed.slice(V(-.3,.01,.088),V(.3,.01,.088),.012);
 assert.equal(resumed.meshes.length,4);
 for(const seam of resumed.seams)for(const a of [seam.a,seam.b])assert.ok(resumed.point(a));
 const hit=resumed.point(resumed.seams[0].a),ripper=tool('ripper',hit.sub(V(.047,0,0)).toArray());
 assert.ok(resumed.act(ripper,1,[]));assert.equal(resumed.seams.length,s.seams.length-1);
});
test('machine needle needs layers and thread, applies a measured feed and preserves seams under tension',()=>{
 const machine=tool('machine',[0,0,0]),s=new Workshop(state([original('cloth-1',.009),original('cloth-2',.0104)],[machine]));
 const t=s.tools[0];t.thread=0;
 for(let i=0;i<9;i++)s.act(t,1,[]);
 assert.equal(s.seams.length,0);t.thread=2;
 for(let i=0;i<9;i++)s.act(t,1,[]);
 assert.ok(t.feedLeft>0);const a=s.seams[0].a;
 const p=s.point(a);s.step({joints:{}},[],null,0,'');assert.ok(t.feedLeft<t.pitch);
 assert.ok(s.point(a).distanceTo(p)>0);
 for(let i=0;i<8;i++)stepCloth(s.meshes,[],s.seams,[{id:'cloth-1',uv:[.3,.12],goal:V(.13,.1,0)}]);
 assert.ok(s.point(a).distanceTo(s.point(s.seams[0].b))<.01);
});
test('measured hand probe senses a textile triangle and loses contact after displacement',()=>{
 const layer=new T.Group(),controller=textileController(layer,{},new Map()),a=original();
 controller.update({textiles:state([a])},null,false);
 const root=new T.Group(),parent=new T.Group();parent.add(root);
 const probe={p:V(0,2,0),r:3,tip:true,name:'Finger0.L'};
 const sim={root,list:[],contact15:{hands:{L:{probes:[probe]},R:{probes:[]}}}};
 const read=()=>measureTactile(sim,{},parent,controller.layer);
 assert.equal(read().contacts[0].kind,'textile');assert.equal(read().contacts[0].surface,a.id);
 for(const p of a.p)p.y+=.09;
 controller.update({textiles:{...state([a]),seq:1}},null,false);assert.equal(read().contacts.length,0);
});
test('observer and film packet reflect a new topology in the middle of a shot',async()=>{
 const scene=new T.Scene(),room={root:new T.Group()};scene.add(room.root);
 const view=room.textiles=textileController(room.root,{},new Map()),m=original();
 view.update({textiles:state([m])},null,false);
 const cast=inventory(scene,{},room),camera=new T.PerspectiveCamera();
 const frame=async i=>{const data=await (await encode(i,camera,1,cast,'rear')).arrayBuffer();return JSON.parse(new TextDecoder().decode(new Uint8Array(data,4,new DataView(data).getUint32(0,true))));};
 assert.equal((await frame(0)).meshes.length,1);
 const parts=stroke([m],[-1,.011],[1,.011]);
 view.update({textiles:{...state(parts),seq:1}},null,false);
 const after=await frame(1);assert.ok(after.replaceTextiles);assert.equal(after.meshes.length,2);
 assert.ok(after.meshes.every(x=>x.index&&x.uv&&x.position));
});
test('two separate grips survive a split and move with their own fragment',()=>{
 const s=new Workshop(state([original('cloth-1',.009)])),id='cloth-1';
 const a=[-.1,.009,-.06],b=[.1,.009,.06],pose={pads:{left:pad(a,.021),right:pad(b,.021)}};
 for(const [hand,uv,goal] of [['left',[.1,.09],a],['right',[.3,.21],b]]){
   s.step(pose,[table],{action:'take_textile',id,hand,uv,goal},1,hand);
   assert.equal(s.holds[hand].id,id);
 }
 assert.ok(s.slice(V(-.3,.01,0),V(.3,.01,0),.012));
 assert.notEqual(s.holds.left.id,s.holds.right.id);
 const restarted=new Workshop(s.snapshot());
 for(const hand of ['left','right']){
   const hold=restarted.holds[hand];
   assert.ok(restarted.point(hold).distanceTo(V(...hold.intent))<.025);
 }
});
test('worn patch follows a measured joint, survives a recut and comes off without a duplicate fitting',()=>{
 const id='cloth-1',s=new Workshop(state([original(id,.009)])),p=[-.1,.009,.05],uv=[.1,.20];
 const pose={pads:{right:pad(p,.021)},joints:{HandR:[-.12,.04,.05]},yaw:0};
 const run=action=>s.step(pose,[table],{action,id,uv,hand:'right',goal:p,joint:'HandR'},1,action);
 run('take_textile');
 const joint=pose.joints.HandR;
 pose.joints.HandR=[-.12,.34,.05];
 run('wear_textile');
 const miss=s.observation.reading;
 assert.equal(miss.attached,false);
 assert.ok(miss.held&&miss.distanceAtAttemptM>miss.reachM);
 assert.equal(miss.distanceAfterSolveM,s.point(s.holds.right).distanceTo(V(...pose.joints.HandR)));
 pose.joints.HandR=joint;
 s.step(pose,[table],{action:'wear_textile',id,uv,hand:'right',goal:p,joint:'HandR'},1,'retry');
 assert.equal(s.observation.reading.attached,true);
 assert.equal(s.piece(id).anchor.joint,'HandR');
 assert.ok(s.slice(V(-.3,.009,-.02),V(.3,.009,-.02),.007));
 assert.equal(s.meshes.filter(m=>m.article).length,1);
 assert.equal(s.meshes.filter(m=>m.anchor).length,1);
 const a=s.piece(id).anchor;
 pose.joints.HandR[1]+=.035;
 pose.pads.right=pad([p[0],p[1]+.035,p[2]],.021);
 s.step(pose,[table],null,0,'');
 assert.ok(s.point({id,uv:a.uv}).y>.03);
 run('remove_textile');
 assert.ok(s.observation.effect);assert.equal(s.piece(id).anchor,undefined);
 assert.equal(s.piece(id).article,true);
});
test('a single penetration joins three layers only when there is sufficient thread',()=>{
 const t=tool('needle',[-.032,.018,0]);
 const shop=new Workshop(state([original('cloth-1',.009),original('cloth-2',.011),original('cloth-3',.013)],[t]));
 const needle=shop.tools[0];needle.thread=.007;
 assert.equal(shop.act(needle,1,[]),false);assert.equal(needle.thread,.007);assert.equal(shop.seams.length,0);
 shop.act(needle,0,[]);needle.thread=.009;
 assert.equal(shop.act(needle,1,[]),true);assert.equal(shop.seams.length,2);near(needle.thread,.001);
 assert.deepEqual(shop.seams.map(s=>[s.a.id,s.b.id]),[['cloth-3','cloth-2'],['cloth-2','cloth-1']]);
});
