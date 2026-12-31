// Both the makeup panel and the private rig composite this transparent
// layer in the same 1024-square UV space. Erasing never touches the skin.
const edge=1024,maxPaths=64,maxPoints=900;
const clip=n=>Math.min(edge-1,Math.max(0,Math.round(n)));
const count=strokes=>strokes.reduce((n,s)=>n+s.points.length,0);

function mark(ctx,{points,width,color,opacity}){
  if(!points.length||opacity<=0)return;
  const erasing=color==='erase';
  ctx.globalCompositeOperation=erasing?'destination-out':'source-over';
  ctx.strokeStyle=ctx.fillStyle=erasing?'#000000':color;
  ctx.lineJoin=ctx.lineCap='round';
  const [x,y]=points[0];
  if(points.length>1){
    ctx.beginPath();
    ctx.moveTo(x,y);
    for(let i=1;i<points.length-1;i++){
      const [a,b]=points[i],[c,d]=points[i+1];
      ctx.quadraticCurveTo(a,b,(a+c)/2,(b+d)/2);
    }
    ctx.lineTo(...points.at(-1));
  }
  // Soft edges with uniform coverage at the center, independent of the
  // sampling rate or the number of overlapping pointer events.
  let alpha=0;
  for(const [scale,gain] of erasing||width<4?[[1,1]]:[[1,.15],[.81,.48],[.63,.81],[.43,1]]){
    ctx.globalAlpha=(opacity*gain-alpha)/(1-alpha);
    alpha=opacity*gain;
    ctx.lineWidth=width*scale;
    if(points.length>1)ctx.stroke();
    else{
      ctx.beginPath();
      ctx.arc(x,y,ctx.lineWidth/2,0,Math.PI*2);
      ctx.fill();
    }
  }
}

export function drawStrokes(ctx,strokes){
  ctx.save();
  ctx.clearRect(0,0,edge,edge);
  for(const stroke of strokes)mark(ctx,stroke);
  ctx.restore();
}

const crops={'Full face':[0,0,edge],'Right eye':[132,88,440],
  'Left eye':[452,88,440],Lips:[272,472,480]};
export function brushPoint(x,y,rect,area){
  const [left,top,size]=crops[area]||crops['Full face'];
  const position=(n,start,length,offset)=>clip(offset+size*Math.max(0,Math.min(1,(n-start)/length)));
  return [position(x,rect.left,rect.width,left),position(y,rect.top,rect.height,top)];
}

// Keep the most recent end point, even on a high-rate stylus or a long
// gesture. Bound the entire patch, including edits restored from the server.
export function fitPath(strokes,points){
  const room=maxPoints-count(strokes);
  if(strokes.length>=maxPaths||room<=0)return [];
  if(points.length<=room)return points;
  if(room===1)return [points[0]];
  return Array.from({length:room},(_,i)=>points[Math.round(i*(points.length-1)/(room-1))]);
}

