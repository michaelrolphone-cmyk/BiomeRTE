// Elastic oral margin for a subdivided Portrait rig. All geometry is
// recovered from the private kit at bind time. Whole-face controls and
// the mandible still supply the reference pose on each evaluation.
export const lipFields=['stretchR','stretchL','dimpleR','dimpleL',
  'upperLiftR','upperLiftL','lowerDropR','lowerDropL',
  'lipSeal','rollUpper','rollLower','lipPart'];
const clamp=(x,lo=0,hi=1)=>Math.max(lo,Math.min(hi,x));
const smooth=x=>{x=clamp(x);return x*x*(3-2*x)};
const bell=x=>Math.exp(-x*x);
const unit=(v,k)=>Number.isFinite(v[k])?clamp(v[k]):0;
const union=(a,b)=>a+b-a*b;

// Corner retractors and elevators start the gesture. The lower lip and
// chin follow a fraction later. Sampling is absolute, so reverse seeks,
// repeated captures, a skipped frame and live playback give the same pose.
export function oralProgress(key,start,end,t){
  const rise=end>start;
  const lead=/^(smile|stretch|upperLift|lipSeal|pucker)/.test(key);
  const follow=/^(jawOpen|lowerDrop|lowerLip|chinRaise|cheekRaise|dimple)/.test(key);
  const b=lead ? (rise?-.26:.15) : follow ? (rise?.28:-.14) :
    /^(press|roll|funnel|lipPart|frown|upperLip)/.test(key) ? .08 : 0;
  return smooth(t-b*t*(1-t));
}

