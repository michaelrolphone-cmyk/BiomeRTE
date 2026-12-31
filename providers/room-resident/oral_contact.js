// Absolute post-solve over the current muscle and jaw pose. All distances
// are in the Expression group's coordinates, independent of camera scale.
import {makeLipSolver} from './lip_muscles.js';
import {createFingerPads} from './finger_pads.js';
const clamp=(x,l=0,h=1)=>Math.max(l,Math.min(h,x));
const unit=x=>Number.isFinite(x)?clamp(x):0;
const ease=x=>{x=clamp(x);return x*x*(3-2*x)};
const bell=x=>Math.exp(-x*x);
const mix=(a,b,t)=>a+(b-a)*t;
const N=44,M=49;

// A compressible pad transmits a little shear to the surrounding tissue.
// The nearest tissue point, not the pad centre, anchors the displacement.
// Ignore pads behind the face even when their projection overlaps the lips.
export function padResponse(p,surface,pads){
  const contacts=[];
  for(const pad of pads){
    if(!pad)continue;
    const {x,y,z,radius:r}=pad;
    if(![x,y,z,r].every(Number.isFinite)||r<=0||r>5)continue;
    let nearest=r*r,k=-1;
    for(const {i} of surface){
      const dx=p[i]-x,dy=p[i+1]-y,dz=p[i+2]-z;
      if(dz>.12*r||Math.abs(dx)>r||Math.abs(dy)>r)continue;
      const d=dx*dx+dy*dy+dz*dz;
      if(d<nearest){nearest=d;k=i}
    }
    if(k<0)continue;
    const depth=r-Math.sqrt(nearest);
    const load=Math.min(1.35,.73*depth)*ease(depth/(.18*r));
    const sx=clamp((p[k]-x)/r,-.6,.6),sy=clamp((p[k+1]-y)/r,-.6,.6);
    contacts.push({x:p[k],y:p[k+1],z:p[k+2],r,load,sx,sy});
  }
  if(!contacts.length)return false;
  for(const {i,w,wing,cheek,band} of surface){
    let dx=0,dy=0,dz=0;
    for(const c of contacts){
      const u=(p[i]-c.x)/c.r,v=(p[i+1]-c.y)/c.r,h=(p[i+2]-c.z)/c.r;
      const d=u*u+v*v+.72*h*h;
      if(d>12)continue;
      const weight=c.load*Math.exp(-.61*d)*Math.min(1,w+wing+cheek+.21*band);
      dx+=weight*(.28*u+.54*c.sx);
      dy+=weight*(.33*v+.64*c.sy);
      dz+=weight*(.19*d-1);
    }
    p[i]+=clamp(dx,-.94,.94);p[i+1]+=clamp(dy,-1.12,1.12);p[i+2]+=clamp(dz,-1.55,.34);
  }
  return true;
}

// Transfer the contact displacement along the wet margin. Keep the deepest
// two loops fixed. Never separate the duplicated lip and lining vertices.
export function weld(p,m,before,{top,bottom,ring}){
  for(let j=1;j<top.length-1;j++){
    const a=top[j]+1,b=bottom[j]+1;
    const shortfall=.045*Math.min(1,j*.48,(top.length-1-j)*.48)-(p[a]-p[b]);
    if(shortfall>0){p[a]+=.44*shortfall;p[b]-=.56*shortfall}
  }
  const falloff=[1,.98,.87,.64,.32,.10];
  for(let j=0;j<ring.length;j++)for(let d=0;d<3;d++){
    const i=ring[j]+d,k=3*j+d;
    const delta=p[i]-before[i];
    m[k]=p[i];
    for(let a=1;a<falloff.length;a++)m[k+3*ring.length*a]+=falloff[a]*delta;
  }
}

function update({g,pos}){
  pos.needsUpdate=true;
  g.computeVertexNormals();
  g.boundingSphere=g.boundingBox=null;
}

// Capture the cutting edges from the resident's actual arch. Only the
// mandibular transform changes. No presentation-space tooth positions.
function edge(part,lower){
  const {o,m}=part, v=m.mv;
  let front=-Infinity;
  for(let i=2;i<v.length;i+=3)front=Math.max(front,v[i]);
  const points=[];
  for(let i=0;i<v.length;i+=3)if(v[i+2]>front-3.1)points.push(i);
  return ()=>{
    o.updateMatrix();
    const a=o.matrix.elements;
    let y=lower?-Infinity:Infinity,z=-Infinity,back=Infinity;
    for(const i of points){
      const h=a[1]*v[i]+a[5]*v[i+1]+a[9]*v[i+2]+a[13];
      const t=a[2]*v[i]+a[6]*v[i+1]+a[10]*v[i+2]+a[14];
      y=lower?Math.max(y,h):Math.min(y,h);
      z=Math.max(z,t);back=Math.min(back,t);
    }
    return {y,z,back};
  };
}

