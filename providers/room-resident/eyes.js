// Room 28. The upper and lower margins inherit the face solver's actual
// blink, squint and gaze. Work in head coordinates, before world scaling.
const clamp = x => Math.max(0, Math.min(1, x));
const smooth = x => (x = clamp(x), x*x*(3-2*x));
const mix = (a,b,t) => a+(b-a)*t;
const noise = i => ((Math.imul(1664525, Math.imul(i ^ (i<<11), 1103515245)) + 1013904223)>>>0)/4294967296;

// Keep the host's optical-axis and live lid uniforms. The pigment follows
// the globe, the shadow follows the lid, and the reflection follows the view.
const cornea = /* glsl */`
  float r28=length(plane24);
  float t28=atan(plane24.y,plane24.x+0.00001);
  float aa28=clamp(fwidth(r28),.015,.52);
  float upper28=dist24.x, lower28=dist24.y;
  float width28=upper28+lower28;
  float corner28=1.-smoothstep(.3,3.8,width28);
  float shade28=exp(-0.9*max(0.,upper28));
  float lid28=exp(-2.98*max(0.,lower28));
  float edge28=smoothstep(2.52-aa28*.5,2.83+aa28*.5,r28);
  float ring28=smoothstep(2.06,2.54,r28);
  float pupil28=1.-smoothstep(1.26-aa28*.47,1.38+aa28*.47,r28);

  // Small radial striae fade gracefully at room-camera scale.
  float spoke28=t28+.012*sin(t28*8.+r28*2.);
  float fibre28=sin(33.*spoke28)+.55*sin(54.*spoke28+1.8*r28)
             +.32*sin(113.*spoke28-.65*r28);
  float warmth28=.66*(1.-smoothstep(1.26,2.19,r28))+.15*sin(9.*t28);
  vec3 pigment28=mix(vec3(.033,.025,.028),vec3(.053,.031,.022),warmth28);
  pigment28*=1.+fibre28*.18*(1.-smoothstep(.08,.32,aa28));
  pigment28*=1.-.36*plane24.y/max(1.,r28);
  pigment28=mix(pigment28,vec3(.012,.008,.011),ring28);
  pigment28=mix(pigment28,vec3(.0035,.0028,.004),pupil28);

  vec3 white28=mix(vec3(.397,.369,.426),vec3(.191,.116,.133),corner28);
  white28=mix(white28,outgoingLight,.24);
  vec3 c28=mix(pigment28,white28,edge28);
  c28*=1.-shade28*(.57+.23*edge28)-lid28*.18;
  c28+=vec3(.032,.043,.068)*lid28*(1.-corner28);
  // A reflected upper window on the steep cornea and softer bounce beneath.
  vec2 rel28=axis24.xy+normalize(-vViewPosition).xy;
  vec2 q28=plane24-vec2(-.49,.49)+clamp(rel28*3.68,vec2(-1.44,-.43),vec2(1.44,.76));
  q28.y-=.28*q28.x+.14*q28.x*q28.x;
  float streak28=length(q28*vec2(.54,1.));
  float pane28=1.-smoothstep(.074,.245+.14*aa28,streak28);
  float point28=1.-smoothstep(.018,.166+.17*aa28,length(q28-vec2(.58,-.073)));
  float bloom28=exp(-dot(q28,q28)*1.82);
  float lowerPane28=length((q28+vec2(.41,.53))*vec2(.62,1.));
  float reflected28=(1.-smoothstep(.018,.17+.08*aa28,lowerPane28))*smoothstep(.025,.27,-rel28.y);
  float sheen28=exp(-dot(q28+vec2(.67,1.65),q28+vec2(.67,1.65))*.78);
  float visible28=smoothstep(-.04,.4,upper28)*smoothstep(.04,.34,lower28)
    *smoothstep(.1,1.1,width28)*(1.-smoothstep(2.6,3.1,r28));
  c28+=vec3(.92,.954,1.)*visible28*(reflected28*.56+pane28*1.27+point28*.72+bloom28*.061+sheen28*.023);
  outgoingLight=c28;
`;
function recoat(mat) {
  const original=mat.onBeforeCompile;
  const key=mat.customProgramCacheKey();
  mat.customProgramCacheKey=()=>key+'-cornea28';
  mat.onBeforeCompile=function(shader,renderer) {
    original.call(this,shader,renderer);
    const src=shader.fragmentShader;
    const a=src.indexOf('float rad24=length(plane24);');
    const b=src.indexOf('#include <opaque_fragment>',a);
    if(a>=0&&b>a) shader.fragmentShader=src.slice(0,a)+cornea+src.slice(b);
  };
  mat.needsUpdate=true;
}
function tint(mesh, sample) {
  const att=mesh.g.getAttribute('color');
  for(let i=0;i<att.count;i++) att.setXYZ(i,...sample(i));
  att.needsUpdate=true;
}
function update(mesh) {
  mesh.pos.needsUpdate=true;
  mesh.g.computeVertexNormals();
  mesh.g.boundingSphere=mesh.g.boundingBox=null;
}
function fringe(hairs, margin, side, upper) {
  const dst=hairs.pos.array, n=dst.length/60, src=margin.pos.array;
  const strands=[];
  // Five elliptical cross sections per lash. Adjacent strands converge
  // into small uneven fans with a few shorter hairs crossing underneath.
  for(let i=0;i<n;i++) {
    const seed=i*19+(side>0?17:51)+(upper?0:81);
    const h=(i+.5+noise(seed)*.42)/(n+.42);
    const u=.109+.875*h, j=32*(side>0?u:1-u);
    const fan=(i%5-2)/2;
    const zone=smooth((u-.08)/.51);
    const length=(.69+.36*noise(seed+4)+.19*Math.cos(fan*3))*(.29+.71*zone)*(1-.47*smooth((u-.81)/.2));
    const lateral=side*(1.64*u-.88+noise(seed+5)*.47-.43*fan);
    strands.push({j,length,lateral,thick:(.72+.38*noise(seed+8))*(.54+.46*zone),
      curl:.77+.35*noise(seed+7),skew:noise(seed+11)-.5});
  }
  tint(hairs,i=>{
    const factor=(.63+noise(7+Math.floor(i/20)*13)*.67)*(1+.69*Math.pow(i%20/19,3));
    return (upper?[.016,.009,.012]:[.104,.062,.058]).map(c=>c*factor);
  });
  return open=>{
    const slope=upper?mix(-1.37,2.13,open):-.66;
    for(let i=0;i<n;i++){
      const {j,length,lateral,thick,curl,skew}=strands[i];
      const k=Math.floor(j)*3,f=j-Math.floor(j);
      const x=mix(src[k],src[k+3],f), y=mix(src[k+1],src[k+4],f), z=mix(src[k+2],src[k+5],f);
      for(let p=0;p<5;p++){
        const t=p*.25, bend=t*(.28+.72*t);
        const a=x+length*lateral*t*(upper?1.63:.72);
        const b=y+(upper ? .092 : -.075)+length*(slope*curl*bend+skew*t*.42);
        const c=z+.147+length*(upper?2.67:1.02)*t*(1.24-.24*t);
        const w=thick*(upper ? .124 : .049)*(1-.96*Math.pow(t,1.39));
        const h=(i*5+p)*12;
        // Avoid edge-on flattened ribbons at three-quarter views.
        dst[h]=a+w;   dst[h+1]=b;      dst[h+2]=c;
        dst[h+3]=a;   dst[h+4]=b+w;    dst[h+5]=c-w*.42;
        dst[h+6]=a-w; dst[h+7]=b;      dst[h+8]=c;
        dst[h+9]=a;   dst[h+10]=b-w;   dst[h+11]=c+w*.42;
      }
    }
    update(hairs);
  };
}
function bindOne(objects,i) {
  const [globe,upper,liner,lashes,lower,lowLashes]=objects.slice(i,i+6);
  const side=globe.m.side==='L'?1:-1, outside=j=>side===1?j/32:1-j/32;
  recoat(globe.mat);
  const top=fringe(lashes,upper,side,true), bottom=fringe(lowLashes,lower,side,false);
  tint(liner,j=>{
    const u=outside(j%33),t=smooth((u-.02)/.38);
    const f=1+.23*Math.abs(Math.floor(j/33)-1);
    return [mix(.142,.014,t)*f,mix(.061,.009,t)*f,mix(.058,.013,t)*f];
  });
  tint(upper,j=>{
    const u=outside(j%33);
    return [.112-.082*u,.048-.028*u,.052-.027*u];
  });
  tint(lower,j=>{
    const u=outside(j%33),t=smooth((u-.13)/.51),row=Math.floor(j/33);
    const glow=row===1 ? .043 : 0;
    return [mix(.29,.063,t)+glow,mix(.146,.037,t)+glow,mix(.135,.052,t)+1.31*glow];
  });
  let prevTop=-1,prevLow=-1;
  return ()=>{
    if(prevTop===upper.pos.version&&prevLow===lower.pos.version) return;
    prevTop=upper.pos.version;prevLow=lower.pos.version;
    const a=upper.pos.array,b=lower.pos.array,dst=liner.pos.array;
    const open=smooth((a[49]-b[49]+.05)/3.94);
    // Trace the same solved margin as the skin, including transient
    // skeleton blinks that don't appear in the channel values.
    for(let j=0;j<33;j++) {
      const u=outside(j), t=smooth((u-.03)/.53),wing=smooth((u-.88)/.12);
      const breadth=(.20+.53*t)*(1-.73*wing);
      for(let row=0;row<4;row++) {
        const k=j*3,m=k+row*99;
        dst[m]=a[k]+side*(.37+.59*row/3)*wing;
        dst[m+1]=a[k+1]+breadth*(row/3-.22)+.21*wing;
        dst[m+2]=a[k+2]+(row===0||row===3 ? .079 : .31);
      }
    }
    update(liner);top(open);bottom(open);
  };
}
// The old highlight was painted in a fixed arc on both sides, even at
// full closure. Follow the deforming lash roots instead. A local quadratic
// through three rim samples keeps the shader inexpensive at room scale.
function eyelids(objects){
  const mat=objects[0].mat;
  const original=mat.onBeforeCompile,key=mat.customProgramCacheKey();
  const rims=new Float32Array(16);
  const surfaces=[2,5,8,11].map(i=>objects[i].pos);
  const versions=[-1,-1,-1,-1];
  mat.customProgramCacheKey=()=>key+'-fold28';
  mat.onBeforeCompile=function(shader,renderer) {
    original.call(this,shader,renderer);
    const src=shader.fragmentShader;
    const a=src.indexOf('outgoingLight+=vec3(.085,.072,.059)*softLid24');
    const b=src.indexOf('outgoingLight*=mix(vec3(1.,1.,.988)',a);
    if(a<0||b<a)return;
    shader.uniforms.rims28={value:rims};
    shader.fragmentShader='uniform vec4 rims28[4];\n'+src.slice(0,a)+/* glsl */`
      vec4 top28=bind23.x<.91?rims28[0]:rims28[2];
      vec4 low28=bind23.x<.91?rims28[1]:rims28[3];
      float tx28=bind23.x-top28.x, lx28=bind23.x-low28.x;
      float up28=bind23.y-(top28.y+tx28*(top28.z+tx28*top28.w));
      float down28=(low28.y+lx28*(low28.z+lx28*low28.w))-bind23.y;
      float open28=smoothstep(.02,3.9,top28.y-low28.y);
      float extent28=(1.-smoothstep(4.27,6.72,abs(eyeSpan24)))*smoothstep(19.,24.,bind23.z);
      float side28=smoothstep(-4.84,2.31,eyeSpan24);
      float rim28=extent28*(.55+.45*side28);
      float crease28=up28-mix(3.45,1.63,open28);
      float fold28=exp(-1.91*crease28*crease28);
      float dust28=exp(-.37*up28*up28)*(.52+.48*open28);
      float lower28=exp(-1.09*down28*down28)*open28;
      outgoingLight*=vec3(1.)-rim28*(vec3(.34,.28,.16)*dust28
        +vec3(.62,.55,.31)*lower28+vec3(.091,.104,.099)*fold28);
      outgoingLight+=vec3(.014,.012,.011)*softLid24*exp(-1.76*(up28-.92)*(up28-.92));
    `+src.slice(b);
  };
  mat.needsUpdate=true;
  return ()=>{
    for(let i=0;i<4;i++){
      const pos=surfaces[i];
      if(versions[i]===pos.version) continue;
      versions[i]=pos.version;
      const p=pos.array,x=p[48],y=p[49];
      const dx0=p[18]-x,dx1=p[78]-x;
      const m0=(p[19]-y)/dx0,m1=(p[79]-y)/dx1;
      const c=(m1-m0)/(dx1-dx0);
      rims[4*i]=x;rims[4*i+1]=y;
      rims[4*i+2]=m0-c*dx0;rims[4*i+3]=c;
    }
  };
}
export function bindEyes(face) {
  const shade=eyelids(face.objects);
  const right=bindOne(face.objects,1), left=bindOne(face.objects,7);
  return ()=>{shade();right();left()};
}
