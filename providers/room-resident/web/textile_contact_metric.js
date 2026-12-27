// Coupled linearized hard-contact solve. All actual contact witnesses
// participate in a single implicit material metric. Augmented dual
// iterations solve a numerical complementarity problem; the physical
// contact remains unilateral, not an added cloth spring.
export function* implicitContactMetricSteps(metrics,rows,sweeps,tolerance=1e-8,trace,{batch=false,stagnationCheck=false}={}){
 const started=performance.now();
 const offsets=[],n=metrics.reduce((sum,m)=>{offsets.push(sum);return sum+m.mass.length;},0),
   mass=new Float64Array(n),diag=new Float64Array(n),linear=new Float64Array(n),terms=[];
 for(let j=0;j<metrics.length;j++){
   const m=metrics[j],offset=offsets[j];mass.set(m.mass,offset);diag.set(m.diag,offset);if(m.gradient)linear.set(m.gradient,offset);
   for(const t of m.terms)terms.push({...t,idx:t.idx.map(i=>i+offset)});
 }
 const constraints=[];
 for(const row of rows){
   const ids=[],g=[];let effective=0;
   for(const [i,v] of row.gradient)for(let a=0;a<3;a++){
     const k=3*i+a,w=v.getComponent(a);if(!w||!(diag[k]>0)||!Number.isFinite(diag[k]))continue;
     ids.push(k);g.push(w);effective+=w*w/diag[k];
   }
   if(effective>0&&Number.isFinite(row.depth))constraints.push({ids,g,depth:row.depth,rho:1/effective,dual:0,row});
 }
 const x=new Float64Array(n),rhs=new Float64Array(n),r=new Float64Array(n),p=new Float64Array(n),z=new Float64Array(n),Ap=new Float64Array(n),pre=new Float64Array(n),active=[];
 // Assemble the same symmetric tangent once in sparse rows. Repeated
 // Krylov products then use contiguous numerical arrays rather than
 // re-evaluating the same per-element Jᵀ C J.
 const matrix=Array.from({length:n},(_,i)=>new Map([[i,Number.isFinite(mass[i])?mass[i]:1]])),temp=[0,0,0];
 for(const t of terms){
   const dim=t.tangent.length;
   for(let j=0;j<t.idx.length;j++){
     for(let u=0;u<dim;u++){temp[u]=0;for(let v=0;v<dim;v++)temp[u]+=t.tangent[u][v]*t.G[j][v];}
     for(let k=0;k<t.idx.length;k++){
       let value=0;for(let u=0;u<dim;u++)value+=t.G[k][u]*temp[u];
       const i=t.idx[k],col=t.idx[j],row=matrix[i];row.set(col,(row.get(col)??0)+value);
     }
   }
 }
 if(batch&&constraints.length){
   const columns=[linear.map(x=>-x),...constraints.map(row=>{
     const v=new Float64Array(n);for(let j=0;j<row.ids.length;j++)v[row.ids[j]]+=row.g[j];return v;
   })];
   const response=yield {matrix,rhs:{columns}};
   if(response?.columns){
     const result=schurContactSolution(constraints,response.columns,sweeps,tolerance);
     trace?.({phase:"schur",constraints:constraints.length,rhsColumns:columns.length,iterations:result?.iterations,remaining:result?.remaining,accepted:!!result?.accepted,elapsedMs:performance.now()-started});
     if(result?.accepted)return result;
   }
   // If Schur complement conditioning or the optional native transport
   // cannot certify the same inequality solution, use the existing
   // augmented-Lagrangian objective and acceptance. Never relax contact.
 }
 const ptr=new Int32Array(n+1);for(let i=0;i<n;i++)ptr[i+1]=ptr[i]+matrix[i].size;
 const cols=new Int32Array(ptr[n]),values=new Float64Array(ptr[n]);let at=0;
 for(const row of matrix)for(const [i,v] of row){cols[at]=i;values[at++]=v;}
 const dot=(u,v)=>{let q=0;for(let i=0;i<n;i++)q+=u[i]*v[i];return q;};
 function jdot(row,x){let v=0;for(let j=0;j<row.ids.length;j++)v+=row.g[j]*x[row.ids[j]];return v;}
 function baseApply(x,out){for(let i=0;i<n;i++){let value=0;for(let k=ptr[i];k<ptr[i+1];k++)value+=values[k]*x[cols[k]];out[i]=value;}}
 function apply(x,out){
   baseApply(x,out);
   for(const row of active){
     const v=row.rho*jdot(row,x);for(let j=0;j<row.ids.length;j++)out[row.ids[j]]+=v*row.g[j];
   }
 }
 // Incomplete Cholesky of the actual sparse active tangent. Its
 // numerical diagonal shift, if needed, affects only the preconditioner;
 // the Krylov product and objective always use the unchanged matrix.
 function activeMatrix(){
   const A=matrix.map(row=>new Map(row));
   for(const row of active)for(let j=0;j<row.ids.length;j++)for(let k=0;k<row.ids.length;k++){
     const i=row.ids[j],col=row.ids[k],a=A[i];a.set(col,(a.get(col)??0)+row.rho*row.g[j]*row.g[k]);
   }
   return A;
 }
 function factor(A){
   const L=A.map(()=>new Map()),pivot=new Float64Array(n),reverse=A.map(()=>[]);
   for(let i=0;i<n;i++){
     const row=L[i],keys=[...A[i].keys()].filter(j=>j<i).sort((a,b)=>a-b);
     let square=0;
     for(const j of keys){
       let value=A[i].get(j);
       const other=L[j];for(const [k,v] of row){if(k>=j)break;value-=v*(other.get(k)??0);}
       const q=value/pivot[j];row.set(j,q);reverse[j].push([i,q]);square+=q*q;
     }
     const d=A[i].get(i);pivot[i]=Math.sqrt(Math.max(d-square,Math.sqrt(Number.EPSILON)*d,Number.MIN_VALUE));
     if(!Number.isFinite(pivot[i]))return null;
   }
   return {L,pivot,reverse};
 }
 function precondition(r,z,F){
   if(!F){for(let i=0;i<n;i++)z[i]=r[i]/pre[i];return;}
   const {L,pivot,reverse}=F;
   for(let i=0;i<n;i++){let q=r[i];for(const [j,v] of L[i])q-=v*z[j];z[i]=q/pivot[i];}
   for(let i=n-1;i>=0;i--){let q=z[i];for(const [j,v] of reverse[i])q-=v*z[j];z[i]=q/pivot[i];}
 }
 const startX=new Float64Array(n),direction=new Float64Array(n),Kx=new Float64Array(n),Kd=new Float64Array(n);
 // Fixed-dual primal merit. If the exact computed objective no longer
 // improves at its own numerical precision, repeating the same
 // complementarity tangent cannot generate useful physical progress.
 // The outer dual/actual residual checks remain unchanged.
 function primalMerit(y){
   baseApply(y,Kx);let value=.5*dot(y,Kx)+dot(y,linear);
   for(const row of constraints){const penalty=Math.max(0,row.dual+row.rho*(row.depth-jdot(row,y)));value+=.5*penalty*penalty/row.rho;}
   return value;
 }

 // Exact scalar complementarity-merit line search. Unlike accepting an
 // unconstrained active-set extrapolation, this includes every row
 // which becomes active along the proposed Newton correction.
 function meritStep(){
   for(let i=0;i<n;i++)direction[i]=x[i]-startX[i];
   baseApply(startX,Kx);baseApply(direction,Kd);
   const firstDerivative=dot(direction,Kx)+dot(direction,linear),curvature=dot(direction,Kd);
   const witnesses=constraints.map(row=>({row,at:row.dual+row.rho*(row.depth-jdot(row,startX)),travel:jdot(row,direction)}));
   const derivative=t=>{
     let d=firstDerivative+t*curvature;
     for(const q of witnesses)d-=q.travel*Math.max(0,q.at-t*q.row.rho*q.travel);
     return d;
   };
   if(!(derivative(0)<0)){x.set(startX);return 0;}
   let step=1;
   if(derivative(1)>0){
     let lo=0,hi=1;
     while(hi-lo>Math.sqrt(Number.EPSILON)){const mid=(lo+hi)*.5;if(derivative(mid)>0)hi=mid;else lo=mid;}
     step=(lo+hi)*.5;
   }
   for(let i=0;i<n;i++)x[i]=startX[i]+step*direction[i];
   return step;
 }
 // Base coefficients, gradients and constraint identities are fixed only
 // inside this invocation. Dual changes affect RHS. Penalty or membership
 // changes also alter A and invalidate both cached objects. The solver
 // callback receives a read-only matrix and a private RHS, as for Schur.
 let priorRows,penalties,A,portable;
 const assemblyMs=trace&&performance.now()-started;
 let iterations=0,remaining=Infinity;
 for(let sweep=0;sweep<sweeps;sweep++){
   // Solve the fixed-dual convex primal objective across changes of
   // contact active set. Stop only when the proposed metric correction
   // has converged or no positive merit descent remains.
   let previousStep=Infinity;
   for(;;){
     const selecting=trace&&performance.now();
     active.length=0;for(let i=0;i<n;i++)rhs[i]=-linear[i];pre.set(diag);startX.set(x);
     for(const row of constraints){
       if(row.dual+row.rho*(row.depth-jdot(row,x))<=0)continue;
       active.push(row);const v=row.dual+row.rho*row.depth;
       for(let j=0;j<row.ids.length;j++){const k=row.ids[j],g=row.g[j];rhs[k]+=g*v;pre[k]+=row.rho*g*g;}
     }
     const selected=trace&&performance.now();
     const reused=priorRows?.length===active.length&&active.every((r,i)=>r===priorRows[i]&&r.rho===penalties[i]);
     if(!reused){
       A=activeMatrix();priorRows=active.slice();penalties=active.map(r=>r.rho);portable=undefined;
     }
     const assembled=trace&&performance.now();
     // The native and portable paths consume the same active matrix.
     // Yielding only this numerical solve allows the authoritative
     // renderer to await host IPC without duplicating the integrator.
     const candidate=yield {matrix:A,rhs:rhs.slice()};
     const received=trace&&performance.now(),factorReused=!candidate&&portable!==undefined;
     if(!candidate&&!factorReused)portable=factor(A);
     const F=candidate?{direct:candidate.solution??candidate}:portable;
     const factored=trace&&performance.now();
     let rz=0;
     if(F?.direct){
       if(F.direct.length!==n||F.direct.some(v=>!Number.isFinite(v)))throw RangeError('Invalid direct contact solution');
       x.set(F.direct);iterations++;
     }else{
     apply(x,Ap);
     for(let k=0;k<n;k++)r[k]=rhs[k]-Ap[k];
     precondition(r,z,F);p.set(z);
     rz=dot(r,z);const target=Math.max(Number.MIN_VALUE,rz*1e-12);
     if(!(rz>Number.EPSILON*Number.EPSILON))break;
     for(let iteration=0;iteration<n&&rz>target;iteration++){
       apply(p,Ap);const denom=dot(p,Ap);if(!(denom>0&&Number.isFinite(denom)))break;
       const step=rz/denom;
       for(let k=0;k<n;k++){x[k]+=step*p[k];r[k]-=step*Ap[k];}
       precondition(r,z,F);
       const next=dot(r,z);iterations++;if(!Number.isFinite(next))break;
       const beta=next/rz;for(let k=0;k<n;k++)p[k]=z[k]+beta*p[k];rz=next;
     }
     }
     const solved=trace&&performance.now();
     const beforeMerit=stagnationCheck?primalMerit(startX):0,step=meritStep(),moved=Math.sqrt(dot(direction,direction))*step,afterMerit=stagnationCheck?primalMerit(x):0;
     trace?.({phase:"primal",sweep,reused,factorReused,assemblyMs,
       activeSetMs:selected-selecting,activeAssemblyMs:assembled-selected,dispatchMs:received-assembled,
       factorMs:factored-received,solveMs:solved-factored,lineSearchMs:performance.now()-solved,
       active:active.length,iterations,preconditioner:!!F,step,moved,residual:rz,elapsedMs:performance.now()-started});
     const meritResolution=64*Number.EPSILON*Math.max(Number.MIN_VALUE,Math.abs(beforeMerit),Math.abs(afterMerit));
     if(!(moved>tolerance)||moved>=previousStep&&step<=Math.sqrt(Number.EPSILON)||stagnationCheck&&!(beforeMerit-afterMerit>meritResolution))break;
     previousStep=moved;
   }
   const priorRemaining=remaining;remaining=0;
   for(const row of constraints){const residual=row.depth-jdot(row,x);remaining=Math.max(remaining,residual);row.dual=Math.max(0,row.dual+row.rho*residual);}
   // The augmented penalty is numerical, not a contact material
   // stiffness. Increase it only when actual constraint residual
   // reduction is inadequate; the hard inequality is unchanged.
   if(remaining>tolerance&&remaining>.5*priorRemaining)for(const row of constraints)if(row.depth-jdot(row,x)>tolerance)row.rho*=2;
   trace?.({sweep,remaining,iterations,active:active.length,constraints:constraints.length,elapsedMs:performance.now()-started});
   if(remaining<=tolerance)break;
 }
 return {displacement:x,remaining,iterations,duals:constraints.map(r=>({row:r.row,impulse:r.dual})),constraints:constraints.length};
}


