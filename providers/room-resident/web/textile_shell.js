// Triangular shell in SI units. No renderer, body or action dependencies.
import {V,edgesOf,edge} from './textile_mesh.js';
import {resolveMaterial} from './textile_presets.js';
const zeros=()=>[0,0,0], triple=()=>[V(),V(),V()];
const wrap=x=>x-2*Math.PI*Math.round(x/(2*Math.PI));

// Elastic branch in parallel with a relaxing branch, including the
// off-diagonal terms. Both the stress and tangent derive from the energy.
// Scratch callers may request only the energy or only the derivatives.
// Other fields in their reusable output buffer then remain untouched.
export function responseAt(r,e,q=zeros(),out={stress:zeros(),diagonal:zeros()},fields='all'){
 const needEnergy=fields!=='derivatives',needDerivatives=fields!=='energy';
 const C=r.membrane,f=r.relaxationFraction;
 let energy=0;
 for(let i=0;i<3;i++){
   const x=e[i],y=x-q[i],k=C[i][i],h=r.hardening[i];
   const a=x<0?k*r.compression[i]:k,b=y<0?k*r.compression[i]:k;
   const j=(i+1)%3,l=(i+2)%3;
   const t=C[i][j]*e[j]+C[i][l]*e[l],u=C[i][j]*q[j]+C[i][l]*q[l];
   if(needDerivatives){
     out.stress[i]=(1-f)*x*(a+h*x*x)+f*y*(b+h*y*y)+t-f*u;
     out.diagonal[i]=(1-f)*(a+3*h*x*x)+f*(b+3*h*y*y);
   }
   if(needEnergy)energy+=.5*((1-f)*x*(a*x+.5*h*x*x*x+t)+f*y*(b*y+.5*h*y*y*y+t-u));
   // For cyclic tensile data q is the peak since zero extension. The
   // return curve joins the virgin curve continuously at q. The energy
   // reduction saturates above q, keeping virgin loading forces intact.
   // Its derivative with respect to q is nonpositive, so increasing q
   // can only dissipate work. The coupling terms stay conservative.
   const loss=r.tensileSoftening?.[i];
   if(loss&&x>0&&q[i]>0){
     const z=Math.min(x,q[i]),z2=z*z,ratio=(z/q[i])**3;
     if(needEnergy)energy-=loss*z2*(k*.5+h*z2*.25-ratio*(k/5+h*z2/7));
     if(needDerivatives&&x<q[i]){
       out.stress[i]-=loss*x*(k+h*z2)*(1-ratio);
       out.diagonal[i]-=loss*((k+3*h*z2)*(1-ratio)-3*ratio*(k+h*z2));
     }
   }
 }
 if(needEnergy)out.energy=energy;
 return out;
}

