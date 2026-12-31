// WebRTC carries only screen-free observer frames. The existing owner stream
// still owns the camera, authorizes the current image and handles picking.
// With no ICE route (or no WebRTC support) the normal JPEG path keeps running.
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const now = () => performance.now();
const nonce = () => Array.from(crypto.getRandomValues(new Uint8Array(16)),
  b => b.toString(16).padStart(2, '0')).join('');

async function signal(api, params) {
  const result = await api('/api/observer', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify(params), signal: AbortSignal.timeout?.(4500)
  });
  return result.json();
}

async function localSDP(pc, description) {
  await pc.setLocalDescription(description);
  // Batch candidates into the authenticated request. Network transitions
  // create a new session instead of mixing candidates from different peers.
  if (pc.iceGatheringState !== 'complete') await new Promise(resolve => {
    const done = () => {
      clearTimeout(timer);
      pc.removeEventListener('icegatheringstatechange', check);
      resolve();
    };
    const check = () => {if (pc.iceGatheringState === 'complete') done()};
    const timer = setTimeout(done, 2500);
    pc.addEventListener('icegatheringstatechange', check);
    check();
  });
  if (pc.signalingState === 'closed' || !pc.localDescription?.sdp.includes('a=candidate:')) {
    throw Error('No media route');
  }
  return pc.localDescription.sdp;
}

function preferHardwareCodec(transceiver, capabilities) {
  // On the Mac, Chrome can use VideoToolbox for H.264. Keep the remaining
  // codecs as fallbacks and report the implementation actually selected.
  if (!transceiver.setCodecPreferences || !capabilities?.codecs) return;
  const h264 = codec => codec.mimeType.toLowerCase() === 'video/h264';
  const {codecs} = capabilities;
  if (!codecs.some(h264)) return;
  try {
    transceiver.setCodecPreferences([...codecs.filter(h264), ...codecs.filter(c => !h264(c))]);
  } catch {} // Browser default preferences are still valid.
}

function videoSource(failed) {
  // Never capture the renderer canvas directly. It may later hold a shutter,
  // an Android texture, or another viewer's pixels. Backpressure drops a
  // superseded display frame without ever delaying the authoritative solver.
  if (typeof MediaStreamTrackGenerator === 'function' && typeof VideoFrame === 'function') {
    try {
      const track = new MediaStreamTrackGenerator({kind:'video'});
      const writer = track.writable.getWriter();
      let busy = false;
      return {
        track,
        send(canvas) {
          if (busy) return;
          const frame = new VideoFrame(canvas, {timestamp:Math.round(now()*1000), alpha:'discard'});
          busy = true;
          writer.write(frame).catch(failed).finally(() => {frame.close();busy=false});
        },
        stop() {track.stop();writer.close().catch(() => {})}
      };
    } catch {} // Some browsers expose the constructor only in workers.
  }
  const copy = document.createElement('canvas');
  const ctx = copy.getContext('2d', {alpha:false});
  const [track] = copy.captureStream(0).getVideoTracks();
  if (!track?.requestFrame) {track?.stop();throw Error('No manual canvas capture')}
  return {
    track,
    send(canvas) {
      if (copy.width !== canvas.width || copy.height !== canvas.height) {
        copy.width = canvas.width;
        copy.height = canvas.height;
      }
      ctx.drawImage(canvas, 0, 0);
      track.requestFrame();
    },
    stop() {track.stop();copy.width=copy.height=1}
  };
}

