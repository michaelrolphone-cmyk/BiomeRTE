import {test} from 'node:test';
import assert from 'node:assert/strict';
import {beginShell,endShell,makeShell,predictBending,responseAt,shellEnergy} from '../web/textile_shell.js';
import {panel,pack,unpack,cut,V} from '../web/textile_mesh.js';
import {PRESETS} from '../web/textile_presets.js';
import {constraints,stepCloth} from '../web/textile_physics.js';

const near=(a,b,tol)=>assert.ok(Math.abs(a-b)<tol,`${a} differs from ${b}`);
const coupon=(material,pitch=.02)=>panel({id:'test',width:2*pitch,length:2*pitch,
  center:[0,.1,0],pitch,material});

test('cyclic tensile tangent and stress differentiate the potential on both sides of the stored maximum',()=>{
  for(const {response:r} of [PRESETS.kes_plain,PRESETS.kes_twill]){
    const q=[.031,.115,0];
    for(const e of [[.014,.090,.031],[.044,.138,.018],[-.02,-.03,0]]){
      const {stress,diagonal,energy}=responseAt(r,e,q);
      assert.ok(energy>=0);
      for(let i=0;i<2;i++){
        const h=1e-7;
        const term=a=>responseAt(r,e.map((v,j)=>j===i?v+a:v),q);
        const lo=term(-h),hi=term(h);
        near((hi.energy-lo.energy)/(2*h),stress[i],1e-6);
        near((hi.stress[i]-lo.stress[i])/(2*h),diagonal[i],1e-5);
        assert.ok(diagonal[i]>0);
      }
    }
  }
});

test('committed tensile peaks dissipate work and survive a mid-cycle cut, save and release',()=>{
  const m=coupon(PRESETS.kes_plain),s=makeShell(m),dt=1/90;
  const impose=(shell,e)=>{
    const {m}=shell;
    m.uv.forEach(([u,v],i)=>{
      m.prev[i].copy(m.p[i]);
      m.p[i].set((u-.02)*(1+e),.1,v-.02);
    });
    beginShell(shell,dt);
    const before=shellEnergy(shell,dt).membraneJ;
    endShell(shell,dt);
    const after=shellEnergy(shell,dt).membraneJ;
    assert.ok(after<=before+1e-14);
    return before-after;
  };
  assert.ok(impose(s,.04)>0);
  near(impose(s,.023),0,1e-14);
  m.inactiveStrain=m.faces.flatMap((_,i)=>[i,.01,-.01]);
  const parts=cut(m,V(-.04,.1,.005),V(.04,.1,.005),V(0,1,0),.002,()=> 'child');
  assert.equal(parts.length,2);
  let stored=0;
  for(const part of parts){
    const fresh=unpack(JSON.parse(JSON.stringify(pack(part))));
    const shell=makeShell(fresh);
    stored+=shellEnergy(shell,dt).membraneJ;
    for(const [i,t] of shell.tris.entries()){
      near(t.q[0],.04,1e-12);
      const f=m.faces[fresh.inactiveStrain[3*i]];
      for(const j of t.face)for(let k=0;k<2;k++){
        const bounds=f.map(n=>m.uv[n][k]),value=fresh.uv[j][k];
        assert.ok(Math.min(...bounds)-1e-12<=value&&value<=Math.max(...bounds)+1e-12);
      }
    }
    impose(shell,0);
    assert.ok(fresh.relaxedStrain.every(x=>x===0));
    assert.ok(impose(shell,.02)>0);
  }
  near(stored,shellEnergy(s,dt).membraneJ,1e-13);
});

