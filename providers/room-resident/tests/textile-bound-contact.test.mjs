import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {PRESETS} from '../web/textile_presets.js';
import {kinematicSurfaceContacts} from '../web/textile_contact.js';
import {boundContactGradient,solveBoundContactRows} from '../web/textile_bound_contact.js';
import {authoredPiece} from '../web/wardrobe_textiles.js';
const V=(...a)=>new Vector3(...a);
test('a virtual dense material point has the exact signed tangent plus normal derivative',()=>{
 const row={f:[0,1,2],weights:[.4,.3,.3],detail:[.12,-.1,.005]};
 const recipe={dense:{leg:[{first:0,count:1}],bound:[{bindings:new Map([[0,row]])}]}};
 const p=[V(.01,.3,.02),V(.04,.31,.022),V(.009,.33,.021)],direction=V(.8,.1,.6).normalize();
 const evaluate=()=>{
   const e=p[1].clone().sub(p[0]),q=p[2].clone().sub(p[0]);
   return p[0].clone().multiplyScalar(row.weights[0]).addScaledVector(p[1],row.weights[1]).addScaledVector(p[2],row.weights[2]).addScaledVector(e,row.detail[0]).addScaledVector(q,row.detail[1]).addScaledVector(e.clone().cross(q).normalize(),row.detail[2]).dot(direction);
 };
 const a=boundContactGradient(recipe,{},0,p,direction),h=1e-7;
 for(let i=0;i<3;i++)for(const k of ['x','y','z']){p[i][k]+=h;const plus=evaluate();p[i][k]-=2*h;const minus=evaluate();p[i][k]+=h;assert.ok(Math.abs(a.get(i)[k]-(plus-minus)/(2*h))<1e-7);}
});
test('kinematic witness collection preserves both geometries, and body has zero inverse mass',()=>{
 const cloth={id:'cloth',p:[V(0,-.1,0)],prev:[V(0,.1,0)],faces:[],material:PRESETS.cotton},body={id:'body',p:[V(-.4,0,-.4),V(.4,0,-.4),V(0,0,.8)],faces:[[0,1,2]],material:PRESETS.cotton,kinematicSurface:true,fixedSweptGeometry:true};
 body.prev=body.p.map(p=>p.clone());const before=body.p.map(p=>p.clone());
 const inv=()=>({inv:[1]});
 const a=kinematicSurfaceContacts([cloth],inv,body,1/45,{collectOnly:true}),b=kinematicSurfaceContacts([cloth],inv,body,1/45,{collectOnly:true});
 assert.equal(a.witnesses.length,1);assert.equal(b.witnesses.length,1);assert.equal(cloth.p[0].y,-.1);
 kinematicSurfaceContacts([cloth],inv,body,1/45);
 assert.ok(cloth.p[0].y>0);assert.deepEqual(body.p,before);
});
test('dense witness response moves physical shell degrees of freedom only',()=>{
 const p=[V(0,1,0),V(.02,1,0),V(0,1,.02)];
 const m=authoredPiece('panel',PRESETS.cotton,p,{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 const before=m.p.map(p=>p.clone()),g=new Map([[0,V(0,1,0)],[1,V(0,1,0)]]);
 const r=solveBoundContactRows(m,[{gradient:g,depth:.002}]);
 assert.ok(r.corrected>0);assert.ok(Math.abs(m.p[0].y+m.p[1].y-before[0].y-before[1].y-.002)<1e-9);
 assert.deepEqual(m.p[2],before[2]);
});
test('actual posed body topology reuse refits every changed sweep endpoint and preserves CCD witnesses',async()=>{
 const {posedBodySurface}=await import('../web/textile_kinematic_surface.js');
 const B=new Float64Array(36),xyz=[[-.4,0,-.4],[.4,0,-.4],[0,0,.8]];
 for(let i=0;i<3;i++)xyz[i].map(v=>v/.0024).forEach((v,j)=>B[i*12+j]=v);
 const it={id:'skin',o:{visible:true,geometry:{index:{array:new Uint16Array([0,1,2])}}}},sim={fabric:{B,base:new Map([[it,3]])}};
 const body=posedBodySurface(sim,[],PRESETS.cotton),prior=body.source;
 const cloth={id:'cloth',p:[V(0,.08,0)],prev:[V(0,.1,0)],faces:[],material:PRESETS.cotton};
 const inv=()=>({inv:[1]}),none=kinematicSurfaceContacts([cloth],inv,body,1/45,{collectOnly:true});assert.equal(none.witnesses.length,0);
 for(let i=0;i<3;i++)B[i*12+1]=.2/.0024;
 const reused=posedBodySurface(sim,[],PRESETS.cotton,prior,body),fresh=posedBodySurface(sim,[],PRESETS.cotton,prior);
 assert.equal(reused,body);assert.deepEqual(reused.p,fresh.p);assert.deepEqual(reused.prev,fresh.prev);
 const a=kinematicSurfaceContacts([cloth],inv,reused,1/45,{collectOnly:true}).witnesses,b=kinematicSurfaceContacts([cloth],inv,fresh,1/45,{collectOnly:true}).witnesses;
 assert.equal(a.length,1);assert.equal(b.length,1);assert.equal(a[0].depth,b[0].depth);assert.equal(a[0].toi,b[0].toi);assert.deepEqual(a[0].normal,b[0].normal);
 it.o.geometry.index.array=new Uint16Array([0,2,1]);assert.notEqual(posedBodySurface(sim,[],PRESETS.cotton,reused.source,reused),reused);
});
