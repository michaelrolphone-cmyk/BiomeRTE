import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

// Keep the camera upload pending and run the actual source-renderer loop.
// A readout sent only on the next camera frame would deadlock here.
test('a pending image does not stall movement, grip feedback or hair measurements',async()=>{
  const src=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
  const advance=src.slice(src.indexOf('  function advance(){'),src.indexOf('  function draw(which,demand)'));
  const loop=src.slice(src.indexOf('  let capturing=false;'),src.lastIndexOf('\n}\nstart();'));
  const readings=[],clocks=[];
  let captures=0,steps=0,now=0;
  const ctx={console,AbortSignal,performance:{now:()=>now},replay:{expire(){},release(){}},
    s:null,drawn:null,body:{update(s){clocks.push(s.clock)},
      clothingFit:()=>({gripped:true,offsets:{waist:[-22,0]},held:false}),
      hairFit:()=>({style:'HairLoose',leftFront:10,rightFront:25,leftBack:15,rightBack:50})},
    room:{update(){}},setLens(){},phone:{},dress(){},pinchSteps:()=>[],clearScreen(){},
    lastEye:-10000,lastPhone:-10000,lastRevision:null,lastShutter:null,observerSize:640,
    async nextState(){ctx.s={silk:true,outfit:'Pink',action:'walk',actionId:'walk',
      roomRevision:'same',clock:now/1000,fitMotion:{id:'tug',progress:steps/10}}},
    async api(path,opts){readings.push([path,JSON.parse(opts.body)])},
    capture(){captures++;return new Promise(()=>{})},
    async wait(ms){if(++steps===10)throw Error('end of trial');now+=ms}};
  await assert.rejects(vm.runInNewContext('(async()=>{'+advance+loop+'})()',ctx),/end of trial/);
  assert.equal(captures,1);
  assert.equal(readings.length,10);
  assert.deepEqual(clocks,readings.map(([,r])=>r.clock));
  assert.equal(clocks.at(-1),.45);
  for(const [path,r] of readings){
    assert.equal(path,'/api/appearance');
    assert.equal(r.actionId,'walk');
    assert.equal(r.fitMotionId,'tug');
    assert.equal(r.gripped,true);
    assert.equal(r.hair.leftBack,15);
  }
});
