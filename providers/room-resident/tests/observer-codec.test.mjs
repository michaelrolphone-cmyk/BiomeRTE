import {test} from 'node:test';
import assert from 'node:assert/strict';
import {observerSender,readLive} from '../web/observer_rtc.js';

const tick=()=>new Promise(r=>setImmediate(r));
test('declared support followed by an initialization failure retries once, keeps ordering and drops a private view',async t=>{
  const modes=[],packets=[],closed=[];
  class Encoder{
    constructor(options){this.handlers=options;this.encodeQueueSize=0}
    static async isConfigSupported(){return {supported:true}}
    configure(c){
      modes.push(c.hardwareAcceleration);
      if(c.hardwareAcceleration==='no-preference')queueMicrotask(()=>this.handlers.error(Error('busy')));
    }
    encode(frame,{keyFrame}){
      assert.equal(frame.closed,false);
      this.handlers.output({byteLength:6,type:keyFrame?'key':'delta',
        copyTo:a=>a.set([0,0,0,1,keyFrame?101:65,255])});
    }
    close(){closed.push(this)}
  }
  class Frame{
    constructor(){this.closed=false}
    close(){this.closed=true}
  }
  for(const [k,v] of Object.entries({VideoEncoder:Encoder,VideoFrame:Frame})){
    const prev=Object.getOwnPropertyDescriptor(globalThis,k);
    Object.defineProperty(globalThis,k,{value:v,configurable:true});
    t.after(()=>{if(prev)Object.defineProperty(globalThis,k,prev);else delete globalThis[k]});
  }
  const send=observerSender(async(url,p)=>{packets.push(p);return {json:async()=>({accepted:true})}});
  t.after(()=>send.close());
  const canvas={width:720,height:1280},meta={revision:'r',outfit:'a',view:''};
  const demand={id:'first',lens:'room',rtc:{...meta,avc:true,key:'k'}};
  assert.equal(send.push(canvas,demand,meta),false);
  await tick();
  assert.deepEqual(modes,['no-preference','prefer-software']);
  for(let i=0;i<17;i++){send.push(canvas,demand,meta);await tick()}
  assert.equal(packets.length,17);
  for(const [i,packet] of packets.entries()){
    assert.equal(packet.headers['Content-Type'],'video/h264');
    assert.equal(packet.headers['X-Video-Seq'],String(i+1));
    assert.equal(packet.headers['X-Video-Intra'],i%15?'0':'1');
    assert.equal(packet.headers['X-View'],'');
  }
  assert.equal(send.push(canvas,demand,{...meta,view:'sensitive'}),false);
  assert.equal(closed.length,1);
  assert.deepEqual(await send.stats(),[]);
  assert.equal(send.push(canvas,demand,{...meta,outfit:'other'}),false);
  assert.equal(send.push(canvas,{...demand,lens:'eyes'},meta),false);
  assert.equal(packets.length,17);
});
test('fragmented media stream reconstructs records and rejects truncation',async()=>{
  const bytes=Uint8Array.of(0,0,0,6,0,0,0,2,123,125);
  const packets=[];
  const feed=parts=>readLive({async read(){return parts.length?{value:parts.shift()}:{done:true}}},buf=>packets.push(new Uint8Array(buf)));
  await feed([bytes.slice(0,1),bytes.slice(1,6),new Uint8Array([...bytes.slice(6),...bytes])]);
  assert.deepEqual(packets,[bytes,bytes]);
  await assert.rejects(feed([bytes.slice(0,9)]),/Incomplete/);
});

test('a full silent encoder queue does not reduce independent JPEG cadence',async t=>{
  let count=0;let encoder;
  class Encoder{
    static async isConfigSupported(){return {supported:true}}
    constructor(options){encoder=this;this.handlers=options;this.encodeQueueSize=0}
    configure(c){assert.equal(c.hardwareAcceleration,'no-preference')}
    encode(){this.encodeQueueSize++}
    close(){}
  }
  class Frame{close(){}}
  for(const [k,v] of Object.entries({VideoEncoder:Encoder,VideoFrame:Frame})){
    const prev=Object.getOwnPropertyDescriptor(globalThis,k);
    Object.defineProperty(globalThis,k,{value:v,configurable:true});
    t.after(()=>{if(prev)Object.defineProperty(globalThis,k,prev);else delete globalThis[k]});
  }
  const sender=observerSender(async()=>{count++;return {json:async()=>({accepted:count>1})}});
  t.after(()=>sender.close());
  const canvas={width:720,height:1280},meta={revision:'r',outfit:'a',view:''};
  const d={id:'one',lens:'room',rtc:{...meta,avc:true,key:'k'}};
  assert.equal(sender.push(canvas,d,meta),false);await tick();
  for(let i=0;i<6;i++)assert.equal(sender.push(canvas,d,meta),false);
  assert.equal(encoder.encodeQueueSize,3);
  const frame={byteLength:6,type:'key',copyTo:a=>a.set([0,0,0,1,101,1])};
  encoder.handlers.output(frame);await tick();assert.equal(sender.push(canvas,d,meta),false);
  encoder.handlers.output(frame);await tick();assert.equal(sender.push(canvas,d,meta),true);
});
