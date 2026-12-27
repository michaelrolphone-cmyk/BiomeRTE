// Triangular shell in SI units. No renderer, body or action dependencies.
import {V,edgesOf} from './textile_mesh.js';
import {resolveMaterial} from './textile_presets.js';
const zeros=()=>[0,0,0], triple=()=>[V(),V(),V()];
const wrap=x=>x-2*Math.PI*Math.round(x/(2*Math.PI));

// Elastic branch in parallel with a relaxing branch, including the
// off-diagonal terms. Both the stress and tangent derive from the energy.
export function responseAt(r,e,q=zeros(),out={stress:zeros(),diagonal:zeros()}){
 const C=r.membrane,f=r.relaxationFraction;
 let energy=0;
 for(let i=0;i<3;i++){
   const x=e[i],y=x-q[i],k=C[i][i],h=r.hardening[i];
   const a=x<0?k*r.compression[i]:k,b=y<0?k*r.compression[i]:k;
   const j=(i+1)%3,l=(i+2)%3;
   const t=C[i][j]*e[j]+C[i][l]*e[l],u=C[i][j]*q[j]+C[i][l]*q[l];
   out.stress[i]=(1-f)*x*(a+h*x*x)+f*y*(b+h*y*y)+t-f*u;
   out.diagonal[i]=(1-f)*(a+3*h*x*x)+f*(b+3*h*y*y);
   energy+=.5*((1-f)*x*(a*x+.5*h*x*x*x+t)+f*y*(b*y+.5*h*y*y*y+t-u));
 }
 out.energy=energy;return out;
}

