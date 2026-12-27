// The Mac renderer sends only the local active numerical matrix/RHS to
// its own authenticated host. The portable solver uses the exact same
// matrix and complementarity acceptance when native execution is absent.
export function contactPacket(matrix,rhs){
 const n=matrix.length,batch=Array.isArray(rhs.columns),columns=batch?rhs.columns:[rhs],header=batch?12:8;if(!n||n>0x7fffffff||!columns.length||columns.some(v=>v.length!==n))throw RangeError('Invalid contact matrix size');
 let count=0;
 const rows=matrix.map((row,i)=>[...row].filter(([j,v])=>j<=i&&v!==0).sort((a,b)=>a[0]-b[0]));
 for(const row of rows)count+=row.length;
 const buffer=new ArrayBuffer(header+16*count+8*n*columns.length),data=new DataView(buffer);
 data.setUint32(0,batch?n+0x80000000:n,true);data.setUint32(4,count,true);if(batch)data.setUint32(8,columns.length,true);let at=header;
 for(const [i,row] of rows.entries())for(const [j,v] of row){
   if(!Number.isInteger(j)||j<0||!Number.isFinite(v))throw RangeError('Invalid contact matrix entry');
   data.setInt32(at,i,true);data.setInt32(at+4,j,true);data.setFloat64(at+8,v,true);at+=16;
 }
 for(const rhs of columns)for(const v of rhs){if(!Number.isFinite(v))throw RangeError('Invalid contact right side');data.setFloat64(at,v,true);at+=8;}
 return buffer;
}
export function contactReceipt(buffer,n,columns=0){
 const data=new DataView(buffer);if(data.byteLength<48||data.getUint32(0,true)!==n||data.getUint32(12,true)!==columns)throw Error('Invalid native sparse contact receipt');
 const status=data.getInt32(4,true),reused=data.getUint32(8,true);
 const receipt={status,reused:!!reused,setupMs:data.getFloat64(16,true),factorMs:data.getFloat64(24,true),solveMs:data.getFloat64(32,true),relativeResidual:data.getFloat64(40,true)};
 if(reused>1||status>0||data.byteLength!==(status===0?48+8*n*(columns||1):48))throw Error('Invalid native sparse contact receipt');
 if(status!==0){const error=new Error('Native sparse matrix factorization failed: '+status);error.receipt=receipt;throw error;}
 if(!Number.isFinite(receipt.relativeResidual))throw Error('Nonfinite native sparse contact residual');
 const solution=new Float64Array(n*(columns||1));
 for(let i=0;i<solution.length;i++){solution[i]=data.getFloat64(48+8*i,true);if(!Number.isFinite(solution[i]))throw Error('Nonfinite native sparse contact solution');}
 return {solution,receipt,...(columns?{columns:Array.from({length:columns},(_,i)=>solution.subarray(i*n,(i+1)*n))}:{})};
}
export function nativeContactSolver(request,observe){
 return async (matrix,rhs)=>{
   const start=performance.now(),packet=contactPacket(matrix,rhs),packed=performance.now();let response;
   try{response=await request(packet);}
   catch(e){return null;} // transport absence: the same portable solve remains available
   if(response.status===503||response.status===404)return null;
   if(!response.ok)throw Error('Native sparse contact request failed: '+response.status);
   const buffer=await response.arrayBuffer(),received=performance.now(),result=contactReceipt(buffer,matrix.length,rhs.columns?.length??0);
   observe?.({...result.receipt,bytes:packet.byteLength,rhsColumns:rhs.columns?.length??1,packingMs:packed-start,roundtripMs:received-packed,unpackingMs:performance.now()-received,totalMs:performance.now()-start});
   return result;
 };
}
