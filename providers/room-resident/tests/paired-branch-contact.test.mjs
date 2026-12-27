import {Vector3} from 'three';import {PRESETS} from '../web/textile_presets.js';import {constraints,boundarySeamAdjacency} from '../web/textile_physics.js';import {softContacts} from '../web/textile_contact.js';import {authoredPiece,sewnPanelPatterns,coarsenSewnChart,bindSewnChart} from '../web/wardrobe_textiles.js';
import {test} from 'node:test';import assert from 'node:assert/strict';
import {sewnBranchPattern} from '../web/wardrobe_textiles.js';
function topology(chart){
 const adj=Array.from({length:chart.classes.length},()=>new Set()),edges=new Map();
 for(const f of chart.faces)for(let j=0;j<3;j++){
   const a=f[j],b=f[(j+1)%3],k=a<b?a+':'+b:b+':'+a;
   const row=edges.get(k)??[];row.push([a,b]);edges.set(k,row);adj[a].add(b);adj[b].add(a);
 }
 const visited=new Set(),stack=[0];while(stack.length){const a=stack.pop();if(visited.has(a))continue;visited.add(a);stack.push(...adj[a]);}
 assert.equal(visited.size,chart.classes.length);
 const boundaries=new Map();
 for(const row of edges.values()){
   assert.ok(row.length===1||row.length===2,'nonmanifold welded edge');
   if(row.length===2){assert.deepEqual(row[0],row[1].slice().reverse(),'seam winding');continue;}
   const [a,b]=row[0];boundaries.set(a,[...(boundaries.get(a)??[]),b]);boundaries.set(b,[...(boundaries.get(b)??[]),a]);
 }
 for(const row of boundaries.values())assert.equal(row.length,2);
 const seen=new Set();let loops=0;for(const a of boundaries.keys())if(!seen.has(a)){loops++;const q=[a];while(q.length){const x=q.pop();if(seen.has(x))continue;seen.add(x);q.push(...boundaries.get(x));}}
 return {loops,chi:chart.classes.length-edges.size+chart.faces.length};
}
test('actual cross-leg sewn region creates a connected manifold with two leg openings and one waist',()=>{
 const cols=20,rows=41,one=cols*rows,seams=[];
 for(let r=28;r<rows;r++)for(const c of r<33?[7,13]:[7,8,9,10,11,12,13])seams.push([r*cols+c,one+r*cols+c]);
 const chart=sewnBranchPattern(cols,rows,seams);
 assert.deepEqual(chart.branch,{r:33,lo:7,hi:13});
 assert.deepEqual(topology(chart),{loops:3,chi:-1});
 assert.equal(chart.removed.length,70);
 assert.equal(chart.map[33*20+10],chart.map[one+33*20+10]);
 assert.equal(chart.map[35*20+10],null);
 assert.notEqual(chart.map[20*28+7],chart.map[one+20*28+7]);
});
test('independent tubes and incomplete seam observations do not become a fabricated branch',()=>{
 assert.equal(sewnBranchPattern(8,4,[]),null);
 assert.equal(sewnBranchPattern(8,4,[[9,41],[10,42],[11,43]]),null);
});