export function makeLipSolver(face,lining){
  const v=face.mv, inner=lining.mv;
  if(!v || !inner || inner.length%24)throw Error('Missing articulated mouth lining');
  const n=inner.length/24, end=n/2;
  if(end!==40)throw Error('Unsupported lip topology');
  const ring=new Int32Array(n),top=ring.subarray(0,end+1);
  const bottom=new Int32Array(end+1);
  // Pair wet lip and oral lining by bind-coordinates, never screen space.
  for(let j=0;j<n;j++){
    const k=j*3;
    let best=1.e-6,idx=-1;
    for(let i=0;i<v.length;i+=3){
      const d=(v[i]-inner[k])**2+(v[i+1]-inner[k+1])**2+(v[i+2]-inner[k+2])**2;
      if(d<best){best=d;idx=i}
    }
    if(idx<0)throw Error('Mouth lining does not match face');
    ring[j]=idx;
  }
  if(new Set(ring).size!==n)throw Error('Ambiguous lip pairing');
  for(let j=0;j<=end;j++)bottom[j]=ring[(n-j)%n];
  const half=(v[top[end]]-v[top[0]])*.5,scale=half/8.6;
  const mid=(v[top[end]]+v[top[0]])*.5,z0=v[top[end/2]+2];
  const centers=Array.from(top,(k,j)=>(v[k]+v[bottom[j]])*.5);
  const levels=Array.from(top,(k,j)=>(v[k+1]+v[bottom[j]+1])*.5);
  const upper=new Set(top),lower=new Set(bottom);
  const coords=new Map();
  top.forEach((i,j)=>coords.set(i,j));
  bottom.forEach((i,j)=>coords.set(i,j));
  // Two flood fronts travel along connected skin, never straight across
  // the mouth opening. This distinguishes the rolls even in a full seal.
  const links=Array.from({length:v.length/3},()=>new Set());
  for(let i=0;i<face.ind.length;i+=3)for(let j=0;j<3;j++){
    const a=face.ind[i+j],b=face.ind[i+(j+1)%3];
    links[a].add(b);links[b].add(a);
  }
  function travel(row){
    const dist=new Int32Array(links.length).fill(100),queue=[];
    for(let j=1;j<row.length-1;j++){const k=row[j]/3;dist[k]=0;queue.push(k)}
    for(let q=0;q<queue.length;q++){
      const i=queue[q];
      if(dist[i]>=18)continue;
      for(const k of links[i])if(dist[k]>dist[i]+1){dist[k]=dist[i]+1;queue.push(k)}
    }
    return dist;
  }
  const above=travel(top),below=travel(bottom);
  const records=[];
  // Per-fibre falloff is measured on the neutral mouth. The two edges at
  // the closed slit get opposite owners even when their heights coincide.
  for(let i=0;i<v.length;i+=3){
    const x=(v[i]-mid)/scale, a=Math.abs(x), z=(v[i+2]-z0)/scale;
    if(a>22||z< -18)continue;
    let j=0;
    while(j<end-1 && v[i]>centers[j+1])j++;
    let t=clamp((v[i]-centers[j])/(centers[j+1]-centers[j]));
    if(coords.has(i)){j=Math.min(end-1,coords.get(i));t=coords.get(i)-j}
    const y=(v[i+1]-(levels[j]*(1-t)+levels[j+1]*t))/scale;
    if(y< -13||y>11)continue;
    const front=smooth((z+18)/10)*smooth((22-a)/5)*smooth((11-y)/3)*smooth((y+13)/4);
    const f=1-smooth((a-6.8)/2.3);
    const ownership=below[i/3]-above[i/3];
    const U=upper.has(i)?1:lower.has(i)?0:ownership===0?smooth(.5+y/2.4):smooth(.5+ownership*.25);
    const u=.5+(U-.5)*f;
    const r=smooth((x+4.2)/8.4);
    const wing=front*bell((a-9.25)/5.4)*bell((y-.22)/4.4);
    const band=front*bell(a/8.45);
    const wet=front*bell(y/(U>.5?3.65:4.55));
    const bow=band*(.55+.68*bell((a-3.3)/2.65));
    const cheek=front*bell((a-13.2)/4.2)*bell((y-1.7)/4.9);
    const rim=coords.has(i);
    const w=rim?1:wet*(1-smooth((a-7.9)/3.6));
    records.push({i,x,a,y,r,j,t,u,wing,cheek,w,band,
      lev:bow*u*bell((y-1.5)/3.88),dep:band*(1-u)*bell((y+2.)/4.68),
      part:band*bell(y/3.94)*f,
      upper:band*u*bell((y-1.66)/2.83),
      lower:band*(1-u)*bell((y+2.18)/3.48),rim});
  }
  const seam=new Float64Array((end+1)*6), smoothSeam=seam.slice();
  const previous=new Float64Array(n*3);
  // Elastic corrections start from this frame’s prescribed tissue motion.
  function solve(p,m,base,extra={}){
    const jaw=base.jawOpen, press=base.press,round=base.pucker;
    const opening=base.funnel, tongue=base.tongueOut;
    const room=1-.68*round-.15*opening;
    const part=unit(extra,'lipPart')*(1-.55*press);
    const seal=unit(extra,'lipSeal')*(1-tongue);
    const ru=union(unit(extra,'rollUpper'),.57*press)*(1-.62*round);
    const rl=union(unit(extra,'rollLower'),.43*press)*(1-.48*round);
    function side(k){
      const smile=base['smile'+k],frown=base['frown'+k];
      const stretch=unit(extra,'stretch'+k)*room;
      return {
        pull:stretch*(1-.56*smile), dimple:unit(extra,'dimple'+k)*(1-.55*round),
        up:unit(extra,'upperLift'+k)*(1-.68*base.upperLip)*(1-.44*press),
        down:unit(extra,'lowerDrop'+k)*(1-.6*base.lowerLip)*(1-.43*jaw),
        smile,frown
      };
    }
    const l=side('L'),r=side('R');
    for(let j=0;j<n;j++)for(let d=0;d<3;d++)previous[3*j+d]=p[ring[j]+d];
    for(const a of records){
      const {i,x,y,t,j,u,wing,cheek,band,lev,dep,upper,lower}=a;
      const f=a.r,g=1-f;
      const pull=g*r.pull+f*l.pull, dimple=g*r.dimple+f*l.dimple;
      const up=g*r.up+f*l.up, down=g*r.down+f*l.down;
      const smile=g*r.smile+f*l.smile, frown=g*r.frown+f*l.frown;
      const s=2*f-1, tension=pull+.53*smile;
      // Risorius widens the slit, buccinator tucks the modiolus back.
      // A small commissure lift can occur with little or no tooth show.
      const pucker=(.89*round+.73*press)*(1-.54*pull)*(1-.43*smile);
      const dx=s*(wing*(2.81*pull+.69*dimple+.36*smile-pucker)+cheek*.53*pull
        +.27*lev*up+.36*dep*down)+.48*(l.pull-r.pull)*a.part;
      const dy=wing*(.38*pull+.29*dimple-.21*frown)+cheek*(.69*smile+.17*pull)
        +lev*(2.43*up+.37*smile)-dep*(2.24*down+.36*frown)
        +(u-.5)*a.part*(3.03*part)
        -upper*ru*(.08+.275*y)+lower*rl*(.085-.23*y)
        -tension*(upper+lower)*y*.145
        -.62*press*a.part-.36*press*wing;
      // Orbicularis rolls in over the wet margin. Thin the lip on stretch,
      // conserve its volume on compression and follow the cheek on smiles.
      const dz=-wing*(1.29*pull+1.56*dimple+.39*smile)
        +cheek*(.55*smile+.18*pull-.38*dimple)
        -(upper*ru+lower*rl)*1.04-.29*(up*lev+down*dep)
        +(.39*press+.23*seal+.19*part-.21*tension)*(upper+lower)
        +a.part*(.20*round-.18*opening);
      p[i]+=dx*scale;p[i+1]+=dy*scale;p[i+2]+=dz*scale;
    }
    seam.fill(0);
    for(let j=1;j<end;j++){
      const i=top[j],k=bottom[j],q=6*j;
      const gap=p[i+1]-p[k+1];
      const width=Math.sin(Math.PI*j/end);
      const active=clamp((.92*seal+.69*press+.12*round)*(1-tongue));
      const intact=(1-smooth((jaw-.04)/.32))*(1-tongue);
      // A pressed mouth can remain together while the chin shifts.
      // An open jaw or extended tongue limits how far tissue can reach.
      const close=clamp(active+seal*.22*intact);
      const reach=scale*(1.4+2.1*intact)*width**.39;
      const dy=Math.min(reach,Math.max(0,gap)*close);
      const contact=1-smooth((gap-dy)/(.55*scale));
      const target=Math.max(0,gap-dy);
      const c=gap-target;
      seam[q+1]=-.439*c;seam[q+4]=.561*c;
      const shift=clamp((p[i]-p[k])*.5,-.91*scale,.91*scale)*contact;
      seam[q]=-shift;seam[q+3]=shift;
      const depth=clamp(p[i+2]-p[k+2]-.065*scale,-.91*scale,.91*scale)*contact;
      seam[q+2]=-.48*depth;seam[q+5]=.52*depth;
    }
    // Two short tension relaxation steps spread isolated displacement
    // into adjacent stations without rounding off the corners.
    for(let step=0;step<2;step++){
      smoothSeam.set(seam);
      for(let k=6;k<6*end;k++){
        const d=seam[k]*.72+.14*(seam[k-6]+seam[k+6]);
        smoothSeam[k]=d;
      }
      seam.set(smoothSeam);
    }
    for(const {i,w,u,j,t} of records)if(w>0){
      const q=j*6;
      for(let d=0;d<3;d++){
        const a=q+d,b=a+3;
        p[i+d]+=w*((1-t)*(u*seam[a]+(1-u)*seam[b])+t*(u*seam[a+6]+(1-u)*seam[b+6]));
      }
    }
    for(let j=1;j<end;j++){
      const i=top[j],k=bottom[j];
      const gap=p[i+1]-p[k+1];
      // Finite tissue thickness at the curved contact edge. A small
      // clearance prevents the two strips cutting through on a side pull.
      const skin=.048*scale*Math.min(1,j*.48,(end-j)*.48);
      if(gap<skin||(seal>.999 && jaw<.055 && !tongue && gap<.09*scale)){
        const h=p[i+1]-.439*(gap-skin);
        p[i+1]=h;p[k+1]=h-skin;
      }
    }
    // The lining rolls with the skin, but the rear cavity and teeth
    // remain attached to their own jaw transforms.
    if(m)for(let j=0;j<n;j++)for(let d=0;d<3;d++){
      const idx=3*j+d,now=p[ring[j]+d],change=now-previous[idx];
      m[idx]=now;
      for(let row=1;row<=5;row++){
        m[idx+3*n*row]+=change*(row<=2?1:row===3?.95:row===4?.68:.32);
      }
    }
    return p;
  }
  return {solve,top,bottom,ring,surface:records};
}

