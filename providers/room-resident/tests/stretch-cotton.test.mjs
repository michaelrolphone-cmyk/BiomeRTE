import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from 'three';
import {buildBody} from '../web/body.js';
import {loadRig} from '../train_movement.mjs';

// RMS second difference along the material, measured in millimetres.
// Compare like cuts only. Each row pitch and its baseline are specific
// to the owner's enrolled patterns. Opposite straps must pass separately.
function bend(p,first,n,width){
  let total=0;
  for(let i=first+width;i<first+n-width;i++){
    for(let a=i*3;a<i*3+3;a++)
      total+=(p[a-3*width]+p[a+3*width]-2*p[a])**2;
  }
  return 1000*Math.sqrt(total/(n-2*width));
}

test('stretch panels and both straps stay smooth after gravity settles',
  {skip:!process.env.PORTRAIT_PACK},async t=>{
    const {gltf,kit,physics}=await loadRig(process.env.PORTRAIT_PACK);
    let sim,time=1;
    class Observed extends kit.Mechanics{
      constructor(...args){super(...args);sim=this}
    }
    const body=buildBody(new T.Scene());
    await body.loadPortrait(gltf,physics,{...kit,Mechanics:Observed});
    // Limits below the previous free drape but above the residual bend
    // from wrapping the body. Include the two separate Pink mesh pieces.
    for(const [outfit,label,pitch,limit,tapePitch,tapeLimit] of [
      ['Pink','Camisole',113,.39,13,2.7],
      ['Ivory','Ivory tank',57,1.35,7,6.9],
      ['Berry','Ruched cotton',81,.85,11,3.3],
      ['Stripe','Cotton singlet',81,.98,11,2.9],
      ['Sport','Studio jersey',56,3.2],
      ['Studio','Studio jersey',112,1.9],
      ['Swim','Halter front and lined sides',85,.9,13,1.2],
      ['Blush','Pullover body',112,1.55]
    ]){
      for(let frame=0;frame<9;frame++)
        body.update({outfit,action:'wait',silk:true},time+=1/30);
      let panels=0,tapes=0;
      for(const item of sim.list){
        if(!item.cloth||!item.o.visible||!item.freeWorld)continue;
        const g=item.o.geometry;
        let first=0;
        for(const [name,,n] of item.labels){
          const tape=/^(Strap|Shoulder tape)/.test(name);
          if(name===label||tape){
            if(tape)tapes++;else panels++;
            const width=tape?tapePitch:pitch;
            assert.equal(n%width,0);
            const actual=bend(g.attributes.position.array,first,n,width);
            t.diagnostic(outfit+' '+name+' '+actual.toFixed(2)+' mm');
            assert.ok(actual>0&&actual<(tape?tapeLimit:limit),outfit+' '+name);
            assert.ok(g.index.count>.95*g.userData.garmentPattern.length,'lost panel on '+outfit);
          }
          first+=n;
        }
      }
      assert.equal(panels,1);
      assert.equal(tapes,tapePitch?2:0);
    }
  });