const V=(...x)=>new Vector3(...x);
test('a sewn boundary is local contact adjacency; an interior stitch stack is not',()=>{
 const panel=(id,x)=>authoredPiece(id,PRESETS.cotton,[V(x,1,0),V(x+.1,1,0),V(x+.1,1,.1),V(x,1,.1)],{uv:[[0,0],[1,0],[1,1],[0,1]],faces:[[0,1,2],[0,2,3]]}).m;
 const a=panel('a',0),b=panel('b',.1),point=(m,f,w)=>({m,f,w});
 const links=[{a:point(a,[1],[1]),b:point(b,[0],[1]),h:{boundaryJoin:true}},{a:point(a,[2],[1]),b:point(b,[3],[1]),h:{boundaryJoin:true}}];
 const adjacency=boundarySeamAdjacency(links);
 assert.deepEqual(adjacency.get(a).get(b),[[[1],[0]],[[2],[3]]]);
 assert.equal(boundarySeamAdjacency([{...links[0],h:{}}]).get(a),undefined);
 // An interior diagonal is not a true material boundary, even if an
 // erroneous caller labels it as one.
 assert.equal(boundarySeamAdjacency([{a:point(a,[0,2],[.5,.5]),b:point(b,[0],[1]),h:{boundaryJoin:true}}]).get(a),undefined);
 const before=a.p.map(p=>p.clone()).concat(b.p.map(p=>p.clone()));
 const report=softContacts([a,b],constraints,1/45,undefined,{seamAdjacency:adjacency});
 assert.ok(Number.isFinite(report.normalImpulseNs));
 for(const [i,p] of a.p.concat(b.p).entries())assert.ok(p.distanceTo(before[i])<1e-9);
});
test('variable paired seam reconstructs a manifold and keeps all dense source addresses',()=>{
 const columns=16,rows=10,stride=columns,charts=[0,1].map(side=>({columns,rows,stride,p:Array.from({length:columns*rows},(_,i)=>{
   const c=i%columns,r=Math.floor(i/columns),a=c*2*Math.PI/columns;
   return V((side?-.75:.75)+.75*Math.cos(a),.02*r,.75*Math.sin(a));
 })}));
 const joins=[];for(let r=4;r<rows;r++){joins.push([r*columns+5,r*columns+3],[r*columns+11,r*columns+13]);}
 const sewn=sewnPanelPatterns(charts,joins);assert.equal(sewn.split,4);assert.ok(sewn.seam.length>0);
 for(let side=0;side<2;side++){
   const panel=sewn.panels[side],c=coarsenSewnChart(panel,charts[side].p,70,PRESETS.cotton.thickness);
   const binding=bindSewnChart(panel,charts[side].p,c);let count=0;
   binding.draw(binding.base,(i,p)=>{assert.ok(p.distanceTo(charts[side].p[i])<1e-9);count++;});
   assert.equal(count,panel.used.size);
 }
});

test('coupled shell descent includes adjacent thin membrane and hinge elements without changing existing integration',async()=>{
 const {beginShell,solveShell,shellEnergy}=await import('../web/textile_shell.js');
 const {pack,unpack}=await import('../web/textile_mesh.js');
 const h=.0001,shift=.005;
 const base=[V(0,1,0),V(.02,1,0),V(.02,h+1,0),V(.04,1.02,0),V(.04,1,0),V(0,1.02,0)];
 const uv=base.map(p=>[p.x,p.y-1]),faces=[[0,1,2],[1,4,2],[2,4,3],[0,2,5],[2,3,5]];
 const pos=base.map(p=>p.clone());pos[1].z+=shift;pos[4].x+=shift;pos[5].z+=shift*.5;
 const m=authoredPiece('mesh',PRESETS.cotton,base,{uv,faces,integration:{shell:'coupled-implicit'}},pos).m;
 const restored=unpack(JSON.parse(JSON.stringify(pack(m))));
 assert.deepEqual(restored.integration,m.integration);
 const s=constraints(restored),dt=1/45;
 assert.equal(s.coupled,true);
 beginShell(s,dt);
 const before=shellEnergy(s,dt);
 solveShell(s,dt);
 const after=shellEnergy(s,dt);
 assert.ok(after.membraneJ+after.bendingJ<before.membraneJ+before.bendingJ);
 assert.ok(restored.p.every(p=>p.toArray().every(Number.isFinite)));
 const ordinary=authoredPiece('ordinary',PRESETS.cotton,base,{uv,faces},pos).m;
 assert.equal(constraints(ordinary).coupled,false);
});