function details(tongue){
  const color=tongue.g.getAttribute('color');
  const relief=new Float32Array(M*N);
  for(let i=0;i<M*N;i++){
    const u=Math.floor(i/N)/(M-1),a=i%N*2*Math.PI/N;
    const dorsal=ease(2*Math.sin(a))*ease(u*3)*ease((1-u)*8);
    const f=Math.cos(a),seed=Math.sin(71.33*i+37.8)*430.52;
    const grain=seed-Math.floor(seed)-.5;
    const ridge=Math.sin(49*u-3.4*Math.abs(f)+1.1*Math.sin(11*u));
    const seam=bell((f-.021*Math.sin(13*u))/.14);
    relief[i]=dorsal*(.042*grain+.021*ridge-.072*seam+.055*bell((Math.abs(f)-.38)/.22));
    if(color){
      // The sides and front receive diffuse light from the lower lip.
      // Retain the painted falloff into the cavity at the tongue root.
      const rim=ease((u-.56)/.43);
      const value=(1+.52*rim)*(1+dorsal*(.09*grain+.023*ridge-.054*seam));
      color.array[3*i]*=1.13*value;
      color.array[3*i+1]*=1.14*value;
      color.array[3*i+2]*=1.04*value;
    }
  }
  if(color)color.needsUpdate=true;
  if(tongue.mat){
    const mat=tongue.mat,coat=mat.onBeforeCompile;
    mat.onBeforeCompile=(shader,renderer)=>{
      coat.call(mat,shader,renderer);
      shader.fragmentShader=shader.fragmentShader.replace('#include <opaque_fragment>',`
        // Approximate subsurface return from the warm surrounding tissue.
        float front28=smoothstep(.12,.39,diffuseColor.r);
        outgoingLight=mix(outgoingLight,diffuseColor.rgb*vec3(1.18,.91,.77),.46*front28);
        #include <opaque_fragment>`);
    };
    mat.roughness=.52;
    mat.customProgramCacheKey=()=>'room-blade-28';
    mat.needsUpdate=true;
  }
  return relief;
}