export function solveImplicitContactMetric(metrics,rows,sweeps,tolerance=1e-8,trace,probe){
 const steps=implicitContactMetricSteps(metrics,rows,sweeps,tolerance,trace);
 let r=steps.next();
 while(!r.done){const {matrix,rhs}=r.value;r=steps.next(probe?.(matrix,rhs)??null);}
 return r.value;
}
export async function solveImplicitContactMetricAsync(metrics,rows,sweeps,tolerance=1e-8,trace,native){
 const steps=implicitContactMetricSteps(metrics,rows,sweeps,tolerance,trace);
 let r=steps.next();
 while(!r.done){const {matrix,rhs}=r.value;r=steps.next(native?await native(matrix,rhs):null);}
 return r.value;
}


// K x + g - J^T lambda = 0, J x >= d, lambda >= 0.
// Columns are the exact native solves K^-1[-g, J^T]. This dual solve
// changes only numerical execution, not the hard unilateral constraint.
export function schurContactSolution(constraints,columns,sweeps,tolerance){
 const n=columns[0]?.length,k=constraints.length;
 if(!n||columns.length!==k+1||columns.some(c=>c.length!==n||c.some(v=>!Number.isFinite(v))))return null;
 const dot=(row,x)=>row.ids.reduce((a,id,i)=>a+row.g[i]*x[id],0);
 const S=constraints.map(row=>Float64Array.from(columns.slice(1),c=>dot(row,c)));
 const q=Float64Array.from(constraints,row=>row.depth-dot(row,columns[0])),gap=q.slice(),lambda=new Float64Array(k);
 if(S.some((row,i)=>!(row[i]>0)||row.some(v=>!Number.isFinite(v))))return null;
 let iterations=0,remaining=Infinity,previous=Infinity;
 // Cyclic exact minimization along each nonnegative dual coordinate.
 // Every update decreases the convex dual objective; the numerical
 // effort budget only selects fallback, never acceptance of residual.
 const budget=sweeps*Math.max(1,k);
 for(let pass=0;pass<budget;pass++){
   let changed=false;
   for(let i=0;i<k;i++){
     const next=Math.max(0,lambda[i]+gap[i]/S[i][i]),delta=next-lambda[i];
     if(!Number.isFinite(next))return null;
     if(!delta)continue;
     lambda[i]=next;changed=true;
     for(let j=0;j<k;j++)gap[j]-=delta*S[j][i];
   }
   iterations++;
   // Recompute the actual dual gradient to avoid accumulating updates
   // near redundant contact features.
   remaining=0;
   for(let i=0;i<k;i++){
     let g=q[i];for(let j=0;j<k;j++)g-=S[i][j]*lambda[j];gap[i]=g;
     remaining=Math.max(remaining,lambda[i]>0?Math.abs(g):Math.max(0,g));
   }
   if(!Number.isFinite(remaining))return null;
   if(remaining<=tolerance)break;
   if(!changed||remaining===previous)break;
   previous=remaining;
 }
 const x=columns[0].slice();
 for(let j=0;j<k;j++)if(lambda[j])for(let i=0;i<n;i++)x[i]+=columns[j+1][i]*lambda[j];
 let primal=0,complementarity=0;
 for(let i=0;i<k;i++){
   const r=constraints[i].depth-dot(constraints[i],x);
   primal=Math.max(primal,r);if(lambda[i]>0)complementarity=Math.max(complementarity,Math.abs(r));
 }
 if(x.some(v=>!Number.isFinite(v)))return null;
 remaining=Math.max(remaining,primal,complementarity);
 return {accepted:remaining<=tolerance,displacement:x,remaining,iterations,duals:constraints.map((r,i)=>({row:r.row,impulse:lambda[i]})),constraints:k};
}
