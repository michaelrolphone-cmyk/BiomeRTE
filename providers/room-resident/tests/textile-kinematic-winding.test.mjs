import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Vector3} from 'three';
import {posedSkinWinding} from '../web/textile_kinematic_surface.js';
import {kinematicSurfaceContacts} from '../web/textile_contact.js';
import {authoredPiece} from '../web/wardrobe_textiles.js';
import {PRESETS} from '../web/textile_presets.js';
const V=(...x)=>new Vector3(...x);
const tetra=()=>{
 const p=[V(0,0,0),V(1,0,0),V(0,1,0),V(0,0,1)],faces=[[0,2,1],[0,1,3],[0,3,2],[1,2,3]];
 return {p,prev:p.map(v=>v.clone()),faces};
};
test('actual solid angle distinguishes exterior from interior on a closed non-axis-aligned surface',()=>{
 const b=tetra();
 assert.ok(Math.abs(posedSkinWinding(b,V(.1,.1,.1))-1)<1e-12);
 assert.ok(Math.abs(posedSkinWinding(b,V(.5,.5,.5)))<1e-12);
 assert.ok(Math.abs(posedSkinWinding(b,V(.1,.1,-.0001)))<1e-12);
 assert.ok(Math.abs(posedSkinWinding(b,V(.1,.1,.0001))-1)<1e-12);
 b.p.forEach(p=>p.x+=1);
 assert.ok(Math.abs(posedSkinWinding(b,V(.6,.1,.1),.5)-1)<1e-12);
});
test('collect active preloaded contact from real zero-motion geometry without fabricating an overlap',()=>{
 const b={id:'body',p:[V(-.2,0,-.2),V(0,0,.2),V(.2,0,-.2)],faces:[[0,1,2]],material:PRESETS.wardrobe,kinematicSurface:true};
 b.prev=b.p.map(v=>v.clone());b.exteriorContactNormal=()=>V(0,1,0);
 const m=authoredPiece('cloth',PRESETS.wardrobe,[V(-.02,.0001,0),V(.02,.0001,0),V(0,.0001,.02)],{faces:[[0,1,2]],uv:[[0,0],[1,0],[0,1]]}).m;
 m.prev=m.p.map(v=>v.clone());const inv=()=>({inv:m.p.map(()=>1)});
 const no=kinematicSurfaceContacts([m],inv,b,1/45,{collectOnly:true});
 const yes=kinematicSurfaceContacts([m],inv,b,1/45,{collectOnly:true,collectActive:true});
 assert.equal(no.witnesses.length,0);assert.ok(yes.witnesses.length>0);
 assert.ok(yes.witnesses.every(r=>Math.abs(r.depth)<1e-12&&Math.abs(r.initialSeparation-.0001)<1e-12));
});