export async function readLive(reader,receive,maxSize=1504104){
  let buf=new Uint8Array(0);
  for(;;){
    const {value,done}=await reader.read();
    if(done){if(buf.length)throw Error('Incomplete stream');return}
    const b=new Uint8Array(buf.length+value.length);
    b.set(buf);b.set(value,buf.length);let pos=0;
    while(b.length-pos>=4){
      const size=new DataView(b.buffer,pos).getUint32(0)+4;
      if(size<10||size>maxSize)throw Error('Live size');
      if(b.length-pos<size)break;
      receive(b.buffer.slice(pos,pos+size));pos+=size;
    }
    buf=b.slice(pos);
  }
}
// Annex B permits every keyframe to include its own parameter sets. Use a
// hardware encoder for the authenticated stream when the device offers one.
// The JPEG and WebRTC paths remain available during setup and interruptions.
const codec='avc1.640028';
// Only the loopback renderer can submit RGBA. Keep one upload and one
// pending image, replacing the pending image when a newer sample arrives.
function nativeSource(api,peer,rtc,failed){
  let pending,stopped=false,busy=false;
  const stats={codec:'video/H264',path:'VideoToolbox',framesEncoded:0,submitted:0,skipped:0};
  const headers={'Content-Type':'application/x-room-rgba','X-Observer':peer.id,'X-Video-Key':rtc.key,
    'X-View':'','X-Room-Revision':rtc.revision,'X-Observer-Outfit':rtc.outfit};
  let storage;
  async function drain(){
    if(busy)return;
    busy=true;
    try{
      while(!stopped&&pending){
        const frame=pending;pending=null;
        const width=frame.displayWidth,height=frame.displayHeight;
        try{
          if(storage?.byteLength!==width*height*4)storage=new Uint8Array(width*height*4);
          await frame.copyTo(storage,{format:'RGBA'});
        }finally{frame.close()}
        if(stopped)return;
        const response=await api('/api/observer',{method:'PUT',body:storage,signal:AbortSignal.timeout?.(2000),
          headers:{...headers,'X-Video-Width':String(width),'X-Video-Height':String(height)}});
        stats.submitted++;stats.frameWidth=width;stats.frameHeight=height;
        stats.framesEncoded=(await response.json()).framesEncoded;
      }
    }catch(e){failed(e)}
    finally{busy=false}
  }
  return {stats,send(canvas){
    if(pending){stats.skipped++;pending.close()}
    pending=new VideoFrame(canvas,{timestamp:Math.round(now()*1000),alpha:'discard'});
    void drain();
    return stats.framesEncoded>0;
  },stop(){stopped=true;pending?.close();pending=null}};
}
function hardwareSource(api,peer,rtc,failed){
  let stopped=false,configuring=false,encoder,uploading=false,index=0;
  const queue=[],stats={codec:'video/H264',path:'WebCodecs',hardwarePreference:'no-preference',
    framesEncoded:0,framesAccepted:0,bytesSent:0,submitted:0,skipped:0};
  const auth={'Content-Type':'video/h264','X-Observer':peer.id,'X-Video-Key':rtc.key,
    'X-View':'','X-Room-Revision':rtc.revision,'X-Observer-Outfit':rtc.outfit};
  async function drain(){
    if(uploading)return;
    uploading=true;
    try{
      while(!stopped&&queue.length){
        const {data,seq,key}=queue.shift();
        const response=await api('/api/observer',{method:'PUT',body:data,headers:{...auth,
          'X-Video-Seq':String(seq),'X-Video-Intra':key?'1':'0'},signal:AbortSignal.timeout?.(2000)});
        if((await response.json()).accepted)stats.framesAccepted++;
        stats.bytesSent+=data.length;
      }
    }catch(e){failed(e)}
    finally{uploading=false}
  }
  async function configure(width,height){
    configuring=true;
    const config={codec,width,height,framerate:30,bitrate:5000000,
      avc:{format:'annexb'},hardwareAcceleration:stats.hardwarePreference,latencyMode:'realtime'};

    const result=await VideoEncoder.isConfigSupported(config);
    if(stopped)return;
    if(!result.supported){
      if(stats.hardwarePreference==='no-preference'){
        stats.hardwarePreference='prefer-software';
        return configure(width,height);
      }
      throw Error('H.264 unavailable');
    }
    stats.frameWidth=width;stats.frameHeight=height;
    encoder=new VideoEncoder({error:error=>{
      if(stopped)return;
      if(!stats.framesEncoded&&stats.hardwarePreference==='no-preference'){
        // The browser's normal choice can still fail initialization.
        // Try its explicitly supported software implementation once.
        stats.hardwarePreference='prefer-software';encoder=null;index=0;
        configure(width,height).catch(failed);
      }else failed(error);
    },output:chunk=>{
      if(stopped)return;
      const data=new Uint8Array(chunk.byteLength);
      chunk.copyTo(data);
      if(queue.length>=5){queue.length=0;index=0}
      const key=chunk.type==='key';
      queue.push({seq:++stats.framesEncoded,key,data});
      void drain();
    }});
    encoder.configure(config);
    configuring=false;
  }
  return {
    stats,
    send(canvas){
      const {width,height}=canvas;
      if(!encoder){
        if(!configuring)configure(width,height).catch(failed);
        return false;
      }
      if(width!==stats.frameWidth||height!==stats.frameHeight){failed();return false}
      if(encoder.encodeQueueSize>=3||queue.length>=3){stats.skipped++;return stats.framesAccepted>0}
      const frame=new VideoFrame(canvas,{timestamp:Math.round(now()*1000),alpha:'discard'});
      try{encoder.encode(frame,{keyFrame:index++%15===0});stats.submitted++}
      finally{frame.close()}
      return stats.framesAccepted>0;
    },
    stop(){
      stopped=true;queue.length=0;
      if(encoder&&encoder.state!=='closed')encoder.close();
    }
  };
}

