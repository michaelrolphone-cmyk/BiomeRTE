// The Mac renderer sends only the local active numerical matrix/RHS to
// its own authenticated host. The portable solver uses the exact same
// matrix and complementarity acceptance when native execution is absent.
export function contactPacket(matrix,rhs){
 const n=matrix.length;if(!n||rhs.length!==n)throw RangeError('Invalid contact matrix size');
 let count=0;
 const rows=matrix.map((row,i)=>[...row].filter(([j,v])=>j<=i&&v!==0).sort((a,b)=>a[0]-b[0]));
 for(const row of rows)count+=row.length;
 const buffer=new ArrayBuffer(8+16*count+8*n),data=new DataView(buffer);
 data.setUint32(0,n,true);data.setUint32(4,count,true);let at=8;
 for(const [i,row] of rows.entries())for(const [j,v] of row){
   if(!Number.isInteger(j)||j<0||!Number.isFinite(v))throw RangeError('Invalid contact matrix entry');
   data.setInt32(at,i,true);data.setInt32(at+4,j,true);data.setFloat64(at+8,v,true);at+=16;
 }
 for(const v of rhs){if(!Number.isFinite(v))throw RangeError('Invalid contact right side');data.setFloat64(at,v,true);at+=8;}
 return buffer;
}
export function contactReceipt(buffer,n){
 const data=new DataView(buffer);if(data.byteLength<48||data.getUint32(0,true)!==n||data.getUint32(12,true)!==0)throw Error('Invalid native sparse contact receipt');
 const status=data.getInt32(4,true),reused=data.getUint32(8,true);
 const receipt={status,reused:!!reused,setupMs:data.getFloat64(16,true),factorMs:data.getFloat64(24,true),solveMs:data.getFloat64(32,true),relativeResidual:data.getFloat64(40,true)};
 if(reused>1||status>0||data.byteLength!==(status===0?48+8*n:48))throw Error('Invalid native sparse contact receipt');
 if(status!==0){const error=new Error('Native sparse matrix factorization failed: '+status);error.receipt=receipt;throw error;}
 if(!Number.isFinite(receipt.relativeResidual))throw Error('Nonfinite native sparse contact residual');
 const solution=new Float64Array(n);
 for(let i=0;i<n;i++){solution[i]=data.getFloat64(48+8*i,true);if(!Number.isFinite(solution[i]))throw Error('Nonfinite native sparse contact solution');}
 return {solution,receipt};
}
export function nativeContactSolver(request,observe){
 return async (matrix,rhs)=>{
   const start=performance.now(),packet=contactPacket(matrix,rhs),packed=performance.now();let response;
   try{response=await request(packet);}
   catch(e){return null;} // transport absence: the same portable solve remains available
   if(response.status===503||response.status===404)return null;
   if(!response.ok)throw Error('Native sparse contact request failed: '+response.status);
   const buffer=await response.arrayBuffer(),received=performance.now(),result=contactReceipt(buffer,matrix.length);
   observe?.({...result.receipt,bytes:packet.byteLength,packingMs:packed-start,roundtripMs:received-packed,unpackingMs:performance.now()-received,totalMs:performance.now()-start});
   return result;
 };
}