// Keep the visible lip region attached to skin as it rolls. Interpolate
// this neutral-space band across the actual mouth surface. The edge stays
// darker where the two wet margins meet. Compression of both lips reduces
// perfusion in the exposed band and the specular lobe closes down.
function oralAppearance(face,skin,system){
  if(!skin.mat)return ()=>{};
  const weights=new Float32Array(skin.m.mv.length);
  for(const {i,band,y,wing,w,u} of system.surface){
    weights[i]=Math.min(1,w*.54+band*.58*bell(y/3.1)+.51*wing);
    weights[i+1]=u;
    weights[i+2]=1-bell(y/.50);
  }
  const attribute=skin.pos.clone();
  attribute.array.set(weights);
  skin.g.setAttribute('oralBand',attribute);
  const response={value:new Float32Array(4)};
  const coat=skin.mat.onBeforeCompile;
  skin.mat.customProgramCacheKey=()=>'room-oral-skin-25';
  skin.mat.onBeforeCompile=(shader,r)=>{
    coat.call(skin.mat,shader,r);
    shader.uniforms.lipResponse=response;
    shader.vertexShader='attribute vec3 oralBand; varying vec3 wetBand;\n'+
      shader.vertexShader.replace('#include <begin_vertex>','#include <begin_vertex>\nwetBand=oralBand;');
    shader.fragmentShader='varying vec3 wetBand; uniform vec4 lipResponse;\n'+
      shader.fragmentShader.replace('#include <opaque_fragment>',`
        float band25=wetBand.x;
        float compression25=mix(lipResponse.y,lipResponse.x,wetBand.y);
        float fade25=band25*(.085+.17*compression25+.52*lipResponse.z)*lipResponse.w;
        // Preserve the darker fold at the wet edge and in the corners.
        fade25*=.40+.60*wetBand.z;
        vec3 scatter25=vec3(.81,.46,.38)*(.44+.56*wetBand.z);
        outgoingLight=mix(outgoingLight,scatter25,fade25);
        #include <opaque_fragment>`);
  };
  const teeth=face.objects.filter(o=>/^(Lower|Upper) teeth$/.test(o.m.name)).map(o=>{
    const attr=o.g.getAttribute('color');
    // Enamel has a separate light response from the tinted oral lining.
    const base=attr.array.slice(),compile=o.mat.onBeforeCompile;
    o.mat.customProgramCacheKey=()=>'room-enamel-25';
    o.mat.onBeforeCompile=(shader,r)=>{
      compile.call(o.mat,shader,r);
      shader.fragmentShader=shader.fragmentShader.replace('#include <opaque_fragment>',`
        outgoingLight=mix(outgoingLight,diffuseColor.rgb,.56);
        #include <opaque_fragment>`);
    };
    const gain=o.m.name.startsWith('Upper')?[2.22,3.14,3.68]:[1.46,1.55,1.71];
    // Cycles traces its own shadows. Give it intrinsic pigment rather than
    // freezing the WebGL exposure of the first frame for the whole take.
    const enamel=attr.clone();
    for(let i=0;i<base.length;i++)
      enamel.array[i]=Math.min(.91,base[i]*(.55+gain[i%3]));
    o.g.setAttribute('roomEnamel',enamel);
    return {attr,base,gain,lower:o.m.articulated===true};
  });
  return (base,x,p)=>{
    const press=base.press,upper=unit(x,'rollUpper'),lower=unit(x,'rollLower');
    response.value.set([press*upper,press*lower,press*upper*lower,
      1-.94*unit(face.paint.layers[0],'amount')]);
    // Light can reach the incisors as the lip aperture widens. Modulate
    // the original enamel gradient, retaining darker backs and gum lines.
    const gap=p[system.top[20]+1]-p[system.bottom[20]+1];
    const open=smooth((gap-.45)/3.2);
    const lift=clamp(.55*(base.smileL+base.smileR)+base.upperLip*.55);
    for(const {attr,base:colors,gain,lower} of teeth){
      const exposure=lower ? .36+.37*base.lowerLip+.14*lift : .20+.84*lift;
      const light=.025+open*exposure;
      for(let i=0;i<colors.length;i++)
        attr.array[i]=Math.min(.91,colors[i]*(.55+light*gain[i%3]));
      attr.needsUpdate=true;
    }
  };
}