test('fresh sewn placement accounts for the same elastic seam energy as the following dynamic interval',async()=>{
 const {placementSeams}=await import('../web/textile_physics.js');
 const {settlePlacement}=await import('../web/wardrobe_textiles.js');
 const panel=(id,x)=>authoredPiece(id,PRESETS.cotton,[V(x,1,0),V(x+.1,1,0),V(x+.1,1,.1),V(x,1,.1)],{uv:[[0,0],[1,0],[1,1],[0,1]],faces:[[0,1,2],[0,2,3]],integration:{shell:'coupled-implicit'}}).m;
 const a=panel('a',0),b=panel('b',.105),p=(m,i)=>({id:m.id,binding:{f:[i],w:[1]}});
 const seams=[{a:p(a,1),b:p(b,0),slack:0,boundaryJoin:true},{a:p(a,2),b:p(b,3),slack:0,boundaryJoin:true}];
 const joined=placementSeams([a,b],seams),before=joined.energy();
 assert.ok(before>0);
 const settled=settlePlacement([a,b],{project:()=>false},1/45,seams);
 assert.ok(settled.initialJ>=before);
 assert.ok(settled.relaxedJ<settled.initialJ);
 assert.ok(joined.energy()<before);
 assert.ok(a.p.concat(b.p).every(v=>v.toArray().every(Number.isFinite)));
 assert.ok(a.p.every((v,i)=>v.equals(a.prev[i]))&&b.p.every((v,i)=>v.equals(b.prev[i])));
});

test('projected coupled trial retains real body contact receipts only after accepted physical displacement',async()=>{
 const {stepCloth}=await import('../web/textile_physics.js');
 const base=[V(0,.2,0),V(.02,.2,0),V(.02,.2,.02),V(0,.2,.02)];
 const m=authoredPiece('supported',PRESETS.cotton,base,{uv:[[0,0],[.02,0],[.02,.02],[0,.02]],faces:[[0,1,2],[0,2,3]],integration:{shell:'coupled-implicit'}}).m;
 let trials=0;
 const project=p=>{if(p.y>=.2)return false;p.y=.2;return true};
 const collider={id:'actualSupport',project,projectTrial:p=>{trials++;return project(p)}};
 const report=stepCloth([m],[collider],[],[],{dt:1/45});
 assert.equal(report.unresolvedJ,0);assert.ok(trials>0);
 assert.ok(m.p.every(p=>p.y>=.2-1e-12));
 assert.equal(m.contacts.actualSupport,true);
 assert.ok(m.contactNodes.actualSupport.size>0);
 assert.ok(m.contactEstimate.forceN>0);
});

test('reconstruct native paired material from actual indexed chart and sewing, never names',async()=>{
 const {reconstructPairedFitted,ringPattern}=await import('../web/wardrobe_textiles.js');
 const {BufferGeometry,Float32BufferAttribute,Mesh}=await import('three');
 const columns=16,rows=10,count=columns*rows;
 const parts=[0,1].map(side=>{
   const p=Array.from({length:count},(_,i)=>{
     const c=i%columns,r=Math.floor(i/columns),a=c*2*Math.PI/columns;
     return V((side?-.075:.075)+.075*Math.cos(a),.02*r,.075*Math.sin(a));
   });
   const geo=new BufferGeometry();geo.setAttribute('position',new Float32BufferAttribute(p.flatMap(v=>v.toArray()),3));geo.setIndex(ringPattern(columns,rows).faces.flat());
   const it={o:new Mesh(geo),labels:[['arbitrary label '+side,geo.index.count/3,count]],source:geo.attributes.position.array.slice(),freeWorld:new Float32Array(3*count)};
   return {mesh:{it,xyz:it.freeWorld},begin:0,count,start:70*side,s:{sites:Array(70)}};
 });
 const [a,b]=parts.map(p=>p.mesh.it);
 const g={parts,joins:[]};
 for(let r=4;r<rows;r++)g.joins.push([a.freeWorld,3*(r*columns+5),b.freeWorld,3*(r*columns+3)],[a.freeWorld,3*(r*columns+11),b.freeWorld,3*(r*columns+13)]);
 const result=reconstructPairedFitted(g,PRESETS.cotton,{identity:'arbitrary'});
 assert.equal(result.length,1);
 const {sewn,pieces,dense,seams}=result[0];
 assert.equal(sewn.split,4);assert.equal(pieces.length,2);assert.ok(seams.length>0);
 assert.notEqual(pieces[0].m.id,pieces[1].m.id);
 assert.equal(pieces[0].m.integration.shell,'coupled-implicit');
 let samples=0;dense.forEach((d,side)=>d.draw(d.base,(i,p)=>{assert.ok(p.distanceTo(V().fromArray(parts[side].mesh.it.source,3*i))<1e-8);samples++;}));
 assert.equal(samples,sewn.panels.reduce((sum,p)=>sum+p.used.size,0));
 assert.deepEqual(reconstructPairedFitted({...g,joins:[]},PRESETS.cotton),[]);
});

