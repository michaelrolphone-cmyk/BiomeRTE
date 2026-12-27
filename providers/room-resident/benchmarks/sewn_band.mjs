// Repeatable physical fixture. All dimensions are in metres. Model a
// two-panel wristband on a horizontal forearm. No joint fasteners.
import assert from 'node:assert/strict';
import {V,panel,pack,mass} from '../web/textile_mesh.js';
import {Workshop} from '../web/textile_shop.js';
import {PRESETS} from '../web/textile_presets.js';
import {capsule} from '../web/room_fabric.js';
const R=.041,arm=.032,y=.35,width=.04,n=8;
const length=2*n*R*Math.sin(Math.PI/(2*n));
const stock=panel({id:'cloth-1',material:PRESETS.jersey,width:2*width,length,
  pitch:.02,center:[0,y,0]});
let shop=new Workshop({epoch:'band',seq:0,serial:2,pieces:[pack(stock)],seams:[],holds:{},events:[],tools:[]});
// Cut across the full width using the workshop blade intersection.
assert.ok(shop.slice(V(0,y,-.10),V(0,y,.10),.002));
assert.equal(shop.meshes.length,2);
assert.ok(Math.abs(shop.meshes.reduce((s,m)=>s+mass(m),0)-mass(stock))<1e-14);
// Lay the two half patterns on a forming jig before stitching. This is
// the only placement in the fixture. The flat rest charts are untouched.
for(const [j,m] of shop.meshes.entries()){
 const left=Math.min(...m.uv.map(([u])=>u));
 for(const [i,[u,v]] of m.uv.entries()){
   const t=Math.PI*v/length;
   m.p[i].set(u-left-width/2,y+(j?1:-1)*(.0005+R*Math.sin(t)),R*Math.cos(t));
   m.prev[i].copy(m.p[i]);
 }
}
const needle={id:'needle-3',kind:'needle',p:[],yaw:0,thread:1};
for(const z of [-R,R])for(const x of [-width/2,0,width/2]){
 needle.p=[x-.032,y+.008,z];needle.press=0;
 assert.ok(shop.act(needle,1,[]));
}
const joins=shop.seams.length;
assert.equal(joins,6);
let maxStrain=0,maxSeparation=0,residualJ=0,contacts=0,minRadius=Infinity,frames=0;
const center=()=>shop.meshes.flatMap(m=>m.p).reduce((p,q)=>p.add(q),V())
 .divideScalar(shop.meshes.reduce((s,m)=>s+m.p.length,0));
const start=performance.now();
let pads={},cmd=null;
function tick(h,old,left=-.12,prior=left){
 const body=capsule('resident',V(left,h,0),V(.16,h,0),arm,V(prior,old,0),V(.16,old,0));
 const ok=shop.step({pads,joints:{}},[body],cmd,1,cmd?.action??'');
 const r=shop.observation.integration;
 assert.ok(ok,JSON.stringify(r));
 assert.ok(r.checked&&shop.seams.length===joins);
 assert.ok(!shop.meshes.some(m=>m.anchor));
 if(!Object.keys(pads).length)assert.ok(!Object.keys(shop.holds).length);
 residualJ+=r.unresolvedJ;frames++;
 for(const {a,b} of shop.seams)maxSeparation=Math.max(maxSeparation,shop.point(a).distanceTo(shop.point(b)));
 if(shop.meshes.some(m=>m.contacts.resident))contacts++;
 for(const m of shop.meshes){
   maxStrain=Math.max(maxStrain,m.tension);
   if(left<-.04)for(const p of m.p)minRadius=Math.min(minRadius,Math.hypot(p.y-h,p.z));
 }
}
// Insert the arm through the open tube, load the band, save and reload,
// then lift and remove the supporting limb under continuous contact.
tick(y,y,-.12,.12);
for(let i=0;i<12;i++)tick(y,y);
const supported=center();
assert.ok(shop.meshes.some(m=>m.contacts.resident));
assert.ok(Math.abs(supported.x)<width&&Math.hypot(supported.y-y,supported.z)<R);
shop=new Workshop(JSON.parse(JSON.stringify(shop.snapshot())));
const rise=.032;
for(let i=1;i<=16;i++)tick(y+rise*i/16,y+rise*(i-1)/16);
const lifted=center();
assert.ok(shop.meshes.some(m=>m.contacts.resident));
// Hold one seam with measured opposing pads while removing the arm.
// An unsupported sleeve follows the arm by friction during withdrawal.
const grip=shop.seams[1].a,at=shop.point(grip);
const oppose=gap=>({right:{thumb:[at.x,at.y,at.z-gap/2],index:[at.x,at.y,at.z+gap/2]}});
pads=oppose(.021);cmd={action:'take_textile',hand:'right',id:grip.id,uv:grip.uv};
tick(y+rise,y+rise);
assert.ok(shop.observation.effect);
cmd=null;
for(let i=1;i<=8;i++)tick(y+rise,y+rise,-.12+.03*i,-.12+.03*(i-1));
pads=oppose(.034);cmd={action:'release_textile',hand:'right',id:grip.id};
tick(y+rise,y+rise,.12,.12);
assert.ok(shop.observation.effect&&!Object.keys(shop.holds).length);
cmd=null;pads={};
for(let i=0;i<8;i++)tick(y+rise,y+rise,.12,.12);
const drop=lifted.y-center().y;
console.log(JSON.stringify({frames,joins,contacts,maxStrain,maxSeparation,residualJ,minRadius,
 lift:lifted.y-supported.y,drop,mass:mass(stock),wallMs:performance.now()-start}));
assert.ok(residualJ<1e-7&&maxStrain<.25);
assert.ok(contacts>10&&lifted.y-supported.y>.025&&drop>.045);
assert.ok(maxSeparation<.003&&minRadius>=arm-.0005);
