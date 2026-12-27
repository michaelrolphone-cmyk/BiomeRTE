// One physical generator, two execution paths. Native IPC suspends the
// exact current trial and resumes its actual state; no replay, speculative
// frame publication, duplicate contact, or alternate physical solver.
export function runPhysicalSync(steps,solve){
 let r=steps.next();
 while(!r.done){
   let solution;
   try{
     const {matrix,rhs}=r.value;
     solution=solve?.(matrix,rhs)??null;
     if(solution&&typeof solution.then==='function')throw TypeError('Asynchronous contact requires the awaited physical path');
   }catch(error){r=steps.throw(error);continue;}
   r=steps.next(solution);
 }
 return r.value;
}
export async function runPhysicalAsync(steps,solve){
 let r=steps.next();
 while(!r.done){
   let solution;
   try{const {matrix,rhs}=r.value;solution=solve?await solve(matrix,rhs):null;}
   catch(error){r=steps.throw(error);continue;}
   r=steps.next(solution);
 }
 return r.value;
}