test('only actual sewn waist exterior rings participate in shared upper support',async()=>{
 const {sewnWaistRings,supportSewnWaist}=await import('../web/wardrobe_textiles.js');
 const cols=20,rows=41,one=cols*rows,seams=[];
 for(let r=28;r<rows;r++)for(const c of r<33?[7,13]:[7,8,9,10,11,12,13])seams.push([r*cols+c,one+r*cols+c]);
 const chart=sewnBranchPattern(cols,rows,seams),rings=sewnWaistRings(chart);
 assert.equal(rings.length,8);assert.ok(rings.every(r=>r.length===28&&new Set(r).size===28));
 assert.ok(!rings.flat().includes(chart.map[33*20+10]),'medial crotch stitch is not exterior waist');
 assert.ok(!rings.flat().includes(chart.map[32*20+10]),'leg below true branch is not waist');
 const base=chart.classes.map(ids=>V((ids[0]<one?1:-1)*Math.cos(ids[0]%cols/cols*2*Math.PI)*.1,Math.floor((ids[0]%one)/cols)*.02,Math.sin(ids[0]%cols/cols*2*Math.PI)*.1));
 // This fixture exercises coordinate ownership and velocity transfer
 // independently of actual material construction and collision.
 const p=base.map(v=>v.clone()),m={p,prev:p.map(v=>v.clone().add(V(.01,0,0))),referenceP:base,material:PRESETS.cotton};
 const own={},other={},sim={list:[own,other]};
 const measured=supportSewnWaist(m,chart,sim,(world,positions,velocity,rest,at,n,w,y,gap,whole)=>{
   assert.deepEqual(world.list,[other]);assert.equal(n,8);assert.equal(w,28);assert.equal(whole,true);
   assert.ok(gap>0);
   const i=at(0,0);positions[i]+=.01/.0024;velocity[i]=0;
 },{items:[own]});
 assert.deepEqual(measured,{rows:8,perimeter:28});
 assert.equal(p[rings[0][0]].x,base[rings[0][0]].x+.01);
 assert.equal(m.prev[rings[0][0]].x,p[rings[0][0]].x);
 assert.ok(p[chart.map[32*20+10]].equals(base[chart.map[32*20+10]]));
});

