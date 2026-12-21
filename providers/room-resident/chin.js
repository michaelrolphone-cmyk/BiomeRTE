// The mandibular hinge creates dental clearance. The soft tissue below
// the lip contracts independently when the tongue supports the lower roll.
const clip=x=>Number.isFinite(x)?Math.min(1,Math.max(0,x)):0;
const smooth=x=>{x=clip(x);return x*x*(3-2*x)};
const sq=x=>x*x;
const bell=x=>Math.exp(-sq(x));

export function chinDrive(values,profile){
  const out=clip(values.tongueOut), up=clip(values.tongueUp);
  const jaw=clip(values.jawOpen);
  const smile=.5*(clip(values.smileR)+clip(values.smileL));
  // The corners pull tissue away from the pad in a grin. Release the
  // contraction again for a fully dropped jaw.
  const tone=smooth((out-.085)/.28)*(1-.49*smooth(smile/.60))*
    (1-.62*smooth((jaw-.4)/.52))*(1-.30*smooth((out-.57)/.43));
  const reach=Math.abs(clip(values.tongueLeft)-clip(values.tongueRight));
  const lower=clip(values.lowerLip);
  // When the tongue rolls to one side the corresponding lip corner
  // already takes some of the load. Keep the tip free to lower.
  const lateral=smooth((reach-.29)/.44);
  const lift=(profile.lift+profile.curlLift*smooth((up-.14)/.31))*
    (1-.71*lateral)*(1-.54*smooth(lower/.54));
  const swing=(clip(values.jawLeft)-clip(values.jawRight))*profile.swing;
  // Orbicularis oris gathers the corners even when the tongue is behind
  // the teeth. The lower lip draws up the chin pad as the lips close.
  const seal=Math.max(clip(values.lipSeal),.73*clip(values.press));
  const close=(1-smooth((jaw-.115)/.30))*(1-smooth(out/.22))*
    (1-smooth(clip(values.lipPart)/.50))*(1-.35*smooth(smile/.52));
  const purse=smooth((clip(values.pucker)-.11)/.39);
  const closed=profile.version===2 ? close*(.27+.73*smooth(seal/.89)) : 0;
  // The mentalis can also lift a sealed lower lip without a pucker.
  // Keep these contractions independent so that speaking and a lowered
  // jaw release them even when the recorded press channel stays high.
  const raise=smooth(clip(values.chinRaise)/.31);
  // The moving lip seal can be high even in a gentle, unpressed
  // closure. Do not pull the entire jawline inward in those frames.
  const pressure=.14+.86*smooth(clip(values.press)/.37);
  const gather=purse*pressure*(1-.50*smooth(lower/.37));
  const load=closed*(gather+(1-gather)*.84*raise);
  return {tone,lift,swing,lateral,load,purse,raise};
}

function diffuse(skin,weights,pressure,mouth){
  const mat=skin.mat,amount={value:0};
  if(!mat)return amount;
  const coat=mat.onBeforeCompile,key=mat.customProgramCacheKey();
  const mask=skin.pos.clone();
  mask.array.set(weights);
  skin.g.setAttribute('chinWeights',mask);
  const fringe=skin.pos.clone();
  fringe.array.set(mouth);
  skin.g.setAttribute('foldWeights',fringe);
  mat.customProgramCacheKey=()=>key+'-chin30';
  mat.onBeforeCompile=(shader,renderer)=>{
    coat.call(mat,shader,renderer);
    shader.uniforms.chinLoad=amount;
    shader.uniforms.purseLight=pressure;
    shader.vertexShader='attribute vec3 chinWeights, foldWeights; varying vec3 chinBand, foldBand;\n'+
      shader.vertexShader.replace('#include <begin_vertex>',
        '#include <begin_vertex>\nchinBand=chinWeights;foldBand=foldWeights;');
    shader.fragmentShader='uniform float chinLoad; uniform float purseLight; varying vec3 chinBand, foldBand;\n'+
      shader.fragmentShader.replace('#include <opaque_fragment>',`
        // Feather the baked shadow under the chin and soften the fold
        // below the lip. Preserve the illuminated gradient on the cheeks.
        vec3 fill29=diffuseColor.rgb*vec3(1.04,1.07,1.09);
        float fade29=chinLoad*(chinBand.x+.33*chinBand.y);
        outgoingLight=mix(outgoingLight,fill29,clamp(fade29,0.,.8));
        outgoingLight+=chinLoad*(chinBand.x*vec3(.040,.035,.028)
          +chinBand.z*vec3(.251,.174,.141));
        // The deep painted crease and grazing-angle occlusion overlap
        // under a pressed lower lip. Return diffuse light into that fold.
        float soft30=clamp(purseLight,0.,1.);
        outgoingLight+=soft30*(chinBand.x*vec3(.123,.091,.065)
          +chinBand.y*vec3(.075,.052,.037)+chinBand.z*vec3(.327,.209,.157));
        // Occlusion in the texture was fitted to a relaxed mouth.
        // Ease its darkest marks as the corners roll inward, leaving
        // highlights, makeup and the fine crease between the lips.
        float dark30=1.-smoothstep(.06,.39,outgoingLight.g);
        vec3 scatter30=foldBand.x*vec3(.188,.085,.070)
                      +foldBand.y*vec3(.119,.023,.025)
                      +foldBand.z*vec3(.061,.024,.018);
        outgoingLight+=soft30*dark30*scatter30;
        #include <opaque_fragment>`);
  };
  mat.needsUpdate=true;
  return amount;
}