async function receiveAVC(api,image,peer,valid,failed,onPresent){
  const {identity,revision,outfit}=peer;
  peer.abort=new AbortController();
  peer.offered=true;
  const result=await api('/api/observer',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({...identity,rtc:'avc',revision,outfit,...(peer.native?{native:true}:{})}),signal:peer.abort.signal});
  if(!valid(peer)||!result.headers.get('Content-Type')?.startsWith('application/x-room-stream'))throw Error('Unavailable stream');
  const canvas=peer.video=document.createElement('canvas');
  canvas.id='observer-video';canvas.hidden=true;canvas.setAttribute('aria-hidden','true');
  canvas.style.cssText='position:absolute;inset:0;width:100%;height:100%;object-fit:contain;pointer-events:none';
  image.after(canvas);
  const ctx=canvas.getContext('2d',{alpha:false,desynchronized:true});
  let seq=0,decoded=0;
  const frames=peer.frames=[];
  function present(){
    peer.scheduled=null;
    while(frames.length>1&&now()-frames[0].at>85)frames.shift().frame.close();
    const frame=frames.shift()?.frame;
    try{
      if(!frame||!valid(peer))return;
      const width=frame.displayWidth,height=frame.displayHeight;
      if(canvas.width!==width||canvas.height!==height){canvas.width=width;canvas.height=height}
      ctx.drawImage(frame,0,0);
      canvas.hidden=false;peer.lastFrame=now();
      onPresent?.({width,height,decoded,time:peer.lastFrame});
    }finally{frame?.close()}
    if(frames.length)peer.scheduled=requestAnimationFrame(present);
  }
  const decoder=peer.decoder=new VideoDecoder({error:failed,output:frame=>{
    if(!valid(peer)){frame.close();return}
    decoded++;
    // A decoder often returns several pictures in the same task. Keep
    // at most two vsyncs in reserve, never an unbounded replay queue.
    if(frames.length===3)frames.shift().frame.close();
    frames.push({frame,at:now()});
    peer.scheduled??=requestAnimationFrame(present);
  }});
  const configure=()=>decoder.configure({codec,optimizeForLatency:true});
  configure();
  const text=new TextDecoder();
  await readLive(result.body.getReader(),data=>{
    if(!valid(peer))throw Error('Expired video');
    const n=new DataView(data).getUint32(4);
    if(n<2||n>4096)throw Error('Invalid video header');
    const meta=JSON.parse(text.decode(new Uint8Array(data,8,n)));
    if(meta.id!==identity.id||meta.key!==identity.key||meta.revision!==revision||meta.outfit!==outfit)
      throw Error('Expired frame');
    if(!meta.keyFrame&&(!seq||meta.seq!==seq+1||decoder.decodeQueueSize>5)){
      if(seq){decoder.reset();configure();seq=0}
      return;
    }
    seq=meta.seq;
    decoder.decode(new EncodedVideoChunk({type:meta.keyFrame?'key':'delta',
      timestamp:Math.round(seq*1e6/30),data:new Uint8Array(data,8+n)}));
  });
  failed();
}