test('structured dense source uses actual signed native material addresses and true sewing topology',async()=>{
 const {structuredDenseCharts,ringPattern}=await import('../web/wardrobe_textiles.js');
 const {BufferGeometry,Float32BufferAttribute,Mesh}=await import('three');
 const cols=16,rows=10,one=cols*rows,joins=[];
 for(let r=4;r<rows;r++)for(let c=5;c<=10;c++)joins.push([r*cols+c,one+r*cols+c]);
 const chart=sewnBranchPattern(cols,rows,joins);
 const source=Array.from({length:2*one},(_,i)=>{
   const side=i>=one?1:-1,k=i%one,r=Math.floor(k/cols),c=k%cols,a=c*2*Math.PI/cols;
   return V(side*(.075+.075*Math.cos(a)),r*.02,.075*Math.sin(a));
 });
 const base=chart.classes.map(ids=>ids.reduce((q,i)=>q.add(source[i]),V()).divideScalar(ids.length));
 const geo=new BufferGeometry();geo.setAttribute('position',new Float32BufferAttribute(source.flatMap(p=>p.toArray()),3));
 const faces=ringPattern(cols,rows).faces;geo.setIndex(faces.concat(faces.map(f=>f.map(i=>i+one))).flat());
 const it={o:new Mesh(geo),labels:[['arbitrary first',faces.length,one],['arbitrary second',faces.length,one]],source:geo.attributes.position.array.slice()};
 const id=new Uint32Array(source.length*16),w=new Float64Array(id.length);
 for(let i=0;i<source.length;i++){id[16*i]=3*i;w[16*i]=1;}
 const result=structuredDenseCharts({},{it,id,w},chart,base);
 assert.ok(result);assert.equal(result.leg.length,2);assert.equal(result.sewn.split,4);
 for(let side=0;side<2;side++){
   let n=0;result.bound[side].draw(base,(i,p)=>{assert.ok(p.toArray().every(Number.isFinite));n++;});
   assert.equal(n,result.sewn.panels[side].used.size);
 }
});

test('native signed trim stencil preserves translation even when its support crosses a redundant inner chart',async()=>{
 const {transferStructuredTrim}=await import('../web/wardrobe_textiles.js');
 const cols=16,rows=10,one=cols*rows,joins=[];
 for(let r=4;r<rows;r++)for(let c=5;c<=10;c++)joins.push([r*cols+c,one+r*cols+c]);
 const chart=sewnBranchPattern(cols,rows,joins),source=Array.from({length:2*one},(_,i)=>V(i%cols*.01,Math.floor(i%one/cols)*.02,i>=one?.1:0));
 const translation=V(.01,.02,-.015),base=chart.classes.map(ids=>source[ids[0]].clone().add(translation));
 const id=new Uint32Array(16),w=new Float64Array(16);
 id[0]=3*(7*cols+5);w[0]=1.05;
 id[1]=3*(7*cols+6);w[1]=-.05; // legitimate native signed stencil beyond an outer seam.
 const original=V(.04,.14,.002),result=[];
 const count=transferStructuredTrim({leg:[]},{id,w},chart,base,source,original.toArray(),(i,p)=>result.push(p.clone()));
 // Welded boundary source addresses have true shared position; choose
 // the left source side so this example is exact under translation.
 assert.equal(count,1);assert.ok(result[0].distanceTo(original.clone().add(translation))<1e-12);
});

test('projected native integration preserves the calibrated solver and commits actual contact only once per sweep',async()=>{
 const {stepCloth}=await import('../web/textile_physics.js');
 const base=[V(0,.2,0),V(.02,.2,0),V(.02,.2,.02),V(0,.2,.02)];
 const m=authoredPiece('supported-native',PRESETS.cotton,base,{uv:[[0,0],[.02,0],[.02,.02],[0,.02]],faces:[[0,1,2],[0,2,3]],integration:{shell:'projected-native'}}).m;
 const s=constraints(m);assert.equal(s.coupled,false);assert.equal(s.projected,true);
 let trials=0;
 const project=p=>{if(p.y>=.2)return false;p.y=.2;return true};
 const collider={id:'actualSupport',project,projectTrial:p=>{trials++;return project(p)}};
 const report=stepCloth([m],[collider],[],[],{dt:1/45});
 assert.ok(report.unresolvedJ<1e-8);assert.ok(trials>0);
 assert.ok(m.p.every(p=>p.y>=.2-1e-12));
 assert.equal(m.contacts.actualSupport,true);assert.ok(m.contactNodes.actualSupport.size>0);
});