// Return both surfaces to the current, unmixed muscle basis on every
// update. Residual deformation must never accumulate in a paused action.
export function bindLipRig(face,drive,displace){
  const skin=face.objects[0],liner=face.objects.find(o=>o.m.name==='Mouth lining');
  const system=makeLipSolver(skin.m,liner.m);
  const tint=oralAppearance(face,skin,system);
  let last;
  return (values,fromClip)=>{
    const [blink,lip]=face.old.morphTargetInfluences||[0,0];
    const base=drive(values,fromClip?blink:0,fromClip?lip:0);
    // Tongue extrusion relaxes contact even though its blend shape is
    // carried by a separate mesh and is absent from the face keys.
    const controls=[...skin.m.keys.map(({k})=>base[k]),base.tongueOut,face.paint?.layers[0]?.amount,
      ...lipFields.map(k=>unit(values,k))];
    if(last&&last.every((v,i)=>controls[i]===v))return;
    last=controls;
    for(const o of [skin,liner])displace(o.m,o.pos.array,base);
    system.solve(skin.pos.array,liner.pos.array,base,values);
    tint(base,values,skin.pos.array);
    for(const {g,pos} of [skin,liner]){
      pos.needsUpdate=true;g.computeVertexNormals();
      g.boundingSphere=g.boundingBox=null;
    }
  };
}