export function mountBrush(parent,api,getState,send){
  const node=(tag,p,text='')=>{
    const el=document.createElement(tag);
    if(text)el.textContent=text;
    p?.append(el);
    return el;
  };
  const panel=node('details',parent);
  node('summary',panel,'Freehand makeup');
  const tools=node('div',panel);
  tools.className='brush-tools';
  const color=node('input',tools);
  color.type='color';color.value='#b5445b';color.setAttribute('aria-label','Brush color');
  const [paint,erase,undo,clear]=['Paint','Erase','Undo','Clear'].map(label=>{
    const b=node('button',tools,label);b.type='button';return b;
  });
  const viewport=node('div',panel);
  viewport.className='brush-map';
  const canvas=node('canvas',viewport),ink=node('canvas');
  for(const c of [canvas,ink])c.width=c.height=edge;
  canvas.hidden=true;canvas.setAttribute('aria-label','Draw makeup on the face map');
  const status=node('p',panel);status.setAttribute('role','status');
  const region=node('label',panel,'Area');
  region.className='style-row';
  const area=node('select',region);
  for(const name of Object.keys(crops))node('option',area,name);
  area.value='Full face';
  function slider(name,max,value,suffix){
    const row=node('label',panel,name);row.className='style-amount';
    const input=node('input',row),output=node('output',row);
    input.type='range';input.min=1;input.max=max;input.value=value;
    input.setAttribute('aria-label','Brush '+name.toLowerCase());
    input.oninput=()=>{output.value=input.value+suffix};
    input.oninput();return input;
  }
  const width=slider('Width',96,26,' px'),opacity=slider('Opacity',100,65,'%');
  let image,loading=false,erasing=false,active,frame,cleared,pending=0,keepUntil=0;
  let strokes=[];
  const ctx=canvas.getContext('2d');
  function tool(on){
    erasing=on;
    paint.setAttribute('aria-pressed',String(!on));erase.setAttribute('aria-pressed',String(on));
  }
  paint.onclick=color.oninput=()=>tool(false);
  erase.onclick=()=>tool(true);
  tool(false);

  function preview(){
    frame=null;
    if(!image)return;
    const [x,y,size]=crops[area.value];
    ctx.clearRect(0,0,edge,edge);
    ctx.save();
    ctx.scale(edge/size,edge/size);
    ctx.translate(-x,-y);
    ctx.drawImage(ink,0,0);
    if(active)mark(ctx,active.stroke);
    ctx.globalAlpha=1;
    ctx.globalCompositeOperation='destination-over';
    ctx.drawImage(image,0,0);
    ctx.restore();
  }
  function redraw(){
    drawStrokes(ink.getContext('2d'),strokes);
    preview();
    clear.disabled=!strokes.length;
    undo.disabled=!strokes.length&&!cleared;
    status.textContent=strokes.length>=maxPaths||count(strokes)>=maxPoints?
      'Map full. Undo or clear to paint again.':'Draw here and lift to apply. Clear removes freehand marks.';
  }
  function refresh(state){
    if(!panel.open||!image||active||pending)return;
    const current=state.makeupStrokes||[];
    if(JSON.stringify(strokes)===JSON.stringify(current)){keepUntil=0;return}
    // A state poll started before the last accepted POST may still be in flight.
    if(performance.now()<keepUntil)return;
    strokes=current;cleared=null;redraw();
  }
  async function save(next){
    strokes=next;
    redraw();pending++;
    let ok=false;
    try{ok=await send({makeupStrokes:next})}
    catch{ /* Preserve the last confirmed state after a connection failure. */ }
    pending--;
    if(pending)return;
    if(ok){keepUntil=performance.now()+1500;return}
    active=cleared=null;keepUntil=0;
    strokes=getState().makeupStrokes||[];
    redraw();status.textContent='Change unconfirmed. Try again.';
  }
  undo.onclick=()=>{
    if(active)return;
    const next=cleared||strokes.slice(0,-1);cleared=null;
    void save(next);
  };
  clear.onclick=()=>{
    if(active)return;
    cleared=strokes;void save([]);
  };
  area.onchange=()=>{active=null;preview()};
  function append(e){
    const stroke=active.stroke,points=stroke.points;
    const point=brushPoint(e.clientX,e.clientY,canvas.getBoundingClientRect(),area.value);
    const last=points.at(-1);
    if(last&&Math.hypot(last[0]-point[0],last[1]-point[1])<Math.max(1,stroke.width*.1))return;
    points.push(point);
    if(points.length>maxPoints)stroke.points=points.filter((_,i)=>i%2===0);
    if(!frame)frame=requestAnimationFrame(preview);
  }
  canvas.onpointerdown=e=>{
    if(!image||active||e.button!==0||!e.isPrimary)return;
    if(strokes.length>=maxPaths||count(strokes)>=maxPoints)return;
    e.preventDefault();
    canvas.setPointerCapture(e.pointerId);
    active={id:e.pointerId,stroke:{color:erasing?'erase':color.value,
      width:Number(width.value),opacity:Number(opacity.value)/100,points:[]}};
    append(e);
  };
  canvas.onpointermove=e=>{
    if(e.pointerId===active?.id)append(e);
  };
  canvas.onpointerup=e=>{
    if(e.pointerId!==active?.id)return;
    append(e);
    const {stroke}=active;
    active=cleared=null;
    stroke.points=fitPath(strokes,stroke.points);
    void save([...strokes,stroke]);
  };
  canvas.onpointercancel=canvas.onlostpointercapture=e=>{
    if(e.pointerId===active?.id){active=null;preview()}
  };
  canvas.oncontextmenu=e=>e.preventDefault();

  panel.ontoggle=async()=>{
    if(!panel.open){active=null;return}
    if(image){refresh(getState());preview();return}
    if(loading)return;
    loading=true;
    undo.disabled=clear.disabled=true;
    status.textContent='Loading the face map…';
    let url;
    try{
      const response=await api('/model/face.png');
      const texture=new Image();
      texture.src=url=URL.createObjectURL(await response.blob());
      await texture.decode();
      if(texture.naturalWidth!==edge||texture.naturalHeight!==edge)throw Error('Unexpected map size');
      image=texture;
      strokes=getState().makeupStrokes||[];
      canvas.hidden=false;
      redraw();
    }catch{
      status.textContent='Face map unavailable. Reopen freehand makeup to retry.';
    }finally{
      if(url)URL.revokeObjectURL(url);
      loading=false;
    }
  };
  return {refresh};
}
