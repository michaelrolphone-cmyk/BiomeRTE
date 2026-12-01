// The two relay headers identify the placement that actually answered this call.
export function controllerFence(headers,serviceId){
 const epoch=headers.get('X-Biome-Boot-Epoch'),generation=headers.get('X-Biome-Grant-Generation');
 if(!epoch||!/^[A-Za-z0-9_.:-]{1,256}$/.test(epoch)||!/^[1-9][0-9]{0,15}$/.test(generation??''))return null;
 const number=Number(generation);
 return Number.isSafeInteger(number)?{service_id:serviceId,boot_epoch:epoch,grant_generation:number}:null;
}
export function copyFenceHeaders(source,target,serviceId){
 const fence=controllerFence(source,serviceId);
 if(fence){
  target['X-Biome-Boot-Epoch']=fence.boot_epoch;
  target['X-Biome-Grant-Generation']=String(fence.grant_generation);
 }
}
