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
  return {tone,lift,swing,lateral};
}

function diffuse(skin,weights){
  const mat=skin.mat,amount={value:0};
  if(!mat)return amount;
  const coat=mat.onBeforeCompile,key=mat.customProgramCacheKey();
  const mask=skin.pos.clone();
  mask.array.set(weights);
  skin.g.setAttribute('chinWeights',mask);
  mat.customProgramCacheKey=()=>key+'-chin29';
  mat.onBeforeCompile=(shader,renderer)=>{
    coat.call(mat,shader,renderer);
    shader.uniforms.chinLoad=amount;
    shader.vertexShader='attribute vec3 chinWeights; varying vec3 chinBand;\n'+
      shader.vertexShader.replace('#include <begin_vertex>',
        '#include <begin_vertex>\nchinBand=chinWeights;');
    shader.fragmentShader='uniform float chinLoad; varying vec3 chinBand;\n'+
      shader.fragmentShader.replace('#include <opaque_fragment>',`
        // Feather the baked shadow under the chin and soften the fold
        // below the lip. Preserve the illuminated gradient on the cheeks.
        vec3 fill29=diffuseColor.rgb*vec3(1.04,1.07,1.09);
        float fade29=chinLoad*(chinBand.x+.33*chinBand.y);
        outgoingLight=mix(outgoingLight,fill29,clamp(fade29,0.,.8));
        outgoingLight+=chinLoad*(chinBand.x*vec3(.040,.035,.028)
          +chinBand.z*vec3(.251,.174,.141));
        #include <opaque_fragment>`);
  };
  mat.needsUpdate=true;
  return amount;
}

export function bindChin(skin,profile){
  if(!profile)return null;
  for(const [key,max] of Object.entries({lift:2,curlLift:1.2,taper:.18,flatten:.8,swing:2,bounce:.8,asymmetry:1.2})){
    if(profile.version!==1||!Number.isFinite(profile[key])||profile[key]<0||profile[key]>max)
      throw new Error('Invalid chin profile');
  }
  const {m,g,pos}=skin,base=m.mv,p=pos.array;
  if(base.length!==p.length||base.length<468*3)throw new Error('Missing face landmarks');
  const at=(i,k)=>base[3*i+k];
  const cx=at(152,0),cy=at(152,1),cz=at(152,2);
  const unit=(at(17,1)-cy)/12;
  if(!(unit>0))throw new Error('Invalid lower-face scale');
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
  const amount=diffuse(skin,weights);
  const old=new Float32Array(3*points.length);
  let applied=false;
  function restore(){
    if(!applied)return;
    let j=0;
    for(const {i} of points){
      p[i]=old[j++];p[i+1]=old[j++];p[i+2]=old[j++];
    }
  }
  function apply(values){
    const {tone,lift,swing,lateral}=chinDrive(values,profile);
    amount.value=tone*profile.bounce;
    if(!tone&&!applied)return;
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
    pos.needsUpdate=true;
    g.computeVertexNormals();
    g.boundingSphere=g.boundingBox=null;
  }
  return {restore,apply};
}