export function observerSender(api) {
  const peers = new Map();
  let failedKey;
  let timer;
  function drop(peer) {
    if (peers.get(peer.id) !== peer) return;
    peers.delete(peer.id);
    peer.pc?.close();
    peer.source?.stop();
    if (!peers.size) {clearInterval(timer);timer=undefined}
  }
  function sweep() {
    for (const peer of peers.values()) {
      if (now() - peer.lastDemand > 3500 || peer.pc?.connectionState === 'failed') drop(peer);
      else if(peer.sender&&!peer.encoded&&!peer.checking){
        // ICE connected is not delivery. Keep the independent JPEG stream
        // at full cadence until the browser reports a real encoded frame.
        peer.checking=true;
        peer.sender.getStats().then(report=>{
          peer.encoded=[...report.values()].some(r=>r.type==='outbound-rtp'&&r.kind==='video'&&r.framesEncoded>0);
        }).catch(()=>{}).finally(()=>{peer.checking=false});
      }
    }
  }
  async function answer(peer, offer) {
    const {id,key,pc} = peer;
    await pc.setRemoteDescription({type:'offer',sdp:offer});
    if (peers.get(id) !== peer) return;
    const [transceiver] = pc.getTransceivers();
    if (!transceiver || transceiver.receiver.track.kind !== 'video') throw Error('Invalid observer');
    const source = peer.source = videoSource(() => drop(peer));
    source.track.contentHint = 'motion';
    transceiver.direction = 'sendonly';
    preferHardwareCodec(transceiver, RTCRtpSender.getCapabilities?.('video'));
    const sender = peer.sender = transceiver.sender;
    await sender.replaceTrack(source.track);
    const sdp = await localSDP(pc, await pc.createAnswer());
    if (peers.get(id) !== peer) return;
    try {
      const p = sender.getParameters();
      p.degradationPreference = 'maintain-resolution';
      for (const e of p.encodings) {e.maxFramerate=30;e.maxBitrate=5000000}
      await sender.setParameters(p);
    } catch {} // An unsupported encoder hint must not suppress playback.
    if (peers.get(id) === peer) await signal(api,{rtc:'answer',id,key,sdp});
  }
  function push(canvas, demand, meta) {
    const id = demand?.id, rtc = demand?.rtc;
    let peer = peers.get(id);
    const allowed = rtc && (rtc.native ? typeof VideoFrame==='function' : rtc.avc ? typeof VideoEncoder==='function' : typeof RTCPeerConnection === 'function') &&
      (demand.lens === 'room' || demand.lens === 'follow') && meta?.view === '' &&
      meta.revision === rtc.revision && meta.outfit === rtc.outfit;
    if (peer && (!allowed || rtc.key !== peer.key || demand.lens !== peer.lens)) {
      drop(peer);
      peer = null;
    }
    if (!allowed) return false;
    try {
      if(rtc.avc){
        if(failedKey===rtc.key)return false;
        if(!peer){
          sweep();
          if(peers.size>=4)return false;
          peer={id,key:rtc.key,lens:demand.lens};
          const make=rtc.native?nativeSource:hardwareSource;
          peer.source=make(api,peer,rtc,e=>{
            if(peers.get(id)!==peer)return;
            failedKey=rtc.key;console.warn('AVC unavailable',e?.message);
            drop(peer);
          });
          peers.set(id,peer);
          timer??=setInterval(sweep,1000);
        }
        peer.lastDemand=now();
        return peer.source.send(canvas);
      }
      if (!peer) {
        if (!rtc.offer) return false;
        sweep();
        if (peers.size >= 4) return false;
        peer = {id, key:rtc.key, lens:demand.lens,
          pc:new RTCPeerConnection({iceServers:rtc.ice || []}), lastDemand:now()};
        peers.set(id, peer);
        timer ??= setInterval(sweep,1000);
        answer(peer, rtc.offer).catch(() => drop(peer));
      }
      peer.lastDemand = now();
      if (!peer.source || peer.pc.connectionState !== 'connected') return false;
      peer.source.send(canvas);
      return !!peer.encoded;
    } catch {
      if (peer) drop(peer);
      return false;
    }
  }
  async function stats() {
    const result = [];
    for (const peer of peers.values()) {
      if(peer.source?.stats)result.push({...peer.source.stats});
      if (!peer.sender) continue;
      const report = await peer.sender.getStats();
      for (const r of report.values()) if (r.type === 'outbound-rtp' && r.kind === 'video') {
        const {framesEncoded,framesPerSecond,frameWidth,frameHeight,bytesSent,
          qualityLimitationReason,encoderImplementation,powerEfficientEncoder} = r;
        result.push({codec:report.get(r.codecId)?.mimeType,framesEncoded,framesPerSecond,
          frameWidth,frameHeight,bytesSent,qualityLimitationReason,encoderImplementation,
          powerEfficientEncoder});
      }
    }
    return result;
  }
  return {push,stats,close() {for (const peer of peers.values()) drop(peer)}};
}