// F = Ds Dm^-1. Shape gradients sum to zero even on newly split faces.
function frame(t,p,e){
 // Retain the exact order of the affine sums, including the separate
 // B and A terms in W. Reassociating them can change an adaptive trial.
 const {face,u,v,U,W}=t,A=p[face[0]],B=p[face[1]],D=p[face[2]];
 const dx=D.x-A.x,dy=D.y-A.y,dz=D.z-A.z;
 const ux=(B.x-A.x)*u[1]+dx*u[2],uy=(B.y-A.y)*u[1]+dy*u[2],uz=(B.z-A.z)*u[1]+dz*u[2];
 const wx=dx*v[2]+B.x*v[1]+A.x*(-v[1]),wy=dy*v[2]+B.y*v[1]+A.y*(-v[1]),wz=dz*v[2]+B.z*v[1]+A.z*(-v[1]);
 U.set(ux,uy,uz);W.set(wx,wy,wz);
 const du=Math.sqrt(ux*ux+uy*uy+uz*uz),dv=Math.sqrt(wx*wx+wy*wy+wz*wz);
 e[0]=du-1;e[1]=dv-1;e[2]=ux*wx+uy*wy+uz*wz;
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
   // A sewn boundary has one spatial vertex and a different flat
   // coordinate on each cut. Preserve both warp directions.
   const chart=m.faceCharts?.get(face);
   const [a,b,c]=chart?chart.uv.map(([u,v])=>[u*sx,v*sy]):face.map(i=>uv[i]);
   if(chart)coords.set(face,[a,b,c]);
   let x=b[0]-a[0],y=b[1]-a[1],z=c[0]-a[0],w=c[1]-a[1];
   if(m.periodU){
     const period=m.periodU*sx;
     x-=period*Math.round(x/period);z-=period*Math.round(z/period);
     if(!m.referenceP)coords.set(face,[[0,0],[x,y],[z,w]]);
   }
   if(m.referenceP){
     // Non-developable authored rest shapes cannot be flattened globally.
     // Use the UV chart solely to identify the warp tangent. A local
     // isometry then recovers all three intrinsic edge lengths exactly.
     const [A,B,C]=face.map(i=>m.referenceP[i]);
     const ab=B.clone().sub(A),ac=C.clone().sub(A),dir=Math.sign(x*w-y*z);
     const normal=V().crossVectors(ab,ac).normalize();
     let U,W;
     if(dir){
       U=ab.clone().multiplyScalar(w).addScaledVector(ac,-y).normalize().multiplyScalar(dir);
       W=normal.multiplyScalar(dir).cross(U);
     }else{
       // E.g. a horizontal binding has no height gradient. Keep its
       // original UVs and use the gradient of the surviving axis on the
       // actual rest triangle. If neither axis varies, assume edge AB.
       const dot=ab.dot(ac);
       const tangent=(s,t)=>ab.clone().multiplyScalar(s*ac.lengthSq()-t*dot)
         .addScaledVector(ac,t*ab.lengthSq()-s*dot).normalize();
       if(x||z){U=tangent(x,z);W=normal.cross(U);}
       else if(y||w){W=tangent(y,w);U=W.clone().cross(normal);}
       else {U=ab.clone().normalize();W=normal.cross(U);}
     }
     // Scale intrinsic axes, just like a flat pattern. The mass below
     // divides out this fit, so altering a fit cannot create material.
     x=ab.dot(U)*sx;y=ab.dot(W)*sy;z=ac.dot(U)*sx;w=ac.dot(W)*sy;
     coords.set(face,[[0,0],[x,y],[z,w]]);
   }
   const det=x*w-y*z,A=Math.abs(det)*.5;
   if(!(A>0))throw RangeError('Degenerate material face');
   area.set(face,A);
   for(const i of face)nodes[i]+=A*(chart?.material??mat).density/(3*sx*sy);
   return {face,A,response:chart?.material.response??r,u:[(y-w)/det,w/det,-y/det],v:[(z-x)/det,-z/det,x/det],
     U:V(),W:V(),lambda:zeros(),start:zeros(),e:zeros(),q:m.relaxedStrain?.slice(index*3,index*3+3)??zeros()};
 });
 for(const e of edges.values()){
   const {a,b,opposite,faces}=e;
   // Intrinsic rest lengths from the exact same material coordinate system
   // as the constitutive shell. Sewn edges use the area-weighted incident
   // chart metric; never use a deformed spatial endpoint as rest geometry.
   let weight=0,length=0,elastic=0,compression=0,hardening=0,viscous=0;
   for(const f of faces){
     const chart=coords.get(f)??f.map(i=>uv[i]),A=chart[f.indexOf(a)],B=chart[f.indexOf(b)],w=area.get(f);
     const dx=B[0]-A[0],dy=B[1]-A[1],L=Math.hypot(dx,dy);
     length+=w*L;weight+=w;
     if(L>0){
       // Partition incident membrane-cell energy among its three
       // directional edge constraints. A/L² converts membrane N/m
       // to edge N/m and preserves measured strain hardening.
       const response=m.faceCharts?.get(f)?.material.response??r;
       const u=dx/L,v=dy/L,dir=[u*u,v*v,2*u*v],C=response.membrane,share=w/(3*L*L);
       let k=0,soft=0,h=0;
       for(let i=0;i<3;i++){
         h+=(response.hardening?.[i]??0)*dir[i]**4;
         for(let j=0;j<3;j++){
           const q=dir[i]*C[i][j]*dir[j];k+=q;
           soft+=i===j?q*(response.compression?.[i]??1):q;
         }
       }
       elastic+=share*k;compression+=share*soft;hardening+=share*h;viscous+=share*k*(response.viscosity??0);
     }
   }
   e.materialLength=length/weight;
   e.materialElastic=elastic;e.materialCompression=compression;e.materialHardening=hardening;e.materialViscous=viscous;
   neighbors[a].add(b);neighbors[b].add(a);
   if(opposite.length!==2)continue;
   const f=faces[0],chart=coords.get(f);
   const A=chart?chart[f.indexOf(a)]:uv[a],B=chart?chart[f.indexOf(b)]:uv[b];
   const x=B[0]-A[0],y=B[1]-A[1],L=Math.hypot(x,y);
   let D=directionalBending(m.faceCharts?.get(f)?.material.response.bending??r.bending,-y/L,x/L);
   if(m.faceCharts){
     const other=faces[1],coords2=coords.get(other);
     const [u,v]=coords2[other.indexOf(a)],[s,t]=coords2[other.indexOf(b)];
     const len=Math.hypot(s-u,t-v);
     D=(D+directionalBending(m.faceCharts.get(other).material.response.bending,(v-t)/len,(s-u)/len))/2;
   }
   // Hinge energy = D/2 * (theta / width)^2 * width * edgeLength.
   const width=(area.get(faces[0])+area.get(faces[1]))/L;
   bends.push({a,b,c:opposite[0],d:opposite[1],k:D*L/width,lambda:0});
 }
 if(!m.relaxedStrain&&tris.some(t=>t.response.relaxationFraction||t.response.tensileSoftening))m.relaxedStrain=Array(tris.length*3).fill(0);
 // Every Newton correction moves shared vertices. Its material-space
 // trust region must hold on every incident element, including a thin
 // adjacent seam triangle, not only the currently solved element.
 const simultaneous=m.integration?.shell==="variational";
 const coupled=m.integration?.shell==="coupled-implicit",projected=simultaneous||coupled||m.integration?.shell==="projected-native";
 if(coupled){
 const incident=m.p.map(()=>[]),hinges=m.p.map(()=>[]);
 for(const t of tris)for(const i of t.face)incident[i].push(t);
 for(const h of bends)for(const i of [h.a,h.b,h.c,h.d])hinges[i].push(h);
 for(const t of tris){
   const touched=new Set(t.face.flatMap(i=>incident[i]));
   t.energyFaces=[...touched];t.energyHinges=[...new Set(t.face.flatMap(i=>hinges[i]))];
   t.coupled=[...touched].filter(q=>q!==t).map(q=>({
     q,u:t.face.map(i=>{const j=q.face.indexOf(i);return j<0?0:q.u[j]}),
     v:t.face.map(i=>{const j=q.face.indexOf(i);return j<0?0:q.v[j]})
   }));
 }
 for(const h of bends){h.nodes=[h.a,h.b,h.c,h.d];h.energyFaces=[...new Set(h.nodes.flatMap(i=>incident[i]))];h.energyHinges=[...new Set(h.nodes.flatMap(i=>hinges[i]))];}
 }
 const meanCellArea=2*tris.reduce((a,t)=>a+t.A,0)/tris.length;
 const bendingRateSquared=Math.max(r.bending[0][0],r.bending[1][1])/(mat.density*meanCellArea**2);
 if(simultaneous)for(const h of bends)h.nodes=[h.a,h.b,h.c,h.d];
 const shell={m,simultaneous,mat,r,edges,neighbors,bendingRateSquared,coupled,projected,inv:nodes.map(n=>n>0?1/n:0),tris,bends,
   grad:triple(),stress:zeros(),diagonal:zeros(),rhs:zeros(),
   hingeGrad:[V(),V(),V(),V()],side:V(),side2:V(),...(projected?{projectStart:V()}:{}),...(coupled||simultaneous?{trustE:zeros(),predicted:m.p.map(()=>V()),lineStart:[...triple(),V()],lineDelta:[...triple(),V()],lineResponse:{stress:zeros(),diagonal:zeros()}}:{})};
 for(const h of bends)h.rest=m.creases?.get(edge(h.a,h.b))??(m.referenceP?(angle(h,m.referenceP)??0):0);
 return shell;
}