// F = Ds Dm^-1. Shape gradients sum to zero even on newly split faces.
function frame(t,p,e){
 const [i,j,k]=t.face,A=p[i],B=p[j],D=p[k],U=t.U,W=t.W;
 U.subVectors(B,A).multiplyScalar(t.u[1]);
 W.subVectors(D,A);U.addScaledVector(W,t.u[2]);
 W.multiplyScalar(t.v[2]).addScaledVector(B,t.v[1]).addScaledVector(A,-t.v[1]);
 const du=U.length(),dv=W.length();
 e[0]=du-1;e[1]=dv-1;e[2]=U.dot(W);
 if(du<1e-12||dv<1e-12)return false;
 t.iu=1/du;t.iv=1/dv;return true;
}
export function directionalBending(D,u,v){
 const a=u*u,b=v*v,c=2*u*v;
 return a*a*D[0][0]+b*b*D[1][1]+c*c*D[2][2]+2*(a*b*D[0][1]+a*c*D[0][2]+b*c*D[1][2]);
}
export function makeShell(m,mat=resolveMaterial(m.material)){
 const r=mat.response,fit=m.fit||{},sx=(fit.width??1)*(fit.scale??1),sy=(fit.length??1)*(fit.scale??1);
 const nodes=m.p.map(()=>0),neighbors=m.p.map(()=>new Set());
 const uv=m.uv.map(([u,v])=>[u*sx,v*sy]);
 const coords=new Map(),area=new Map(),edges=edgesOf(m.faces),bends=[];
 const tris=m.faces.map((face,index)=>{
   const [a,b,c]=face.map(i=>uv[i]);
   let x=b[0]-a[0],y=b[1]-a[1],z=c[0]-a[0],w=c[1]-a[1];
   if(m.periodU){
     x-=m.periodU*Math.round(x/m.periodU);z-=m.periodU*Math.round(z/m.periodU);
   }
   if(m.referenceP){
     // Non-developable authored rest shapes cannot be flattened globally.
     // Use the UV chart solely to identify the warp tangent. A local
     // isometry then recovers all three intrinsic edge lengths exactly.
     const [A,B,C]=face.map(i=>m.referenceP[i]);
     const ab=B.clone().sub(A),ac=C.clone().sub(A),dir=Math.sign(x*w-y*z);
     const U=ab.clone().multiplyScalar(w).addScaledVector(ac,-y).normalize().multiplyScalar(dir);
     const W=V().crossVectors(ab,ac).normalize().multiplyScalar(dir).cross(U);
     // Scale intrinsic axes, just like a flat pattern. The mass below
     // divides out this fit, so altering a fit cannot create material.
     x=ab.dot(U)*sx;y=ab.dot(W)*sy;z=ac.dot(U)*sx;w=ac.dot(W)*sy;
     coords.set(face,[[0,0],[x,y],[z,w]]);
   }
   const det=x*w-y*z,A=Math.abs(det)*.5;
   if(!(A>0))throw RangeError('Degenerate material face');
   area.set(face,A);
   for(const i of face)nodes[i]+=A*mat.density/(3*sx*sy);
   return {face,A,u:[(y-w)/det,w/det,-y/det],v:[(z-x)/det,-z/det,x/det],
     U:V(),W:V(),lambda:zeros(),start:zeros(),e:zeros(),q:m.relaxedStrain?.slice(index*3,index*3+3)??zeros()};
 });
 for(const {a,b,opposite,faces} of edges.values()){
   neighbors[a].add(b);neighbors[b].add(a);
   if(opposite.length!==2)continue;
   const f=faces[0],chart=coords.get(f);
   const A=chart?chart[f.indexOf(a)]:uv[a],B=chart?chart[f.indexOf(b)]:uv[b];
   const x=B[0]-A[0],y=B[1]-A[1],L=Math.hypot(x,y);
   const D=directionalBending(r.bending,-y/L,x/L);
   // Hinge energy = D/2 * (theta / width)^2 * width * edgeLength.
   const width=(area.get(faces[0])+area.get(faces[1]))/L;
   bends.push({a,b,c:opposite[0],d:opposite[1],k:D*L/width,lambda:0});
 }
 if(r.relaxationFraction&&!m.relaxedStrain)m.relaxedStrain=Array(tris.length*3).fill(0);
 const shell={m,mat,r,edges,neighbors,inv:nodes.map(n=>n>0?1/n:0),tris,bends,
   grad:[triple(),triple(),triple()],stress:zeros(),diagonal:zeros(),rhs:zeros(),K:new Float64Array(9),
   axis:V(),na:V(),nb:V(),side:V(),side2:V(),ga:V(),gb:V(),cross:V()};
 for(const h of bends)h.rest=m.referenceP?(angle(shell,h,m.referenceP,false)??0):0;
 return shell;
}

