import {mountGallery,mediaRequestId} from './gallery.js';
const id='a'.repeat(32),original='b'.repeat(32),jobid='c'.repeat(32),requests=[];
const item={id,kind:'photo',variant:'photorealistic',sourceCaptureId:original,lens:'front',status:'ready',created:10,frames:1,fps:24,width:576,height:1024,variants:{raw:false,rendered:false,result:true},transformJobs:[],transformOptions:[],checkpointOptions:[]};
const provenance={schema:1,resultId:id,sourceCaptureId:original,sourceVariant:'raw',status:'recovered',stages:[{label:'Image inference',model:'Z-Image Turbo',baseRevision:'e'.repeat(40),configuredSteps:9,actualSteps:5,stepScope:'per image',width:576,height:1024,adapters:[{kind:'trained',name:'Original LoRA V2',order:1,trainingModelVersion:2,checkpointStep:108,weight:0.5,sha256:'f'.repeat(64)},{kind:'imported',name:'Exact imported variant',order:2,weight:0,revision:'b'.repeat(40),sha256:'a'.repeat(64)}],adapterOrderEvidence:'Actual ordered worker layer receipt',prompt:'<img src=bad onerror=alert(1)> original prompt'}]};
item.inferenceProvenance=provenance;
const source={...item,id:original,sourceCaptureId:null,variant:'view-capture',variants:{raw:true,rendered:true,result:false}};
delete source.inferenceProvenance;let fail=true;let actualClicks=0;
const get=id=>document.getElementById(id);
const blob=()=>new Blob([Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lJ8AAAAASUVORK5CYII='),c=>c.charCodeAt(0))],{type:'image/jpeg'});
async function api(path,opts={}){
 requests.push({path,opts});
 if(path==='/api/roll?work=1')return {json:async()=>({items:[item,source],transforms:[],training:[]})};
 if(path==='/api/roll/'+id)return {json:async()=>structuredClone(item)};
 if(path==='/api/roll/'+original)return {json:async()=>structuredClone(source)};
 if(path==='/api/lora/settings')return {json:async()=>({defaultModel:'base',adapterStack:[],defaultModelOptions:[{value:'base',label:'Base'}]})};
 if(path==='/api/lora')return {json:async()=>[]};
 if(path.endsWith('/transform-rent')){
  if(fail){fail=false;throw Error('HTTP 409 fixture')}
  const body=JSON.parse(opts.body),j=source.transformJobs[0];j.executionBackend='rented';j.status='queued';j.ownerBackendChoicePending=false;
  return {json:async()=>({id:body.jobId,stage:'Accepted'})};
 }
 if(path.endsWith('/transform')){
  const body=JSON.parse(opts.body);
  return {json:async()=>({id:body.requestId,stage:'Accepted direct'})};
 }
 return {blob:async()=>blob()};
}
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const assert=(x,m)=>{if(!x)throw Error(m)};
try{
 const gallery=mountGallery(api);await gallery.setActive(true);gallery.open(id);await wait(150);
 const provenancePanel=get('media-inference-provenance');
 assert(!provenancePanel.hidden,'opened result provenance visible');
 assert(provenancePanel.querySelectorAll('ol.provenance-layers li').length===2,'exact ordered applied layers');
 assert(provenancePanel.textContent.includes('Original LoRA V2')&&provenancePanel.textContent.includes('108')&&provenancePanel.textContent.includes('Unknown (not recorded)')&&provenancePanel.textContent.includes('5 per image')&&provenancePanel.textContent.includes('f'.repeat(64)),'actual revision/steps/hash/unknown');
 assert([...provenancePanel.querySelectorAll('dd')].some(e=>e.textContent==='0'),'zero weight retained');
 assert(!provenancePanel.querySelector('img')&&provenancePanel.textContent.includes('<img src=bad onerror=alert(1)>'),'prompt shown as plain text');
 assert(!get('media-photo-inference').hidden,'photo backend visible on real result');
 assert(get('media-photo-source').value===id+':result','explicit result source');
 assert([...get('media-photo-source').options].some(x=>x.value===original+':rendered'),'original selectable');
 get('media-photo-backend').value='rented-cuda';get('media-photo-backend').dispatchEvent(new Event('change',{bubbles:true}));
 get('media-transform').addEventListener('click',()=>actualClicks++);
 get('media-transform').click();await wait(150);
 let body=JSON.parse(requests.find(x=>x.path.endsWith('/transform')).opts.body);
 assert(body.variant==='result'&&body.photoBackend==='rented-cuda','real DOM direct result request');
 assert(actualClicks===1,'actual click delivered');
 source.transformJobs=[{id:jobid,sourceVariant:'rendered',status:'waiting',stage:'Waiting for choice',ownerBackendChoicePending:true}];
 gallery.open(original);await wait(150);
 assert(provenancePanel.hidden&&!provenancePanel.textContent,'original does not inherit result provenance');
 assert(!get('media-transform-rent').hidden,'waiting action visible');
 get('media-transform-rent').click();await wait(150);
 assert(get('media-transform-status').textContent.includes('HTTP 409 fixture'),'failure shown');
 await wait(2700);
 assert(get('media-transform-status').textContent.includes('HTTP 409 fixture'),'failure persists across actual poll');
 get('media-transform-rent').click();await wait(150);
 const retries=requests.filter(x=>x.path.endsWith('/transform-rent')).map(x=>JSON.parse(x.opts.body));
 assert(retries.length===2&&retries[0].requestId===retries[1].requestId,'stable retry request');
 assert(!get('media-transform-rent').hidden===false,'accepted action hidden');
 assert(/^[a-f0-9]{32}$/.test(mediaRequestId()),'secure-random identifier');
 get('test-result').textContent='PASS actual Chromium DOM: exact opened-result provenance, zero weight, safe text, direct result, original selectable, click, retry same receipt, persistent error; secure='+isSecureContext+', randomUUID='+typeof crypto.randomUUID;
}catch(e){get('test-result').textContent='FAIL '+e.stack}