// Incremental implicit objective on the material affected by an element
// correction. It includes the same constitutive law, Kelvin-Voigt rate
// term and inertial mass as the XPBD update. Neighboring triangles sharing
// a vertex must not receive an unbounded increase merely because the
// local Newton system decreased the selected element.
export function localImplicitObjective(s,t,nodes,dt,staticCut=false){
 const {r,m,inv,predicted}=s,e=s.trustE;
 let energy=0;
 for(const q of t.energyFaces){
   const {response:r}=q,C=r.membrane;
   frame(q,m.p,e);
   let viscous=0;
   for(let i=0;i<3;i++)for(let j=0;j<3;j++)
     viscous+=(e[i]-q.start[i])*C[i][j]*(e[j]-q.start[j]);
   energy+=q.A*(responseAt(r,e,q.q,s.lineResponse,'energy').energy+(staticCut?0:.5*r.viscosity/dt*viscous));
 }
 for(const h of t.energyHinges){const theta=angle(h,m.p);if(theta==null)return Infinity;const x=wrap(theta-h.rest),y=wrap(theta-h.start);energy+=.5*h.k*(x*x+(staticCut?0:r.viscosity/dt*y*y));}
 energy*=dt*dt;
 if(!staticCut)for(const i of nodes)if(inv[i])energy+=.5*m.p[i].distanceToSquared(predicted[i])/inv[i];
 return energy;
}
function membrane(s,t,dt){
 const {inv,grad,rhs}=s,{response:r,face,e,start,lambda,u,v,U,W}=t,p=s.m.p;
 if(!frame(t,p,e))return;
 const C=r.membrane,rate=r.viscosity/dt,scale=t.A*dt*dt;
 // Sweeps need stress and tangent only. Energy is evaluated separately
 // at the actual work tests, line searches and observation boundaries.
 responseAt(r,e,t.q,s,'derivatives');
 // Block XPBD Newton increment for lambda + A dt² stress(e) = 0.
 // Include the Kelvin-Voigt rate in both the residual and tangent.
 let aa=0,bb=0,cc=0,ab=0,ac=0,bc=0;
 for(let i=0;i<3;i++){
   const mass=inv[face[i]],ui=u[i],vi=v[i],du=ui*t.iu,dv=vi*t.iv;
   const ax=U.x*du,ay=U.y*du,az=U.z*du;
   const bx=W.x*dv,by=W.y*dv,bz=W.z*dv;
   const cx=U.x*vi+W.x*ui,cy=U.y*vi+W.y*ui,cz=U.z*vi+W.z*ui;
   aa+=mass*(ax*ax+ay*ay+az*az);bb+=mass*(bx*bx+by*by+bz*bz);cc+=mass*(cx*cx+cy*cy+cz*cz);
   ab+=mass*(ax*bx+ay*by+az*bz);ac+=mass*(ax*cx+ay*cy+az*cz);bc+=mass*(bx*cx+by*cy+bz*cz);
   const row=C[i];
   // Retain the initial +0 and left-to-right reduction, including signed zero.
   const viscous=0+row[0]*(e[0]-start[0])+row[1]*(e[1]-start[1])+row[2]*(e[2]-start[2]);
   rhs[i]=-lambda[i]-scale*(s.stress[i]+rate*viscous);
 }
 // Only the upper triangle enters the symmetric solve.
 const k00=scale*(s.diagonal[0]+rate*C[0][0]),k01=scale*(C[0][1]+rate*C[0][1]),k02=scale*(C[0][2]+rate*C[0][2]);
 const k11=scale*(s.diagonal[1]+rate*C[1][1]),k12=scale*(C[1][2]+rate*C[1][2]);
 const k22=scale*(s.diagonal[2]+rate*C[2][2]);
 // Solve the symmetric system (K^-1 + J M^-1 J^T) dλ = K^-1 rhs.
 // Forming the non-symmetric product K J M^-1 J^T and using a
 // determinant loses significant digits on narrow cut triangles.
 const A=k11*k22-k12*k12,B=k02*k12-k01*k22,C02=k01*k12-k02*k11;
 const mult=1/(k00*A+k01*B+k02*C02);
 const a=A*mult,b=B*mult,c=C02*mult,d=(k00*k22-k02*k02)*mult,
       g=(k01*k02-k00*k12)*mult,l=(k00*k11-k01*k01)*mult;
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
 // Recomputing the local basis products saves nine gradient vector
 // writes and reads. Preserve the order of every product.
 let ux=0,uy=0,uz=0,vx=0,vy=0,vz=0;
 for(let i=0;i<3;i++){
   const ui=u[i],vi=v[i],a=ui*t.iu,b=vi*t.iv,w=inv[face[i]];
   const dx=(U.x*a*x+W.x*b*y+(U.x*vi+W.x*ui)*z)*w;
   const dy=(U.y*a*x+W.y*b*y+(U.y*vi+W.y*ui)*z)*w;
   const dz=(U.z*a*x+W.z*b*y+(U.z*vi+W.z*ui)*z)*w;
   grad[i].set(dx,dy,dz);
   ux+=dx*ui;uy+=dy*ui;uz+=dz*ui;
   vx+=dx*vi;vy+=dy*vi;vz+=dz*vi;
 }
 const size=Math.max(ux*ux+uy*uy+uz*uz,vx*vx+vy*vy+vz*vz);
 const radius=.5*Math.max(1,e[0]+1,e[1]+1);
 let fraction=size>radius*radius?radius/Math.sqrt(size):1;
 if(!s.coupled){
   lambda[0]+=x*fraction;lambda[1]+=y*fraction;lambda[2]+=z*fraction;
   if(s.projected)s.beginTrial?.();
   for(let i=0;i<3;i++){
     if(s.projected)s.projectStart.copy(p[face[i]]);
     p[face[i]].addScaledVector(grad[i],fraction);
     if(s.projected)s.projectTrial?.(p[face[i]],s.projectStart,face[i]);
   }
   if(s.projected)s.acceptTrial?.();return;
 }
 // Apply the existing relative basis trust criterion to the actual
 // neighboring material gradients. This does not cap strain or travel;
 // it globalizes the nonlinear numerical increment at shared vertices.
 const du=s.side,dv=s.side2;
 for(const {q,u,v} of t.coupled){
   frame(q,p,s.trustE);
   const adjacentRadius=.5*Math.max(1,s.trustE[0]+1,s.trustE[1]+1);
   du.set(0,0,0);dv.set(0,0,0);
   for(let i=0;i<3;i++){
     du.addScaledVector(grad[i],u[i]);dv.addScaledVector(grad[i],v[i]);
   }
   const adjacentSize=Math.max(du.lengthSq(),dv.lengthSq());
   if(adjacentSize*fraction*fraction>adjacentRadius*adjacentRadius)
     fraction=adjacentRadius/Math.sqrt(adjacentSize);
 }
 // Globalize against the actual local implicit objective. A rejected
 // trial restores its exact material coordinates and multiplier. This
 // is numerical descent, not a maximum deformation or garment-size cap.
 const before=localImplicitObjective(s,t,face,dt);
 if(s.profile)s.profile.membraneLocalSolves=(s.profile.membraneLocalSolves??0)+1;
 for(let i=0;i<3;i++)s.lineStart[i].copy(p[face[i]]);
 let accepted=false;
 while(fraction>Number.EPSILON){
   s.beginTrial?.();
   for(let i=0;i<3;i++){p[face[i]].copy(s.lineStart[i]).addScaledVector(grad[i],fraction);s.projectTrial?.(p[face[i]],s.lineStart[i],face[i]);}
   const after=localImplicitObjective(s,t,face,dt);
   if(s.profile)s.profile.membraneLineEvaluations=(s.profile.membraneLineEvaluations??0)+1;
   if(Number.isFinite(after)&&after<=before+32*Number.EPSILON*Math.max(Math.abs(before),Math.abs(after))){accepted=true;break;}
   fraction*=.5;
 }
 if(!accepted){for(let i=0;i<3;i++)p[face[i]].copy(s.lineStart[i]);return;}
 s.acceptTrial?.();
 lambda[0]+=x*fraction;lambda[1]+=y*fraction;lambda[2]+=z*fraction;
}