function membrane(s,t,dt){
 const {r,inv,grad,K,rhs}=s,{face,e,start,lambda,u,v,U,W}=t,p=s.m.p;
 if(!frame(t,p,e))return;
 const C=r.membrane,rate=r.viscosity/dt,scale=t.A*dt*dt;
 responseAt(r,e,t.q,s);
 // Block XPBD Newton increment for lambda + A dt² stress(e) = 0.
 // Include the Kelvin-Voigt rate in both the residual and tangent.
 let aa=0,bb=0,cc=0,ab=0,ac=0,bc=0;
 for(let i=0;i<3;i++){
   const [a,b,c]=grad[i],mass=inv[face[i]];
   a.copy(U).multiplyScalar(u[i]*t.iu);b.copy(W).multiplyScalar(v[i]*t.iv);
   c.copy(U).multiplyScalar(v[i]).addScaledVector(W,u[i]);
   aa+=mass*a.lengthSq();bb+=mass*b.lengthSq();cc+=mass*c.lengthSq();
   ab+=mass*a.dot(b);ac+=mass*a.dot(c);bc+=mass*b.dot(c);
   let viscous=0;
   for(let j=0;j<3;j++){
     viscous+=C[i][j]*(e[j]-start[j]);
     K[3*i+j]=scale*((i===j?s.diagonal[i]:C[i][j])+rate*C[i][j]);
   }
   rhs[i]=-lambda[i]-scale*(s.stress[i]+rate*viscous);
 }
 // Solve the symmetric system (K^-1 + J M^-1 J^T) dλ = K^-1 rhs.
 // Forming the non-symmetric product K J M^-1 J^T and using a
 // determinant loses significant digits on narrow cut triangles.
 const A=K[4]*K[8]-K[5]*K[5],B=K[2]*K[5]-K[1]*K[8],C02=K[1]*K[5]-K[2]*K[4];
 const mult=1/(K[0]*A+K[1]*B+K[2]*C02);
 const a=A*mult,b=B*mult,c=C02*mult,d=(K[0]*K[8]-K[2]*K[2])*mult,
       g=(K[1]*K[2]-K[0]*K[5])*mult,l=(K[0]*K[4]-K[1]*K[1])*mult;
 const h0=Math.sqrt(aa+a),h10=(ab+b)/h0,h20=(ac+c)/h0;
 const h1=Math.sqrt(bb+d-h10*h10),h21=(bc+g-h10*h20)/h1;
 const h2=Math.sqrt(cc+l-h20*h20-h21*h21);
 if(!(h2>0&&Number.isFinite(h2)))return;
 const r0=(a*rhs[0]+b*rhs[1]+c*rhs[2])/h0;
 const r1=(b*rhs[0]+d*rhs[1]+g*rhs[2]-h10*r0)/h1;
 const z=(c*rhs[0]+g*rhs[1]+l*rhs[2]-h20*r0-h21*r1)/(h2*h2);
 const y=(r1-h21*z)/h1,x=(r0-h10*y-h20*z)/h0;
 // Trust region in material space. A linearization of the axial
 // lengths ceases to be reliable when a basis vector rotates through
 // a large angle. Reduce the entire Newton increment (including its
 // multiplier) together, preserving the nodal impulse balance.
 const du=s.side.set(0,0,0),dv=s.side2.set(0,0,0);
 for(let i=0;i<3;i++){
   const [gu,gv,gs]=grad[i],w=inv[face[i]];
   gu.multiplyScalar(x).addScaledVector(gv,y).addScaledVector(gs,z).multiplyScalar(w);
   du.addScaledVector(gu,u[i]);dv.addScaledVector(gu,v[i]);
 }
 const size=Math.max(du.lengthSq(),dv.lengthSq());
 const radius=.5*Math.max(1,e[0]+1,e[1]+1);
 const fraction=size>radius*radius?radius/Math.sqrt(size):1;
 lambda[0]+=x*fraction;lambda[1]+=y*fraction;lambda[2]+=z*fraction;
 for(let i=0;i<3;i++)p[face[i]].addScaledVector(grad[i][0],fraction);
}