export function createOralContact(face,sim,list){
  const find=name=>face.objects.find(o=>o.m.name===name);
  const skin=face.objects[0],liner=find('Mouth lining'),tongue=find('Tongue');
  if(!tongue||tongue.pos.array.length!==3*N*M||!liner)return null;
  // Diffuse bounce on the inner lip peaks where it touches the
  // blade. It is attenuated at the corners and in the back of the mouth.
  const returnLight={value:0};
  if(liner.mat){
    const mat=liner.mat,coat=mat.onBeforeCompile;
    mat.customProgramCacheKey=()=>'room-lining-28';
    mat.onBeforeCompile=(shader,r)=>{
      coat.call(mat,shader,r);
      shader.uniforms.return28=returnLight;
      shader.vertexShader='varying float depth28;\n'+shader.vertexShader.replace(
        '#include <begin_vertex>','#include <begin_vertex>\ndepth28=position.z;');
      shader.fragmentShader='varying float depth28; uniform float return28;\n'+
        shader.fragmentShader.replace('#include <opaque_fragment>',`
          float soft28=return28*smoothstep(26.,34.,depth28);
          outgoingLight+=soft28*vec3(.135,.024,.029);
          #include <opaque_fragment>`);
    };
    mat.needsUpdate=true;
  }
  // The narrow slit between the upper roll and blade admits much
  // less light than a smile. Use the local opening at the moving tip.
  const shade={value:new Float32Array(2)};
  const enamel=find('Upper teeth').mat;
  if(enamel){
    const coat=enamel.onBeforeCompile;
    enamel.customProgramCacheKey=()=>'room-incisors-28';
    enamel.onBeforeCompile=(shader,r)=>{
      coat.call(enamel,shader,r);
      shader.uniforms.enamel28=shade;
      shader.vertexShader='varying float edgeX28;\n'+shader.vertexShader.replace(
        '#include <begin_vertex>','#include <begin_vertex>\nedgeX28=position.x;');
      shader.fragmentShader='varying float edgeX28; uniform vec2 enamel28;\n'+
        shader.fragmentShader.replace('#include <opaque_fragment>',`
          float shadow28=enamel28.y*(1.-smoothstep(3.,9.,abs(edgeX28-enamel28.x)));
          outgoingLight*=1.-shadow28*vec3(.66,.81,.81);
          #include <opaque_fragment>`);
    };
    enamel.needsUpdate=true;
  }
  const system=makeLipSolver(skin.m,liner.m),{surface,top,bottom}=system;
  const sample=sim&&list?createFingerPads(face,sim,list):()=>[];
  const upper=edge(find('Upper teeth'),false)(),lower=edge(find('Lower teeth'),true);
  const p=skin.pos.array,m=liner.pos.array,q=tongue.pos.array;
  const restP=p.slice(),restM=m.slice(),restQ=q.slice(),relief=details(tongue);
  const center=(p[top[20]]+p[bottom[20]])*.5;
  let skinDirty=false,tongueDirty=false;
  function restore(){
    if(skinDirty){p.set(restP);m.set(restM)}
    if(tongueDirty)q.set(restQ);
  }
  function apply(v,input){
    const released=skinDirty,reset=tongueDirty;
    skinDirty=tongueDirty=false;
    const pads=Array.isArray(input)?input:sample();
    const out=unit(v.tongueOut),up=unit(v.tongueUp);
    const side=unit(v.tongueLeft)-unit(v.tongueRight);
    returnLight.value=shade.value[1]=0;
    if(pads.length||out>0){
      restP.set(p);restM.set(m);
      skinDirty=padResponse(p,surface,pads);
    }
    if(out||up||side||unit(v.jawOpen)||face.old.morphTargetInfluences?.[1]){
      restQ.set(q);tongueDirty=true;
      const offset=tongue.o.position,lo=lower();
      const space=upper.y-lo.y-.14;
      // A narrow bite can hold the tip behind the teeth even when the
      // forward channel is active. Open the passage progressively.
      const pass=ease((space-.24)/1.15)*ease((out-.13)/.13),advance=ease(out/.54);
      const active=advance*pass;
      // A rolling blade spreads toward the active side. With a closed
      // bite the sides remain inside the dental arcade.
      const spread=pass*ease((out-.20)/.24)*(1-ease((out-.57)/.35));
      returnLight.value=active;
      const xTip=center+side*(1.85+3.35*out+3.5*spread);
      let j=1;
      while(j<39&&p[top[j+1]]<xTip)j++;
      const f=clamp((xTip-p[top[j]])/Math.max(.001,p[top[j+1]]-p[top[j]]));
      const rim=(indices,d)=>mix(p[indices[j]+d],p[indices[j+1]+d],f);
      let high=rim(top,1),low=rim(bottom,1);
      const zLip=rim(bottom,2),zTop=rim(top,2);
      // Approach the moving lower rim. Do not let jaw pitch pull the
      // leading edge backwards when a vowel opens into a consonant.
      const neutralTip=q[3*N*(M-1)+2]+offset.z;
      const reach=pass*ease((out-.13)/.28)*(1-ease((out-.54)/.42))*
        clamp(zLip+1.76+.51*up-neutralTip,0,4.15);
      const zTip=neutralTip+reach;
      shade.value[0]=xTip;
      shade.value[1]=spread*(1-ease((high-low-3.4)/2.0));
      const free=ease((zTip-zLip+1.45)/2.85)*active;
      // The blade bears on one or both rolls according to the available
      // opening. A lifted tip shifts the load toward the upper roll.
      const width=4.45-.85*out+.55*spread;
      const thickness=1.48+.56*out-.16*spread;
      const yTarget=mix(low+.97,high-1.08,up)-spread*.17;
      const down=free*clamp((low-yTarget+thickness)*.69,0,.89);
      const rise=free*clamp((yTarget+thickness-high)*.56,0,.72);
      if(down||rise){
        for(const {i,u,w,band,y} of surface){
          const transfer=bell((p[i]-xTip)/width)*bell(y/4.35)*Math.min(1,w+.14*band);
          p[i+1]+=transfer*(u*rise-(1-u)*down);
          p[i+2]+=transfer*.28*(u*rise+(1-u)*down);
        }
        low-=down;high+=rise;skinDirty=true;
      }
      // Solve each cross-section before adding the dorsal relief. Use
      // separate floor, incisor and outer-lip constraints so that tip
      // lift and lateral bend work independently of forward travel.
      for(let k=0;k<M;k++){
        const i=3*N*k,u=k/(M-1),blade=ease((u-.35)/.65),tip=ease((u-.70)/.30);
        const a=q[i+34]+offset.y,b=q[i+100]+offset.y;
        const mid=.5*(a+b),radius=Math.max(.025,.5*(a-b));
        const z0=.5*(q[i+2]+q[i+N*1.5+2])+offset.z;
        // Compress the forward axis about the tongue root. Scaling by
        // longitudinal distance preserves ring order during bite closure.
        const origin=q[2]+offset.z;
        const dz=reach*(.56*blade+.44*tip)-Math.max(0,zTip-lo.back+.64)*(1-pass)*
          clamp((z0-origin)/Math.max(.25,zTip-origin));
        const z=z0+dz;
        const front=ease((z-lo.back+4.2)/4.2)*active;
        const outer=ease((z-upper.z+.25)/Math.max(1.55,zLip-upper.z+.45));
        const lift=blade*(1-out)*(up*3.36+Math.abs(side)*.58);
        const target=clamp(yTarget,low+.05,Math.max(low+.05,high-.05));
        const throat=.5*(upper.y+lo.y)+.12*space*(up-.5);
        let cy=mix(mid+lift,mix(throat,target,outer),front);
        let ry=mix(radius,Math.min(radius,thickness),front);
        const clear=ease((z-Math.min(lo.back,upper.back)+3.25)/2.70)*ease(out/.155);
        if(clear>0){
          const ceiling=mix(upper.y-.10,high-.04,ease((z-upper.z-.08)/1.5));
          const floor=mix(Math.min(lo.y+.10,upper.y-.24),low+.04,ease((z-lo.z-.02)/Math.max(.85,zLip-lo.z)));
          const release=ease((z-Math.max(zTop,zLip)-.3)/2.4);
          const bound=clear*(1-release);
          ry=mix(ry,Math.min(ry,Math.max(.025,(ceiling-floor)*.475)),bound);
          cy=mix(cy,clamp(cy,floor+ry,Math.max(floor+ry,ceiling-ry)),bound);
          cy+=release*tip*(1.62*up-1.32*(1-up));
          cy-=spread*release*tip*(.37+.68*(1-up));
        }
        const axis=(q[i]+q[i+N*1.5])*.5;
        // Redistribute compression over a broad, flattened blade rather
        // than pinching only the central point at the lip margin.
        const roll=spread*tip;
        const support=ease((z-lo.z-.06)/1.7)*roll;
        const droop=support*ease((z-zLip+.85)/2.2);
        const sheet=1-.14*support*(1-up);
        cy+=.26*support-droop*(.21-.10*up);
        ry*=sheet;
        const splay=roll*(.14-.10*up);
        for(let l=0;l<N;l++){
          const h=i+3*l,d=Math.cos(l*2*Math.PI/N);
          const dx=q[h]-axis;
          q[h]+=side*((1-out)*blade*1.85+3.5*roll)+dx*splay;
          const dy=q[h+1]+offset.y-mid;
          q[h+1]=cy-offset.y+dy*(ry/radius)+relief[k*N+l]*Math.min(1,ry)+
            (.14*side*d*tip+roll*dx*(.068*side-.019))*Math.min(1,ry);
          // Incline the leading edge and narrow its profile on the
          // retracted side. Vanishing radius at the pole keeps it closed.
          q[h+2]+=dz+roll*(.11*side*dx-.021*dx*dx);
          // A raised or bent tip changes the depth of individual points
          // around a ring. Reserve clearance at the actual point depth,
          // including on the oblique sections between two sampled poses.
          const depth=q[h+2]+offset.z;
          const crown=ease((depth-upper.back+.66)/.60)*(1-ease((depth-upper.z)/.78));
          const edge=ease((depth-lo.back+.56)/.51)*(1-ease((depth-lo.z)/.76));
          const y=q[h+1]+offset.y;
          q[h+1]+=edge*Math.max(0,lo.y+.035-y)-crown*Math.max(0,y-upper.y+.035);
        }
      }
    }
    if(skinDirty)weld(p,m,restP,system);
    if(skinDirty||released){update(skin);update(liner)}
    if(tongueDirty||reset)update(tongue);
  }
  return {restore,apply};
}