test('paired leg support preserves separate material rings and actual assigned limb identity',async()=>{
 const {sewnLegRings,supportSewnLegs}=await import('../web/wardrobe_textiles.js');
 const cols=16,rows=10,one=cols*rows,joins=[];
 for(let r=4;r<rows;r++)for(let c=5;c<=10;c++)joins.push([r*cols+c,one+r*cols+c]);
 const chart=sewnBranchPattern(cols,rows,joins),rings=sewnLegRings(chart);
 assert.deepEqual(rings.map(r=>r.length),[4,4]);assert.ok(rings.flat(2).every(i=>Number.isInteger(i)));
 assert.equal(new Set(rings.flat(2)).size,2*4*cols);
 const base=chart.classes.map(ids=>V((ids[0]<one?1:-1)*.1,Math.floor((ids[0]%one)/cols)*.02,ids[0]%cols*.002)),p=base.map(v=>v.clone());
 const m={p,prev:p.map(v=>v.clone()),referenceP:base,material:PRESETS.cotton};
 const observed=[];
 const result=supportSewnLegs(m,chart,{list:[]},(world,positions,velocity,rest,at,n,w,y,gap,whole,side)=>{
   observed.push(side);const i=at(0,0);positions[i]+=.01/.0024;
 },{association:[2,1]});
 assert.deepEqual(result,{association:[2,1],rows:[4,4]});assert.deepEqual(observed,[2,1]);
 assert.ok(Math.abs(p[rings[0][0][0]].x-base[rings[0][0][0]].x-.01)<1e-12);
 assert.ok(p[chart.map[4*cols+7]].equals(base[chart.map[4*cols+7]]));
});

test('cooperative worn placement and physical interval reproduce identical material positions, velocities and seam work',async()=>{
 const {settlePlacement,settlePlacementSteps}=await import('../web/wardrobe_textiles.js');
 const {stepCloth,stepClothSteps,placementSeams}=await import('../web/textile_physics.js');
 const {runScene}=await import('../web/textile_async.js');
 const make=()=>{
   const panel=(id,x)=>authoredPiece(id,PRESETS.cotton,[V(x,1,0),V(x+.1,1,0),V(x+.1,1,.1),V(x,1,.1)],{uv:[[0,0],[1,0],[1,1],[0,1]],faces:[[0,1,2],[0,2,3]],integration:{shell:'coupled-implicit'}}).m;
   const a=panel('a',0),b=panel('b',.105),p=(m,i)=>({id:m.id,binding:{f:[i],w:[1]}}),mesh=[a,b];
   const seams=[{a:p(a,1),b:p(b,0),slack:0,boundaryJoin:true},{a:p(a,2),b:p(b,3),slack:0,boundaryJoin:true}];
   return {mesh,seams};
 };
 const snapshot=({mesh})=>mesh.map(m=>({p:m.p.map(v=>v.toArray()),prev:m.prev.map(v=>v.toArray()),stepSeconds:m.stepSeconds}));
 const direct=make(),cooperative=make(),dt=1/45,skin={project:()=>false};
 let tick=0,yields=0;const now=()=>tick+=9,present=()=>{yields++;};
 const a=settlePlacement(direct.mesh,skin,dt,direct.seams);
 const b=await runScene(check=>settlePlacementSteps(cooperative.mesh,skin,dt,cooperative.seams,check),present,now,async()=>{});
 assert.ok(yields>0,'actual placement yielded');
 assert.deepEqual(b,a);assert.deepEqual(snapshot(cooperative),snapshot(direct));
 assert.equal(placementSeams(cooperative.mesh,cooperative.seams).energy(),placementSeams(direct.mesh,direct.seams).energy());
 const before=yields;
 const ra=stepCloth(direct.mesh,[],direct.seams,[],{dt,preferIterations:true});
 const rb=await runScene(check=>stepClothSteps(cooperative.mesh,[],cooperative.seams,[],{dt,preferIterations:true,shouldYield:check}),present,now,async()=>{});
 assert.ok(yields>before,'actual physical sweeps yielded');
 assert.deepEqual(snapshot(cooperative),snapshot(direct));
 for(const field of ['checked','substeps','retries','iterationRetries','unresolvedJ','workBoundJ'])assert.equal(rb[field],ra[field],field);
});
