// Incremental exact binary digest for private qualification; no physical values logged.
import {createHash} from 'node:crypto';
import {encodePhysicalValue} from '../web/host_checkpoint.js';
export function hashPhysical(value){
 const h=createHash('sha256'),active=new Set(),bits=Buffer.alloc(8);
 const put=x=>{h.update(x);};
 const tag=x=>{put(x+'\0');};
 function walk(x,depth=0){
   if(x===null){tag('null');return;}
   if(x===undefined){tag('undefined');return;}
   const kind=typeof x;
   if(kind==='number'){if(!Number.isFinite(x))throw new RangeError('qualification nonfinite scalar');tag('number');bits.writeDoubleLE(x);put(bits);return;}
   if(kind==='boolean'){tag(x?'true':'false');return;}
   if(kind==='string'){tag('string');tag(String(Buffer.byteLength(x)));put(x);return;}
   if(kind!=='object')throw new RangeError('qualification unsupported type');
   if(active.has(x))throw new RangeError('qualification cyclic record');
   active.add(x);
   try{
     if(ArrayBuffer.isView(x)){
       const type=x.constructor.name;tag('array-view');tag(type);tag(String(x.length));
       if(type.startsWith('Float')&&!x.every(Number.isFinite))throw new RangeError('qualification nonfinite typed array');
       if(!Number.isInteger(x.length))throw new RangeError('qualification unsupported array view');
       const b=Buffer.from(x.buffer,x.byteOffset,x.byteLength);
       if(new Uint8Array(new Uint16Array([1]).buffer)[0]===1||x.BYTES_PER_ELEMENT===1)put(b);
       else {const c=Buffer.from(b);for(let i=0;i<c.length;i+=x.BYTES_PER_ELEMENT)c.subarray(i,i+x.BYTES_PER_ELEMENT).reverse();put(c);}
     }else if(Array.isArray(x)){tag('array');tag(String(x.length));for(const v of x)walk(v,depth+1);}
     else if(x instanceof Set){tag('set');tag(String(x.size));for(const v of x)walk(v,depth+1);}
     else if(x instanceof Map){tag('map');tag(String(x.size));for(const [k,v] of x){walk(k,depth+1);walk(v,depth+1);}}
     else if(x.isPlane){tag('Plane');walk(x.normal,depth+1);walk(x.constant,depth+1);}
     else if(['Vector2','Vector3','Vector4','Quaternion','Matrix3','Matrix4'].some(k=>x['is'+k])){tag('math');walk(encodePhysicalValue(x),depth+1);}
     else{
       const proto=Object.getPrototypeOf(x);
       if(proto!==Object.prototype&&proto!==null)throw new RangeError('qualification unsupported record');
       tag(proto===null?'null-record':'record');const keys=Object.keys(x);tag(String(keys.length));
       for(const k of keys){walk(k,depth+1);walk(x[k],depth+1);}
     }
   }finally{active.delete(x);}
 }
 walk(value);return h.digest('hex');
}