function angle(h,p,grad){
 // Keep the hinge frame in local scalars. Store the four gradients
 // only when a correction uses them.
 const A=p[h.a],B=p[h.b],C=p[h.c],D=p[h.d];
 const x=B.x-A.x,y=B.y-A.y,z=B.z-A.z;
 const len=Math.sqrt(x*x+y*y+z*z);if(len<1e-12)return null;
 const inv=1/len,ax=x*inv,ay=y*inv,az=z*inv;
 const cx=C.x-A.x,cy=C.y-A.y,cz=C.z-A.z;
 const dx=D.x-A.x,dy=D.y-A.y,dz=D.z-A.z;
 const nx=ay*cz-az*cy,ny=az*cx-ax*cz,nz=ax*cy-ay*cx;
 const mx=dy*az-dz*ay,my=dz*ax-dx*az,mz=dx*ay-dy*ax;
 const u=Math.sqrt(nx*nx+ny*ny+nz*nz),v=Math.sqrt(mx*mx+my*my+mz*mz);
 if(Math.min(u,v)<1e-12)return null;
 const sin=ax*(ny*mz-nz*my)+ay*(nz*mx-nx*mz)+az*(nx*my-ny*mx);
 const theta=Math.atan2(sin,nx*mx+ny*my+nz*mz);
 if(grad){
   const na=grad[2].set(nx,ny,nz).multiplyScalar(-1/(u*u));
   const nb=grad[3].set(mx,my,mz).multiplyScalar(-1/(v*v));
   const a=(cx*ax+cy*ay+cz*az)/len,b=(dx*ax+dy*ay+dz*az)/len;
   grad[0].copy(na).multiplyScalar(a-1).addScaledVector(nb,b-1);
   grad[1].copy(na).multiplyScalar(-a).addScaledVector(nb,-b);
 }
 return theta;
}
function projectHinge(s,p,i,direction,delta){
 s.projectStart.copy(p[i]);p[i].addScaledVector(direction,delta);
 s.projectTrial?.(p[i],s.projectStart,i);
}
function bend(s,h,dt){
 const {m:{p},inv,hingeGrad:g}=s,{a,b,c,d}=h;
 const ga=g[0],gb=g[1],na=g[2],nb=g[3];
 const theta=angle(h,p,g);if(theta===null)return;
 const w=inv[a]*ga.lengthSq()+inv[b]*gb.lengthSq()+inv[c]*na.lengthSq()+inv[d]*nb.lengthSq();
 const scale=dt*dt*h.k,rate=s.r.viscosity/dt;
 const dl=-(h.lambda+scale*(wrap(theta-h.rest)+rate*wrap(theta-h.start)))/(1+scale*(1+rate)*w);
 if(!s.coupled){
   h.lambda+=dl;
   if(s.projected){
     // Copy hinge gradients before a contact callback can touch its
     // scratch values; apply the same native increment and actual
     // nonpenetration together on this qualified metric.
     s.beginTrial?.();
     projectHinge(s,p,a,ga,dl*inv[a]);projectHinge(s,p,b,gb,dl*inv[b]);
     projectHinge(s,p,c,na,dl*inv[c]);projectHinge(s,p,d,nb,dl*inv[d]);
     s.acceptTrial?.();
   }else{
     p[a].addScaledVector(ga,dl*inv[a]);p[b].addScaledVector(gb,dl*inv[b]);
     p[c].addScaledVector(na,dl*inv[c]);p[d].addScaledVector(nb,dl*inv[d]);
   }
   return;
 }
 // A hinge also moves vertices shared with membrane triangles.
 // Backtrack the same implicit objective, including adjacent membranes
 // and hinges, before committing the bending multiplier.
 const nodes=h.nodes;
 for(let i=0;i<4;i++){
   s.lineStart[i].copy(p[nodes[i]]);
   s.lineDelta[i].copy(g[i]).multiplyScalar(dl*inv[nodes[i]]);
 }
 const before=localImplicitObjective(s,h,nodes,dt);
 if(s.profile)s.profile.bendingLocalSolves=(s.profile.bendingLocalSolves??0)+1;
 let fraction=1,accepted=false;
 while(fraction>Number.EPSILON){
   s.beginTrial?.();
   for(let i=0;i<4;i++){p[nodes[i]].copy(s.lineStart[i]).addScaledVector(s.lineDelta[i],fraction);s.projectTrial?.(p[nodes[i]],s.lineStart[i],nodes[i]);}
   const after=localImplicitObjective(s,h,nodes,dt);
   if(s.profile)s.profile.bendingLineEvaluations=(s.profile.bendingLineEvaluations??0)+1;
   if(Number.isFinite(after)&&after<=before+32*Number.EPSILON*Math.max(Math.abs(before),Math.abs(after))){accepted=true;break;}
   fraction*=.5;
 }
 if(!accepted){for(let i=0;i<4;i++)p[nodes[i]].copy(s.lineStart[i]);return;}
 s.acceptTrial?.();
 h.lambda+=dl*fraction;
}
// A large dt² B / (density pitch⁴) makes sequential hinge and support
// projections converge slowly. Seed the same nonlinear constraints by
// solving their linearization about the last accepted state. Only genuine
// uncapped, zero-slack springs on a vertex are diagonal in this system.
// Off-vertex, slipping, slack and seam constraints stay in the full solve.
export function predictBending(s,dt,links,stiffness){
 const {m,bends,inv}=s,rate=s.r.viscosity/dt;
 if(!links.length||!bends.length||dt*dt*(1+rate)*s.bendingRateSquared<1)return;
 const springs=[];
 for(const link of links){
   const {a,b,h}=link;
   if(a.m!==m||b||h.capacityN!=null||h.slack)continue;
   const j=a.w.indexOf(1);
   if(j>=0)springs.push({i:a.f[j],k:stiffness(h,b)*dt*dt,link});
 }
 if(!springs.length||inv.some(w=>!w))return;
 const n=inv.length,size=n*3;
 const [mass,diag,rhs,x,d,y]=s.predictor??=Array.from({length:6},()=>new Float64Array(size));
 // Retried predictions can change the timestep, loads and spring binding
 // while retaining exactly the same hinge linearization point. Remember
 // the coordinates, never the changing forces or diagonal coefficients.
 const pose=s.predictorPose??=new Float64Array(size);
 let reuse=s.predictorFrame;
 s.predictorFrame=null;
 x.fill(0);
 for(let i=0;i<n;i++){
   const v=m.prev[i],j=3*i;
   if(!reuse||!Object.is(v.x,pose[j])||!Object.is(v.y,pose[j+1])||!Object.is(v.z,pose[j+2])){
     reuse=null;
     pose[j]=v.x;pose[j+1]=v.y;pose[j+2]=v.z;
   }
   mass[i]=1/inv[i];
   s.side.subVectors(m.p[i],m.prev[i]).multiplyScalar(mass[i]).toArray(rhs,3*i);
 }
 for(const {i,k,link} of springs){
   mass[i]+=k;
   const g=s.side.subVectors(link.h.goal,m.prev[i]).multiplyScalar(k);
   rhs[3*i]+=g.x;rhs[3*i+1]+=g.y;rhs[3*i+2]+=g.z;
 }
 for(let i=0;i<n;i++)diag[3*i]=diag[3*i+1]=diag[3*i+2]=mass[i];
 const frame=reuse||{};
 for(const h of bends){
   const w=(h.g??=new Float64Array(12)),idx=(h.idx??=new Array(4));
   if(h.predictorFrame!==frame||idx[0]!==3*h.a||idx[1]!==3*h.b||idx[2]!==3*h.c||idx[3]!==3*h.d){
     const value=angle(h,m.prev,s.hingeGrad);
     if(value===null)return;
     h.predictorAngle=value;h.predictorFrame=frame;
     idx[0]=3*h.a;idx[1]=3*h.b;idx[2]=3*h.c;idx[3]=3*h.d;
     for(let i=0;i<4;i++)s.hingeGrad[i].toArray(w,3*i);
   }
   const theta=h.predictorAngle;
   h.scale=dt*dt*h.k*(1+rate);
   h.impulse=-dt*dt*h.k*wrap(theta-h.rest);
   let k=0;
   for(let j=0;j<4;j++)for(let t=idx[j];t<idx[j]+3;t++){
     const g=w[k++];
     diag[t]+=h.scale*g*g;
     rhs[t]+=h.impulse*g;
   }
 }
 s.predictorFrame=frame;
 // Matrix-free preconditioned CG. Apply Jᵀ K J at four nodes per hinge.
 // No state or multipliers are committed on failure to converge.
 function apply(q,out){
   for(let i=0;i<n;i++)for(let j=3*i;j<3*i+3;j++)out[j]=mass[i]*q[j];
   for(const h of bends){
     const {g,idx}=h;
     let dot=0,k=0;
     for(let j=0;j<4;j++)for(let t=idx[j];t<idx[j]+3;t++)dot+=g[k++]*q[t];
     k=0;dot*=h.scale;
     for(let j=0;j<4;j++)for(let t=idx[j];t<idx[j]+3;t++)out[t]+=g[k++]*dot;
   }
 }
 let error=0;
 for(let i=0;i<size;i++){d[i]=rhs[i]/diag[i];error+=d[i]*rhs[i];}
 const threshold=error*1e-14;
 for(let iteration=0;iteration<size&&error>threshold;iteration++){
   apply(d,y);
   let norm=0;
   for(let i=0;i<size;i++)norm+=d[i]*y[i];
   if(!(norm>0))return;
   const alpha=error/norm;
   let next=0;
   for(let i=0;i<size;i++){
     x[i]+=alpha*d[i];rhs[i]-=alpha*y[i];next+=rhs[i]*rhs[i]/diag[i];
   }
   const beta=next/error;
   for(let i=0;i<size;i++)d[i]=rhs[i]/diag[i]+beta*d[i];
   error=next;
 }
 if(!(error<=threshold&&Number.isFinite(error)))return;
 for(let i=0;i<n;i++)m.p[i].copy(m.prev[i]).add(s.side.fromArray(x,3*i));
 for(const h of bends){
    let dot=0,k=0;
    for(const i of h.idx)for(let j=i;j<i+3;j++)dot+=h.g[k++]*x[j];
    h.lambda=h.impulse-h.scale*dot;
 }
 for(const {i,k,link} of springs)link.lambda=m.p[i].distanceTo(link.h.goal)*k;
 return true;
}