test('implicit bending and grip impulses balance vertical momentum and respect traction limits',()=>{
  const dt=1/360, m=coupon(PRESETS.kes_plain,.002), s=constraints(m);
  const links=m.uv.flatMap(([u],i)=>u>.002?[]:[{a:{m,f:[i],w:[1]},
    h:{goal:m.p[i].clone(),capacityN:.1},lambda:0}]);
  const stiffness=()=>1e5;
  for(const p of m.p)p.y-=9.81*dt*dt;
  beginShell(s,dt);
  const predicted=m.p.map(p=>p.clone());
  assert.equal(predictBending(s,dt,links,stiffness),undefined);
  assert.deepEqual(m.p,predicted);
  for(const l of links)delete l.h.capacityN;
  assert.equal(predictBending(s,dt,links,stiffness),true);
  const impulse=m.p.reduce((total,p,i)=>total+(p.y-predicted[i].y)/s.inv[i],0);
  const reaction=links.reduce((total,{a,h})=>total+(h.goal.y-m.p[a.f[0]].y)*stiffness()*dt*dt,0);
  assert.ok(reaction>0);
  near(impulse/reaction,1,1e-5);
  for(const {a,h,lambda} of links)near(lambda,m.p[a.f[0]].distanceTo(h.goal)*stiffness()*dt*dt,1e-18);
});

test('dynamic 3D cantilever approaches independent static plate under small vertical deflection',()=>{
  // Miguel single warp coupon, same 4 cells and finite jaw springs as
  // benchmarks/textile_plate.py. The independent reference has no XPBD.
  const pitch=.0088/4,dt=1/360;
  const material=structuredClone(PRESETS.cotton);
  material.density=.34;material.thickness=.000767;
  material.response.bending=[[16.01e-6,0,0],[0,14.03e-6,0],[0,0,.25e-6*Math.sqrt(16.01*14.03)]];
  const m=panel({id:'coupon',material,width:pitch*5,length:.025,pitch:pitch*(1+1e-10),center:[0,1,0]});
  const onJaw=i=>Math.abs(m.uv[i][0]-pitch)<1e-10;
  for(const h of constraints(m).bends)if(onJaw(h.a)&&onJaw(h.b))h.k*=2;
  const grips=m.uv.flatMap((uv,i)=>uv[0]>pitch*1.01?[]:
    [{id:m.id,uv,goal:m.p[i].clone(),stiffnessNPerM:1e5}]);
  for(let i=0;i<45;i++){
    const report=stepCloth([m],[],[],grips,{dt,passes:6});
    assert.ok(report.checked&&report.unresolvedJ<1e-8);
  }
  const tip=m.p.filter((_,i)=>m.uv[i][0]>4.9*pitch);
  const angle=tip.reduce((sum,p)=>sum+Math.atan2(1-p.y,p.x+1.5*pitch),0)*180/Math.PI/tip.length;
  near(angle,1.18140423,.01);
});

test('retried bending uses the same Jacobian only at the exact material pose',()=>{
 const run=(cached)=>{
   const m=coupon(PRESETS.kes_plain,.002),s=constraints(m),dt=1/360;
   const link={a:{m,f:[0],w:[1]},h:{goal:m.p[0].clone()},lambda:0};
   const results=[];
   for(let i=0;i<5;i++){
     const previous=s.predictorFrame;
     if(!cached)s.predictorFrame=null;
     link.h.goal.y+=.0002;
     if(i===2)m.prev[1].y+=.0001;
     if(i===3)m.prev[1].copy(m.prev[0]); // degenerate trial
     if(i===4)m.prev[1].copy(coupon(PRESETS.kes_plain,.002).prev[1]);
     for(const p of m.p)p.y-=.00001;
     const step=dt*(i===1?1.5:1);
     beginShell(s,step);
     const ok=predictBending(s,step,[link],()=>1e5+i);
     if(cached&&i===1)assert.equal(s.predictorFrame,previous);
     if(cached&&i===2)assert.notEqual(s.predictorFrame,previous);
     results.push({ok,p:m.p.map(v=>v.toArray()),lambda:link.lambda,bends:s.bends.map(h=>h.lambda)});
   }
   return results;
 };
 const actual=run(true);
 assert.equal(actual[0].ok,true);assert.equal(actual[1].ok,true);
 assert.deepEqual(actual,run(false));
});
