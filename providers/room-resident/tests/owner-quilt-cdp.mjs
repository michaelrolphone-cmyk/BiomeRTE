import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
const port=Number(process.argv[2]),url=process.argv[3],sleep=ms=>new Promise(r=>setTimeout(r,ms));
let p;for(let i=0;i<30;i++){
 const pages=await fetch('http://127.0.0.1:'+port+'/json').then(r=>r.json());p=pages.find(x=>x.type==='page'&&x.url.startsWith(url));if(p)break;await sleep(200);
}
if(!p)p=await fetch('http://127.0.0.1:'+port+'/json/new?'+encodeURIComponent(url),{method:'PUT'}).then(r=>r.json());
const ws=new WebSocket(p.webSocketDebuggerUrl);await new Promise((ok,no)=>{ws.onopen=ok;ws.onerror=no});
const jobs=new Map();let seq=0;ws.onmessage=e=>{const v=JSON.parse(e.data),j=jobs.get(v.id);if(j){jobs.delete(v.id);v.error?j.reject(v.error):j.resolve(v.result);}};
const send=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;jobs.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
async function expr(expression){
 const v=await send('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});
 if(v.exceptionDetails)throw Error(JSON.stringify(v.exceptionDetails));return v.result.value;
}
try {
 await send('Runtime.enable');let loaded=false;
 for(let i=0;i<180;i++){let s=await expr("({ready:!!window.fixture?.ready,error:document.documentElement?.dataset.error})").catch(()=>null);if(s?.error)throw Error(s.error);if(s?.ready){loaded=true;break;}await sleep(500);}
 assert.ok(loaded,'fixture did not initialize');
 const outputs=[];
 for(const [kind,uv] of [['mouse',[.81,.61]],['touch',[.73,.39]]]){
   await send('Emulation.setDeviceMetricsOverride',{width:kind==='touch'?390:900,height:kind==='touch'?820:760,deviceScaleFactor:1,mobile:kind==='touch'});
   if(kind==='touch')await send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:1});
   await sleep(300);
   const [x,y]=await expr('fixture.prepare('+JSON.stringify(uv)+')');
   if(kind==='mouse'){
     await send('Input.dispatchMouseEvent',{type:'mouseMoved',x,y,button:'none'});
     await send('Input.dispatchMouseEvent',{type:'mousePressed',x,y,button:'left',buttons:1,clickCount:1});
   }else await send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y,id:1}]});
   await sleep(220);const st=await expr('fixture.start()');assert.ok(st.ok,JSON.stringify(st));
   const [a,b]=st.target;
   if(kind==='mouse')await send('Input.dispatchMouseEvent',{type:'mouseMoved',x:a,y:b,button:'left',buttons:1});
   else await send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:a,y:b,id:1}]});
   await sleep(220);const drag=await expr('fixture.drag()');assert.ok(drag.held&&drag.lift>.08&&drag.changedPixels>100&&!drag.nativeGrip,JSON.stringify(drag));
   if(kind==='mouse')await send('Input.dispatchMouseEvent',{type:'mouseReleased',x:a,y:b,button:'left',buttons:0,clickCount:1});
   else await send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
   await sleep(220);const end=await expr('fixture.end()');
   assert.ok(!end.held&&end.viewerHolding===false&&end.height<drag.lift-.04&&end.paused,JSON.stringify(end));
   outputs.push({kind,uv:st.uv,...drag,end});
 }
 console.log(JSON.stringify({realBrowser:true,results:outputs}));
}finally{ws.close();}