// Actual finite-strain implicit tangent M+h² Jᵀ C J. This positive
// Gauss-Newton metric retains all material modes, their spatial
// coupling, calibrated anisotropy and physical mass. It is a numerical
// contact metric, not a new constitutive law or a penalty spring in cloth.
export function implicitContactMetric(s,dt,{gradient=false,quasistatic=false}={}){
 const {m,r,inv}=s,C=r.membrane,rate=quasistatic?0:r.viscosity/dt,dt2=dt*dt,
   mass=new Float64Array(m.p.length*3),diag=new Float64Array(mass.length),G0=gradient?new Float64Array(mass.length):null,terms=[],e=zeros(),rho={stress:zeros(),diagonal:zeros()};
 for(let i=0;i<inv.length;i++)for(let a=0;a<3;a++){mass[3*i+a]=diag[3*i+a]=inv[i]?1/inv[i]:Infinity;if(G0&&inv[i])G0[3*i+a]=quasistatic?(a===1?9.81*dt2/inv[i]:0):(m.p[i].getComponent(a)-s.predicted[i].getComponent(a))/inv[i];}
 // Each emitted term owns its numeric rows. Reuse the source vectors
 // immediately after copying them, even across a suspended native solve.
 const basis=[triple(),triple(),triple()],hinge=s.hingeGrad.map(g=>[g]);
 function term(nodes,grads,tangent,stress){
   const idx=[],G=[];
   for(let j=0;j<nodes.length;j++)if(inv[nodes[j]])for(let axis=0;axis<3;axis++){
     const k=3*nodes[j]+axis,g=grads[j];
     const row=g.length===1?[g[0].getComponent(axis)]:[g[0].getComponent(axis),g[1].getComponent(axis),g[2].getComponent(axis)];
     idx.push(k);G.push(row);
     if(G0&&stress)for(let u=0;u<stress.length;u++)G0[k]+=row[u]*stress[u];
   }
   if(!idx.length)return;
   for(let j=0;j<idx.length;j++){
     let d=0;for(let u=0;u<tangent.length;u++)for(let v=0;v<tangent.length;v++)d+=G[j][u]*tangent[u][v]*G[j][v];
     diag[idx[j]]+=Math.max(0,d);
   }
   terms.push({idx,G,tangent});
 }
 for(const t of s.tris){
   const r=t.response,C=r.membrane,rate=r.viscosity/dt;
   if(!frame(t,m.p,e))continue;
   responseAt(r,e,t.q,rho,'derivatives');
   for(let j=0;j<3;j++){
     const [a,b,c]=basis[j];
     a.copy(t.U).multiplyScalar(t.u[j]*t.iu);
     b.copy(t.W).multiplyScalar(t.v[j]*t.iv);
     c.copy(t.U).multiplyScalar(t.v[j]).addScaledVector(t.W,t.u[j]);
   }
   term(t.face,basis,C.map((row,u)=>row.map((v,j)=>dt2*t.A*((u===j?rho.diagonal[u]:v)+rate*v))),G0?rho.stress.map((v,u)=>dt2*t.A*(v+rate*C[u].reduce((sum,c,j)=>sum+c*(e[j]-t.start[j]),0))):null);
 }
 for(const h of s.bends){
   const theta=angle(h,m.p,s.hingeGrad);if(theta==null)continue;
   term([h.a,h.b,h.c,h.d],hinge,[[dt2*h.k*(1+rate)]],G0?[dt2*h.k*(wrap(theta-h.rest)+rate*wrap(theta-h.start))]:null);
 }
 return {mass,diag,terms,gradient:G0};
}
export function implicitMaterialObjective(s,dt){
 if(!s.coupled&&!s.simultaneous)throw Error('Coupled material objective required');
 return localImplicitObjective(s,{energyFaces:s.tris,energyHinges:s.bends},s.m.p.map((_,i)=>i),dt);
}
export function implicitContactCompliance(s,dt){
 const {diag}=implicitContactMetric(s,dt);return s.m.p.map((_,i)=>V(1/diag[3*i],1/diag[3*i+1],1/diag[3*i+2]));
}
export function beginShell(s,dt){
 if(!(dt>0&&Number.isFinite(dt)))throw RangeError('Positive finite timestep required');
 s.pass=0;
 if(s.coupled||s.simultaneous)for(let i=0;i<s.m.p.length;i++)s.predicted[i].copy(s.m.p[i]);
 for(const t of s.tris){t.lambda.fill(0);frame(t,s.m.prev,t.start);}
 for(const h of s.bends){h.lambda=0;h.start=angle(h,s.m.prev)??0;}
}
export function solveShell(s,dt,profile){
 s.profile=profile;
 const start=profile&&performance.now();
 if(s.simultaneous){
   assemblyDescent(s,dt,null,profile);
   if(profile)profile.assemblyMs=(profile.assemblyMs??0)+performance.now()-start;
   s.profile=null;s.pass++;return;
 }
 const reverse=s.pass++%2;
 for(let i=0,n=s.tris.length;i<n;i++)membrane(s,s.tris[reverse?n-i-1:i],dt);
 const middle=profile&&performance.now();
 for(let i=0,n=s.bends.length;i<n;i++)bend(s,s.bends[reverse?n-i-1:i],dt);
 if(profile){
   profile.membraneMs+=middle-start;
   profile.bendingMs+=performance.now()-middle;
 }
 s.profile=null;
}
export function endShell(s,dt){
 const {m}=s;
 let i=0,maxStrain=0,last,alpha;
 for(const t of s.tris){
   const r=t.response;
   if(last!==r){
     alpha=r.relaxationFraction?-Math.expm1(-dt/r.relaxationTime):0;
     last=r;
   }
   frame(t,m.p,t.e);
   maxStrain=Math.max(maxStrain,t.e[0],t.e[1]);
   if(alpha)for(let j=0;j<3;j++)m.relaxedStrain[i+j]=t.q[j]+=alpha*(t.e[j]-t.q[j]);
   if(r.tensileSoftening){
     // Internal variables are committed once, never during trial sweeps.
     // Reset only at zero (allow accumulated floating-point roundoff).
     for(let j=0;j<2;j++){
       const e=t.e[j];
       m.relaxedStrain[i+j]=t.q[j]=e<=1e-12?0:Math.max(t.q[j],e);
     }
   }
   i+=3;
 }
 m.tension=maxStrain;
}
export function shellEnergy(s,dt){
 let membraneJ=0,bendingJ=0,kineticJ=0,gravityJ=0;
 for(const t of s.tris){
   frame(t,s.m.p,t.e);membraneJ+=t.A*responseAt(t.response,t.e,t.q,s,'energy').energy;
 }
 for(const h of s.bends)bendingJ+=.5*h.k*wrap((angle(h,s.m.p)??0)-h.rest)**2;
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

// Matrix-free descent of the same implicit energy used by the local
// higher-order solve. Accumulate the full material gradient at shared
// vertices before moving any of them. A diagonal tangent is only the
// preconditioner. Acceptance uses every face, hinge and inertial term.
function assemblyDescent(s,dt,placement=null,profile=null){
 const start=profile&&performance.now();
 const {m,inv,tris,bends}=s,p=m.p;
 const {grad,diagonal,old,all,indices}=s.assembly??={
   grad:p.map(()=>V()),diagonal:new Float64Array(p.length),old:p.map(()=>V()),
   all:{energyFaces:tris,energyHinges:bends},indices:p.map((_,i)=>i)};
 const scale=dt*dt;
 let oldEnergy=0;
 for(let i=0;i<p.length;i++){
   old[i].copy(p[i]);
   const mass=!placement&&inv[i]?1/inv[i]:0;
   grad[i].subVectors(p[i],s.predicted[i]).multiplyScalar(mass);
   diagonal[i]=mass;
   oldEnergy+=.5*mass*p[i].distanceToSquared(s.predicted[i]);
 }
 const startFace=profile&&performance.now();
 for(const t of tris){
   const {U,W,face,response:r,A,e}=t,C=r.membrane;
   if(!frame(t,p,e))throw RangeError('Degenerate placement');
   const {stress,diagonal:d,energy}=responseAt(r,e,t.q,s);
   const rate=placement?0:r.viscosity/dt;
   let viscous=0;
   for(let a=0;a<3;a++){
     let f=0;
     for(let b=0;b<3;b++)f+=C[a][b]*(e[b]-t.start[b]);
     viscous+=(e[a]-t.start[a])*f;
     stress[a]+=rate*f;d[a]+=rate*C[a][a];
   }
   const area=A*scale;
   oldEnergy+=area*(energy+.5*rate*viscous);
   const a=stress[0]*t.iu,b=stress[1]*t.iv,c=stress[2];
   const uu=U.lengthSq(),vv=W.lengthSq(),uv=U.dot(W);
   for(let j=0;j<3;j++){
     const x=t.u[j],y=t.v[j],i=face[j];
     grad[i].addScaledVector(U,area*(a*x+c*y)).addScaledVector(W,area*(b*y+c*x));
     diagonal[i]+=area*(d[0]*x*x+d[1]*y*y+d[2]*(x*x*vv+y*y*uu+2*x*y*uv));
   }
 }
 const startHinge=profile&&performance.now();
 const rate=placement?0:s.r.viscosity/dt;
 for(const h of bends){
   const theta=angle(h,p,s.hingeGrad);
   if(theta===null)throw RangeError('Degenerate hinge');
   const x=wrap(theta-h.rest),y=placement?0:wrap(theta-h.start),k=scale*h.k;
   oldEnergy+=.5*k*(x*x+rate*y*y);
   for(let j=0;j<4;j++){
     const i=h.nodes[j],g=s.hingeGrad[j];
     grad[i].addScaledVector(g,k*(x+rate*y));
     diagonal[i]+=k*(1+rate)*g.lengthSq();
   }
 }
 const startTangent=profile&&performance.now();
 // Transport the two ends of a hem thread together while preparing
 // the initial assembly. During motion the ordinary thread law applies.
 if(placement)for(const [i,j] of placement.pairs){
   grad[i].add(grad[j]);grad[j].copy(grad[i]);
   diagonal[i]+=diagonal[j];diagonal[j]=diagonal[i];
 }
 let slope=0;
 for(let i=0;i<p.length;i++)if(inv[i]){
   slope+=grad[i].lengthSq()/diagonal[i];grad[i].multiplyScalar(-1/diagonal[i]);
 }
 if(!Number.isFinite(slope))throw RangeError('Invalid assembly tangent');
 const search=profile&&performance.now();
 if(profile){
   profile.predictorMs+=startFace-start;
   profile.faceGradientMs+=startHinge-startFace;
   profile.hingeGradientMs+=startTangent-startHinge;
   profile.directionMs+=search-startTangent;
 }
 if(!slope)return false;
 for(let step=.4;step>Number.EPSILON;step*=.5){
   s.beginTrial?.();
   for(let i=0;i<p.length;i++)if(inv[i]){
     const q=p[i].copy(old[i]).addScaledVector(grad[i],step);
     if(placement)q.sub(placement.origin[i]).clampLength(0,placement.radius).add(placement.origin[i]);
     else s.projectTrial?.(q,old[i],i);
   }
   if(profile)profile.lineEvaluations++;
   const cost=localImplicitObjective(s,all,indices,dt,!!placement);
   if(cost<=oldEnergy-step*slope*1e-4){
     s.acceptTrial?.();
     if(profile){profile.lineAccepted++;profile.lineSearchMs+=performance.now()-search;}
     return true;
   }
 }
 if(profile)profile.lineSearchMs+=performance.now()-search;
 for(let i=0;i<p.length;i++)p[i].copy(old[i]);
 return false;
}

// Prepare only a newly cut free shell. This is an optimization of the
// starting loft, not a dynamic step. Its result still needs the full
// body, inter-panel and thickness audits before gravity can be applied.
export function prepareAssembly(s,radius,iterations){
 const {m}=s;
 if(!s.simultaneous||m.stepSeconds||m.p.some((q,i)=>!q.equals(m.prev[i])))
   throw RangeError('Placement requires a new assembly at rest');
 const placement={origin:m.p.map(q=>q.clone()),radius,
   pairs:m.links.map(h=>[h.a.binding.f[0],h.b.binding.f[0]])};
 const energy=()=>{const e=shellEnergy(s,1);return e.membraneJ+e.bendingJ;};
 const before=energy();
 let passes=0;
 for(;passes<iterations;passes++)if(!assemblyDescent(s,1,placement))break;
 for(let i=0;i<m.p.length;i++)m.prev[i].copy(m.p[i]);
 return {before,after:energy(),passes};
}
