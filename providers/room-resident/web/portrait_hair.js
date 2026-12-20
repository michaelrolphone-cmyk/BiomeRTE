import * as T from 'three';

// Older Portrait and Silk kits own their hair setup. Only the newer private
// runtime supplies both the ribbon material and the live fibre generator.
export function preparePortraitHair(kit,model,list,face){
  if(!kit.hairLight||!kit.surfaceFibres||!face?.root)return;

  const fromWorld={value:new T.Matrix4()},fromModel={value:new T.Matrix4()};
  const light={value:new T.Vector3()},tint={value:new T.Color()};
  const aim=new T.Vector3(),direct=new T.Color(),head=face.root;
  for(const part of list)if(part.k.startsWith('Hair')){
    part.col=part.o.material;
    kit.hairLight(part,fromWorld,light);
  }

  // The standalone player writes world positions. Room solves in the
  // character's local frame, then positions that frame in the bedroom.
  // Keep the atlas local for camera changes and offline capture.
  const fibres=new T.Group();
  fibres.name='Portrait hair detail';
  model.add(fibres);
  const update=kit.surfaceFibres(list,fibres,fromModel,light);
  for(const mesh of fibres.children){
    const mat=mesh.material;
    mat.vertexShader=mat.vertexShader.replace(/\bviewMatrix\b/g,'modelViewMatrix');
    mat.uniforms.roomHairTint=tint;
    mat.fragmentShader='uniform vec3 roomHairTint;\n'+mat.fragmentShader.replace(
      '#include <colorspace_fragment>',
      'gl_FragColor.rgb*=roomHairTint;\n#include <tonemapping_fragment>\n#include <colorspace_fragment>');
    // The float atlas is a uniform, not one of the material map slots
    // visited by releaseSkin. A cast swap must release its GPU allocation.
    const atlas=mat.uniforms.atlas24.value;
    mat.addEventListener('dispose',()=>atlas.dispose());
  }

  let windowLight,ambient,scene;
  return ()=>{
    // The model is only attached to Locomotion after the kit has loaded.
    if(!scene){
      scene=model;
      while(scene.parent)scene=scene.parent;
      scene.traverse(o=>{
        if(o.isDirectionalLight&&o.name==='window')windowLight=o;
        if(o.isHemisphereLight)ambient=o;
      });
    }
    fromModel.value.copy(head.matrix).invert();
    fromWorld.value.multiplyMatrices(model.matrixWorld,head.matrix).invert();
    if(windowLight){
      windowLight.getWorldPosition(light.value);
      light.value.sub(windowLight.target.getWorldPosition(aim));
    }else light.value.set(-1,1,1);
    light.value.transformDirection(fromWorld.value);

    // The strand pass is a ShaderMaterial. Follow the daylight controls
    // used by the room's standard materials, including a dark bedroom.
    if(windowLight&&ambient){
      tint.value.copy(ambient.color).multiplyScalar(.4*ambient.intensity)
        .add(direct.copy(windowLight.color).multiplyScalar(.18*windowLight.intensity));
    }
    update(true);
  };
}
