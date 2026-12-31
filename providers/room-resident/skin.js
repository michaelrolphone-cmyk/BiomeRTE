// Match body albedo to the bare face once, before painting any cosmetics.
// Both face and body use Three's working linear RGB. The portrait canvas is sRGB.
// The packed kit and replay helper can be bundled independently.
const portraitKey=Symbol.for('room.portrait.complexion28');
const bound=new WeakSet();

function complexion(skin) {
  const pigment=skin.mat.color.clone();
  const image=skin.mat.map?.image;
  const ctx=image?.getContext?.('2d');
  if(!ctx)return pigment.setHex(0xe0bcae);
  pigment.setRGB(0,0,0);
  const sample=pigment.clone();
  // Two paired patches of lower cheek. Average both sides to cancel the
  // small ambient gradient in this atlas, away from lips, flush and jaw.
  const width=image.width,height=image.height;
  const side=Math.max(1,Math.round(width*.04));
  let n=0;
  for(const [u,v] of [[.326,.69],[.674,.69],[.345,.781],[.655,.781]]){
    const bytes=ctx.getImageData(Math.round(width*u-side*.5),Math.round(height*v-side*.5),side,side).data;
    for(let i=0;i<bytes.length;i+=4) {
      sample.setRGB(bytes[i]/255,bytes[i+1]/255,bytes[i+2]/255).convertSRGBToLinear();
      pigment.add(sample);n++;
    }
  }
  return pigment.multiplyScalar(1/n).multiply(skin.mat.color);
}

// Same specular and soft bounce as Silk face. Keep the directional term so
// planes still respond to room lighting. Grain moves with the rest surface.
function finish(material,profile,replay=false){
  if(bound.has(material))return;
  bound.add(material);
  material.roughness=profile.roughness;
  const previous=material.onBeforeCompile;
  material.onBeforeCompile=function(shader,renderer){
    previous.call(this,shader,renderer);
    shader.uniforms.skinReflect28={value:profile.reflect};
    if(!replay)shader.vertexShader='varying vec3 rest28;\n'+shader.vertexShader.replace('#include <begin_vertex>',
      '#include <begin_vertex>\n rest28=position;');
    shader.fragmentShader='uniform float skinReflect28;\n'+shader.fragmentShader
      .replace('#include <lights_physical_fragment>',`#include <lights_physical_fragment>
        material.specularColor *= skinReflect28;`)
      .replace('#include <opaque_fragment>',`
        outgoingLight=mix(outgoingLight,diffuseColor.rgb*vec3(1.028,.968,.950),.387);
        outgoingLight.b*=.988;
        #include <opaque_fragment>`);
    if(!replay)shader.fragmentShader='varying vec3 rest28;\n'+shader.fragmentShader
      .replace('#include <color_fragment>',`#include <color_fragment>
        vec3 cell28=fract(floor(rest28*4050.)*vec3(.1031,.1030,.0973));
        cell28+=dot(cell28,cell28.yzx+33.33);
        diffuseColor.rgb*=1.+.025*(fract((cell28.x+cell28.y)*cell28.z)-.5);`);
  };
  material.customProgramCacheKey=()=>replay?'hand28':'body28';
  material.needsUpdate=true;
}

export function bindSkin(face,sim,list,model) {
  const skin=face.objects[0];
  const profile={tone:complexion(skin),roughness:skin.mat.roughness,reflect:Math.min(.62,skin.m.spec*3.35)};
  skin.o.parent[portraitKey]=profile;
  const {r,g,b}=profile.tone;
  for(const {o,id} of list){
    // Whitelist skin only. Omit Surface_solid (studs), Arms_solid (bangles),
    // the old textured face and all textile materials, including the jersey.
    if(!/^(Surface(_(Head|Hand[LR]|Foot[LR]))?|Arms(_ArmR)?|Foundation|Skin[LR]|Covered[LR])\|0$/.test(id))continue;
    const material=Array.isArray(o.material)?o.material[0]:o.material;
    const {position,color:original,edgeSample}=o.geometry.attributes;
    if(!original||!material?.vertexColors||bound.has(material))continue;
    if(id==='Foundation|0'&&original!==edgeSample)continue;
    // Left and right limbs have separate accessors backed by shared bytes.
    // Detach before applying the calibration to prevent a second correction.
    const color=original.clone();
    o.geometry.setAttribute('color',color);
    if(original===edgeSample)o.geometry.setAttribute('edgeSample',color);
    const ear=id==='Surface_Head|0',hand=id.startsWith('Surface_Hand');
    const neck=id==='Surface|0';
    const leg=/^(Skin|Covered|Surface_Foot)/.test(id);
    // Original packed base colors are linear RGB bytes. Keep the shading
    // painted into the collar, ear folds and joints as relative multipliers.
    const [R,G,B]=ear?[169,83,56]:leg?[154,74,43]:[154,73,41];
    for(let i=0;i<color.count;i++){
      const x=position.getX(i),y=position.getY(i),z=position.getZ(i);
      const shadow=neck?Math.max(0,Math.min(1,(y-1.34)/.058)):0;
      const ao=1-.255*shadow*shadow*(3-2*shadow);
      const flush=ear ? .06 : hand ? .07*Math.max(0,Math.min(1,(.83-y)*10)) : 0;
      const fleck=Math.sin(170*x+245*z)*Math.sin(132*y-157*z)+.5*Math.sin(612*x-360*z+256*y);
      const v=ao*255*(1+.009*fleck);
      color.setXYZ(i,r*v*color.getX(i)/R,
        g*v*color.getY(i)/G*(1-flush+.006*fleck),
        b*v*color.getZ(i)/B*(1-flush*.83+.006*fleck));
    }
    color.needsUpdate=true;
    finish(material,profile);
  }
}

// The comparison hand is generated in face units each frame. Borrow the
// actor's neutral pigment while preserving its knuckle flush and nail beds.
export function bindReplaySkin(head,material){
  const profile=head[portraitKey];
  if(!profile)return material.color.clone().setHex(0xe0bcae);
  finish(material,profile,true);
  return profile.tone.clone();
}