export function observerReceiver({api,world,image,controls,current,state,outfit,visible,onPresent}) {
  let tryHardware=typeof VideoDecoder==='function',tryNative=true;
  let active, retryAt = 0, disposed = false;
  const plane = world.querySelector('#fabric-plane');
  function context() {
    const {id,view,revision} = current(), {viewer,lens} = controls();
    if (!visible() || image.hidden || !id || view || !revision || state().observerVideo === false ||
        revision !== state().roomRevision ||
        (lens !== 'room' && lens !== 'follow') || (plane && !plane.hidden)) return null;
    return {id,viewer,lens,revision,outfit:outfit()};
  }
  function valid(peer) {
    if (disposed || active !== peer) return false;
    const c = context();
    return !!c && c.id === peer.id && c.lens === peer.lens && c.viewer === peer.viewer &&
      c.revision === peer.revision && c.outfit === peer.outfit;
  }
  function stop(peer, backoff = false) {
    if (active !== peer) return;
    active = null;
    if (backoff) retryAt = now()+15000;
    peer.pc?.close();
    peer.abort?.abort();
    if(peer.scheduled!=null)cancelAnimationFrame(peer.scheduled);
    for(const pending of peer.frames||[])pending.frame.close();
    if(peer.decoder&&peer.decoder.state!=='closed')peer.decoder.close();
    if (peer.video) {
      peer.video.hidden = true;
      if(peer.pc)peer.video.srcObject = null;
      peer.video.remove();
    }
    if (peer.offered) signal(api, {...peer.identity,rtc:'close'}).catch(() => {});
  }
  function play(peer,track) {
    if (!valid(peer) || track.kind !== 'video') {track.stop();return}
    const video = peer.video = document.createElement('video');
    video.id = 'observer-video';
    video.muted = video.playsInline = video.autoplay = video.hidden = true;
    video.setAttribute('aria-hidden','true');
    video.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;object-fit:contain;pointer-events:none';
    video.srcObject = new MediaStream([track]);
    image.after(video);
    const frame = () => {
      if (!valid(peer)) {stop(peer);return}
      if (!video.videoWidth || track.muted) video.hidden = true;
      else {peer.lastFrame=now();video.hidden=false}
      video.requestVideoFrameCallback?.(frame);
    };
    // A display:none video may never get its first compositor callback.
    // Reveal on decoded data, then let the compositor maintain liveness.
    const ready=()=>{
      if (valid(peer) && video.videoWidth && !track.muted && video.readyState>=2) {
        peer.lastFrame=now();video.hidden=false;
      }
    };
    video.onloadeddata=track.onunmute=ready;
    if (video.requestVideoFrameCallback) video.requestVideoFrameCallback(frame);
    else video.ontimeupdate = frame;
    track.onmute = () => {video.hidden=true};
    track.onended = () => stop(peer,true);
    video.play().then(ready).catch(() => stop(peer,true));
  }
  async function start(peer) {
    const {identity,revision,outfit} = peer;
    const {ice,avc,native} = await signal(api,{...identity,rtc:'config'});
    if(tryHardware&&avc&&valid(peer)){
      peer.native=!!native&&tryNative;
      const fail=e=>{
        if(active!==peer)return;
        console.warn('AVC playback unavailable',e?.message);
        if(peer.native)tryNative=false;else tryHardware=false;
        stop(peer);
      };
      try{
        const config=await VideoDecoder.isConfigSupported({codec,optimizeForLatency:true});
        if(!valid(peer))return;
        if(config.supported){
          await receiveAVC(api,image,peer,valid,fail,onPresent);
          return;
        }
      }catch(e){fail(e);return}
    }
    if (!valid(peer)) return;
    const pc = peer.pc = new RTCPeerConnection({iceServers:ice || []});
    pc.ontrack = e => play(peer,e.track);
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === 'failed') stop(peer,true);
    };
    const transceiver = pc.addTransceiver('video',{direction:'recvonly'});
    preferHardwareCodec(transceiver, RTCRtpReceiver.getCapabilities?.('video'));
    const sdp = await localSDP(pc,await pc.createOffer());
    if (!valid(peer)) return;
    await signal(api,{...identity,rtc:'offer',sdp,revision,outfit});
    peer.offered = true;
    while (valid(peer) && now()-peer.started < 11000) {
      const {answer} = await signal(api,{...identity,rtc:'poll'});
      if (answer && valid(peer)) {
        await pc.setRemoteDescription({type:'answer',sdp:answer});
        return;
      }
      await wait(300);
    }
    stop(peer,true);
  }
  function tick() {
    if (disposed) return;
    if (active && !valid(active)) stop(active);
    if (active) {
      if (active.lastFrame && !active.renewing && now()-(active.renewed || active.started)>2000) {
        const peer=active;
        peer.renewing=true;
        signal(api,{...peer.identity,rtc:'poll'}).then(()=>{
          peer.renewed=now();peer.renewing=false;
        }).catch(()=>stop(peer,true));
      }
      const gap = now() - (active.lastFrame ?? active.started);
      if (active.video && gap > 900) active.video.hidden = true;
      if(active.abort&&gap>(active.lastFrame?2500:5500)){if(active.native)tryNative=false;else tryHardware=false;stop(active)}
      else if (gap > (active.lastFrame ? 4500 : 14000)) stop(active,true);
      return;
    }
    if (now() < retryAt) return;
    const c = context();
    if (!c) return;
    const peer = active = {...c,started:now(),identity:{viewer:c.viewer,id:c.id,key:nonce()}};
    start(peer).catch(() => stop(peer,true));
  }
  // Mutations clear the overlay before the browser can paint a stale lens.
  const changes = new MutationObserver(tick);
  for (const node of [world,image,plane]) if (node) {
    changes.observe(node,{attributes:true,attributeFilter:['hidden','src']});
  }
  const timer = setInterval(tick,200);
  document.addEventListener('visibilitychange',tick);
  function close() {
    disposed = true;
    clearInterval(timer);
    changes.disconnect();
    document.removeEventListener('visibilitychange',tick);
    if (active) stop(active);
  }
  window.addEventListener('pagehide',() => {if (active) stop(active)});
  tick();
  return {close};
}