export function bindChin(skin,profile,lining){
  if(!profile)return null;
  for(const [key,max] of Object.entries({lift:2,curlLift:1.2,taper:.18,flatten:.8,swing:2,bounce:.8,asymmetry:1.2})){
    if(![1,2].includes(profile.version)||!Number.isFinite(profile[key])||profile[key]<0||profile[key]>max)
      throw new Error('Invalid chin profile');
  }
  const v2=profile.version===2;
  if(v2)for(const [key,max] of Object.entries({draw:.24,height:1.8,slope:1.6,returnLight:1.3,corner:1,gather:.16,fold:.75})){
    if(!Number.isFinite(profile[key])||profile[key]<0||profile[key]>max)
      throw new Error('Invalid pressure profile');
  }
  const {m,g,pos}=skin,base=m.mv,p=pos.array;
  if(base.length!==p.length||base.length<468*3)throw new Error('Missing face landmarks');
  const at=(i,k)=>base[3*i+k];
  const cx=at(152,0),cy=at(152,1),cz=at(152,2);
  const unit=(at(17,1)-cy)/12;
  if(!(unit>0))throw new Error('Invalid lower-face scale');
  const pressure={value:0};
  const lipX=(at(61,0)+at(291,0))*.5,lipY=at(13,1);
  const mouth=new Float32Array(base.length);
  const points=[],weights=new Float32Array(base.length);
  // Calculate support in rest space, so a moving jaw cannot cross a
  // threshold or bring the lip, neck or cheek into the correction.
  for(let i=0;i<base.length;i+=3){
    const x=(base[i]-cx)/unit,y=(base[i+1]-cy)/unit,z=(base[i+2]-cz)/unit;
    const side=Math.abs(x);
    const envelope=smooth((z+18)/11)*smooth((23-side)/8)*smooth((11.2-y)/7.5);
    // Very soft reflected light just below the lower lip. This region
    // extends above the moving support but ends before the vermilion.
    weights[i+2]=bell((y-9.95)/1.9)*smooth((11.93-y)/1.1)*bell(x/6.5)*smooth(z/3);
    if(v2){
      const a=Math.abs((base[i]-lipX)/unit);
      const b=(base[i+1]-lipY)/unit+1.15*smooth(a/9);
      const front=smooth((z+5)/6.2);
      mouth[i]=front*bell((a-10.1)/3.88)*bell(b/2.67);
      mouth[i+1]=front*bell(a/8.86)*bell(b/1.20);
      mouth[i+2]=front*bell(a/7.4)*bell((b+1.9)/2.98);
    }
    if(!envelope)continue;
    const core=bell(x/10.7);
    const support=envelope*unit;
    // The two flanks draw in while the small central tip is retained.
    const shoulder=1-.17*smooth((side-4)/9);
    const flank=.22*bell((side-6.9)/5.1)*smooth(side/5.1);
    const tilt=profile.asymmetry*Math.tanh(x/5.7)*bell((side-9)/10.5);
    const taper=x*profile.taper*(.63+.37*smooth(side/8))*smooth((20.5-side)/7.8);
    // A short flatter plane above the bony tip replaces the rounded bulge.
    const plane=profile.flatten*core*bell((y-4.7)/2.5)*smooth((z+1)/3);
    const edge=.17*core*bell(y/2.5);
    points.push({i,flank:support*(flank+tilt),up:support*shoulder,dx:-support*taper,
      shift:support*core,dz:support*(edge-plane)});
    weights[i]=envelope*smooth((7.1-y)/4.6)*smooth((z+7)/7)*(.14+.86*smooth((y-.15)/3.5));
    weights[i+1]=envelope*core;
  }
  const amount=diffuse(skin,weights,pressure,mouth);
  // A second rest-space field covers the lower jaw and the paired lip
  // margins. The same map at both sides of each seam keeps it welded.
  function field(mesh,inner=false){
    if(!mesh||!v2)return null;
    const source=mesh.m.mv,output=mesh.pos.array,rows=[];
    for(let i=0;i<source.length;i+=3){
      const x=(source[i]-cx)/unit,y=(source[i+1]-cy)/unit,z=(source[i+2]-cz)/unit;
      const radius=Math.abs(x),side=smooth((radius-2.6)/6.7);
      const arc=smooth((z+23)/13)*smooth((25-radius)/8)*smooth((14.4-y)/10.4);
      const flank=bell((radius-9.5)/7.4)*side;
      const mid=bell(x/11.6);
      const bias=Math.tanh(x/5.3);
      const taper=x*profile.draw*(.83+.17*side)*smooth((24-radius)/11);
      const u=(source[i]-lipX)/unit,v=(source[i+1]-lipY)/unit;
      const lip=lining?smooth((z+2.5)/5.5)*smooth((15-Math.abs(u))/5.7)*
        smooth((7-Math.abs(v))/3.9):0;
      const gather=lip*profile.gather,peak=bell((Math.abs(u)-8.7)/3.2);
      // The lining has eight rings. Only the wet border follows the
      // full contraction. The inner throat and dental arch stay fixed.
      const atten=inner?1-smooth(Math.floor(i*8/source.length)/5):1;
      const dx=arc*(-taper+.11*mid)-u*gather;
      const dy=arc*(profile.height*mid+profile.slope*flank*(.65+.74*bias))+
        lip*(.32*bell(u/5)*Math.tanh(v/2.65)-profile.corner*peak-.17);
      const dz=arc*mid*(.11*bell(y/2)-profile.fold*bell((y-4.4)/2.65))+
        lip*.16*bell(u/5);
      if(atten&&(dx||dy||dz))rows.push({i,dx:unit*dx*atten,dy:unit*dy*atten,dz:unit*dz*atten,
        pull:lip,drift:unit*arc*mid});
    }
    const prior=new Float32Array(rows.length*3);
    let used=false;
    return {
      restore(){
        if(!used)return;
        let j=0;
        for(const {i} of rows){
          output[i]=prior[j++];output[i+1]=prior[j++];output[i+2]=prior[j++];
        }
      },
      apply(load,slide,purse,raise){
        const dirty=used||!!load;
        used=!!load;
        if(used){
          let j=0;
          for(const {i,dx,dy,dz,drift,pull} of rows){
            prior[j++]=output[i];prior[j++]=output[i+1];prior[j++]=output[i+2];
            const drive=load*(1-.87*pull*(1-purse));
            output[i]+=drive*(dx+drift*slide);
            output[i+1]+=drive*(dy+drift*raise*1.35);
            output[i+2]+=drive*dz;
          }
        }
        if(inner&&dirty){
          mesh.pos.needsUpdate=true;
          mesh.g.computeVertexNormals();
          mesh.g.boundingSphere=mesh.g.boundingBox=null;
        }
        return dirty;
      }
    };
  }
  const pad=field(skin),rim=field(lining,true);
  const old=new Float32Array(3*points.length);
  let applied=false,pressed=false;
  function restore(){
    pad?.restore();rim?.restore();
    if(!applied)return;
    let j=0;
    for(const {i} of points){
      p[i]=old[j++];p[i+1]=old[j++];p[i+2]=old[j++];
    }
  }
  function apply(values){
    const {tone,lift,swing,lateral,load,purse,raise}=chinDrive(values,profile);
    amount.value=tone*profile.bounce;
    pressure.value=load*(profile.returnLight||0);
    if(!tone&&!applied&&!load&&!pressed)return;
    pressed=load>0;
    applied=tone>0;
    if(applied){
      let j=0;
      for(const {i,up,dx,shift,dz,flank} of points){
        old[j++]=p[i];old[j++]=p[i+1];old[j++]=p[i+2];
        p[i]+=tone*(dx*(1-.24*lateral)+swing*shift);
        p[i+1]+=tone*(up*lift+flank);
        p[i+2]+=tone*dz;
      }
    }
    const slide=(clip(values.jawRight)-clip(values.jawLeft))*1.18;
    pad?.apply(load,slide,purse,raise);rim?.apply(load,slide,purse,raise);
    pos.needsUpdate=true;
    g.computeVertexNormals();
    g.boundingSphere=g.boundingBox=null;
  }
  return {restore,apply};
}
