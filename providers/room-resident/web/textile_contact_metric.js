// Coupled linearized hard-contact solve. All actual contact witnesses
// participate in a single implicit material metric. Augmented dual
// iterations solve a numerical complementarity problem; the physical
// contact remains unilateral, not an added cloth spring.
export function solveImplicitContactMetric(metrics,rows,sweeps,tolerance=1e-8,trace){
 const started=performance.now();
 const offsets=[],n=metrics.reduce((sum,m)=>{offsets.push(sum);return sum+m.mass.length;},0),
   mass=new Float64Array(n),diag=new Float64Array(n),terms=[];
 for(let j=0;j<metrics.length;j++){
   const m=metrics[j],offset=offsets[j];mass.set(m.mass,offset);diag.set(m.diag,offset);
   for(const t of m.terms)terms.push({...t,idx:t.idx.map(i=>i+offset)});
 }
 const constraints=[];
 for(const row of rows){
   const ids=[],g=[];let effective=0;
   for(const [i,v] of row.gradient)for(let a=0;a<3;a++){
     const k=3*i+a,w=v.getComponent(a);if(!w||!(diag[k]>0)||!Number.isFinite(diag[k]))continue;
     ids.push(k);g.push(w);effective+=w*w/diag[k];
   }
   if(effective>0&&row.depth>0)constraints.push({ids,g,depth:row.depth,rho:1/effective,dual:0,row});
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
 const ptr=new Int32Array(n+1);for(let i=0;i<n;i++)ptr[i+1]=ptr[i]+matrix[i].size;
 const cols=new Int32Array(ptr[n]),values=new Float64Array(ptr[n]);let at=0;
 for(const row of matrix)for(const [i,v] of row){cols[at]=i;values[at++]=v;}
 const dot=(u,v)=>{let q=0;for(let i=0;i<n;i++)q+=u[i]*v[i];return q;};
 function jdot(row,x){let v=0;for(let j=0;j<row.ids.length;j++)v+=row.g[j]*x[row.ids[j]];return v;}
 function apply(x,out){
   for(let i=0;i<n;i++){let value=0;for(let k=ptr[i];k<ptr[i+1];k++)value+=values[k]*x[cols[k]];out[i]=value;}
   for(const row of active){
     const v=row.rho*jdot(row,x);for(let j=0;j<row.ids.length;j++)out[row.ids[j]]+=v*row.g[j];
   }
 }
 let iterations=0,remaining=Infinity;
 for(let sweep=0;sweep<sweeps;sweep++){
   active.length=0;rhs.fill(0);pre.set(diag);
   for(const row of constraints){
     if(row.dual+row.rho*(row.depth-jdot(row,x))<=0)continue;
     active.push(row);const v=row.dual+row.rho*row.depth;
     for(let j=0;j<row.ids.length;j++){const k=row.ids[j],g=row.g[j];rhs[k]+=g*v;pre[k]+=row.rho*g*g;}
   }
   apply(x,Ap);
   for(let k=0;k<n;k++){r[k]=rhs[k]-Ap[k];p[k]=z[k]=r[k]/pre[k];}
   let rz=dot(r,z),target=Math.max(Number.MIN_VALUE,rz*1e-12);
   // n is the dimensional convergence bound for a positive definite
   // system in exact arithmetic, never a garment or contact-count cap.
   for(let iteration=0;iteration<n&&rz>target;iteration++){
     apply(p,Ap);const denom=dot(p,Ap);if(!(denom>0&&Number.isFinite(denom)))break;
     const step=rz/denom;
     for(let k=0;k<n;k++){x[k]+=step*p[k];r[k]-=step*Ap[k];z[k]=r[k]/pre[k];}
     const next=dot(r,z);iterations++;if(!Number.isFinite(next))break;
     const beta=next/rz;for(let k=0;k<n;k++)p[k]=z[k]+beta*p[k];rz=next;
   }
   remaining=0;
   for(const row of constraints){const residual=row.depth-jdot(row,x);remaining=Math.max(remaining,residual);row.dual=Math.max(0,row.dual+row.rho*residual);}
   trace?.({sweep,remaining,iterations,active:active.length,constraints:constraints.length,elapsedMs:performance.now()-started});
   if(remaining<=tolerance)break;
 }
 return {displacement:x,remaining,iterations,duals:constraints.map(r=>({row:r.row,impulse:r.dual})),constraints:constraints.length};
}