function angle(s,h,p,derivatives){
 const {axis,side,side2,na,nb,cross}=s;
 const A=p[h.a];axis.subVectors(p[h.b],A);
 const len=axis.length();if(len<1e-12)return null;
 axis.multiplyScalar(1/len);side.subVectors(p[h.c],A);side2.subVectors(p[h.d],A);
 na.crossVectors(axis,side);nb.crossVectors(side2,axis);
 const u=na.length(),v=nb.length();if(Math.min(u,v)<1e-12)return null;
 const theta=Math.atan2(axis.dot(cross.crossVectors(na,nb)),na.dot(nb));
 if(derivatives){
   na.multiplyScalar(-1/(u*u));nb.multiplyScalar(-1/(v*v));
   const x=side.dot(axis)/len,y=side2.dot(axis)/len;
   s.ga.copy(na).multiplyScalar(x-1).addScaledVector(nb,y-1);
   s.gb.copy(na).multiplyScalar(-x).addScaledVector(nb,-y);
 }
 return theta;
}
function bend(s,h,dt){
 const {m:{p},inv,ga,gb,na,nb}=s,{a,b,c,d}=h;
 const theta=angle(s,h,p,true);if(theta===null)return;
 const w=inv[a]*ga.lengthSq()+inv[b]*gb.lengthSq()+inv[c]*na.lengthSq()+inv[d]*nb.lengthSq();
 const scale=dt*dt*h.k,rate=s.r.viscosity/dt;
 const dl=-(h.lambda+scale*(wrap(theta-h.rest)+rate*wrap(theta-h.start)))/(1+scale*(1+rate)*w);
 h.lambda+=dl;
 p[a].addScaledVector(ga,dl*inv[a]);p[b].addScaledVector(gb,dl*inv[b]);
 p[c].addScaledVector(na,dl*inv[c]);p[d].addScaledVector(nb,dl*inv[d]);
}
export function beginShell(s,dt){
 if(!(dt>0&&Number.isFinite(dt)))throw RangeError('Positive finite timestep required');
 s.pass=0;
 for(const t of s.tris){t.lambda.fill(0);frame(t,s.m.prev,t.start);}
 for(const h of s.bends){h.lambda=0;h.start=angle(s,h,s.m.prev,false)??0;}
}
export function solveShell(s,dt,profile){
 const start=profile&&performance.now();
 const reverse=s.pass++%2;
 for(let i=0,n=s.tris.length;i<n;i++)membrane(s,s.tris[reverse?n-i-1:i],dt);
 const middle=profile&&performance.now();
 for(let i=0,n=s.bends.length;i<n;i++)bend(s,s.bends[reverse?n-i-1:i],dt);
 if(profile){
   profile.membraneMs+=middle-start;
   profile.bendingMs+=performance.now()-middle;
 }
}
export function endShell(s,dt){
 const {m,r}=s;
 let i=0,maxStrain=0;
 const alpha=r.relaxationFraction?-Math.expm1(-dt/r.relaxationTime):0;
 for(const t of s.tris){
   frame(t,m.p,t.e);
   maxStrain=Math.max(maxStrain,t.e[0],t.e[1]);
   if(alpha)for(let j=0;j<3;j++)m.relaxedStrain[i++]=t.q[j]+=alpha*(t.e[j]-t.q[j]);
 }
 m.tension=maxStrain;
}
export function shellEnergy(s,dt){
 let membraneJ=0,bendingJ=0,kineticJ=0,gravityJ=0;
 for(const t of s.tris){
   frame(t,s.m.p,t.e);membraneJ+=t.A*responseAt(s.r,t.e,t.q,s).energy;
 }
 for(const h of s.bends)bendingJ+=.5*h.k*wrap((angle(s,h,s.m.p,false)??0)-h.rest)**2;
 for(let i=0;i<s.inv.length;i++)if(s.inv[i]){
   kineticJ+=.5*s.m.p[i].distanceToSquared(s.m.prev[i])/(s.inv[i]*dt*dt);
   gravityJ+=9.81*s.m.p[i].y/s.inv[i];
 }
 return {membraneJ,bendingJ,kineticJ,gravityJ,totalJ:membraneJ+bendingJ+kineticJ+gravityJ};
}

// Closed circumferential rows in the native wardrobe share one seam. Use
// the authored pattern, never the current pose, to construct the metric.
export function authoredTube(rest,columns,rows,scale,unit,material){
 const uv=[],faces=[],referenceP=[],p=[],prev=[];
 for(let j=0;j<=rows;j++)for(let i=0;i<columns;i++){
   const n=j*columns+i,v=V().fromArray(rest,3*n);
   referenceP.push(v.set(v.x*scale[0],v.y*scale[1],v.z*scale[2]).multiplyScalar(unit));
   uv.push([i,j]);p.push(V());prev.push(V());
   const next=j*columns+(i+1)%columns;
   if(j)faces.push([n-columns,next-columns,n],[n,next-columns,next]);
 }
 const shell=makeShell({p,prev,uv,faces,referenceP,periodU:columns,material});
 // These are the sewn waistband vertices already driven by the native rig.
 shell.inv.fill(0,0,columns);
 return shell;
}
