import assert from 'node:assert/strict';
const port=Number(process.argv[2]),sleep=ms=>new Promise(r=>setTimeout(r,ms));
const pages=await fetch('http://127.0.0.1:'+port+'/json').then(r=>r.json());
const page=pages.find(x=>x.type==='page'&&x.url.startsWith('file:'));assert.ok(page);
const ws=new WebSocket(page.webSocketDebuggerUrl);await new Promise((ok,no)=>{ws.onopen=ok;ws.onerror=no});
const pending=new Map();let seq=0;ws.onmessage=e=>{const v=JSON.parse(e.data),j=pending.get(v.id);if(j){pending.delete(v.id);v.error?j.reject(v.error):j.resolve(v.result)}};
const send=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}))});
async function evaluate(expression){const r=await send('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value}
try{
 await send('Runtime.enable');
 let ready=false;for(let i=0;i<30;i++){const v=await evaluate("({ready:window.fixture?.ready,error:document.documentElement.dataset.error})");if(v.error)throw Error(v.error);if(v.ready){ready=true;break}await sleep(100)}assert.ok(ready);
 for(const width of [320,390,430]){
  await send('Emulation.setDeviceMetricsOverride',{width,height:820,deviceScaleFactor:1,mobile:true});
  await sleep(150);console.log(await evaluate('fixture.check('+width+')'));
 }
 console.log('current selections',await evaluate('fixture.selection()'));
 console.log(await evaluate('fixture.choose()'));
 console.log(await evaluate('fixture.scale()'));
}finally{ws.close()}
