import {test} from 'node:test';
import assert from 'node:assert/strict';
import {brushPoint,fitPath,drawStrokes,mountBrush} from '../web/brush.js';

const rect={left:25,top:12,width:200,height:200};
const stroke=points=>({color:'#a02035',width:29,opacity:.75,points});

test('Brush aligns both full and detail crops with the same face texture',()=>{
  assert.deepEqual(brushPoint(125,112,rect),[512,512]);
  assert.deepEqual(brushPoint(-50,500,rect),[0,1023]);
  assert.deepEqual(brushPoint(125,112,rect,'Lips'),[512,712]);
  assert.deepEqual(brushPoint(125,112,rect,'Right eye'),[352,308]);
  assert.deepEqual(brushPoint(125,112,rect,'Left eye'),[672,308]);
});

test('Long strokes preserve endpoints and never exceed the style request budget',()=>{
  const points=Array.from({length:1200},(_,i)=>[1023,1022+i%2]);
  const previous=Array.from({length:63},()=>stroke([[1000,1011]]));
  const next=fitPath(previous,points);
  assert.equal(next.length,837);
  assert.deepEqual(next[0],points[0]);
  assert.deepEqual(next.at(-1),points.at(-1));
  const makeupStrokes=[...previous,stroke(next)];
  assert.ok(JSON.stringify({makeupStrokes}).length<=16384);
  assert.deepEqual(fitPath(makeupStrokes,points),[]);
  assert.deepEqual(fitPath([stroke(points.slice(0,900))],points),[]);
  assert.deepEqual(fitPath([stroke(points.slice(0,899))],points),[points[0]]);
});

function canvasContext(){
  return {
    log:[],save(){},restore(){},beginPath(){},moveTo(){},lineTo(){},
    translate(){},scale(){},drawImage(){},
    clearRect(...p){this.log.push(['clear',...p])},
    quadraticCurveTo(...p){this.log.push(['curve',...p])},
    stroke(){this.log.push(['stroke',this.globalCompositeOperation,this.globalAlpha])},
    arc(...p){this.log.push(['dot',...p])},fill(){this.stroke()}
  };
}

test('Brush replays smoothed paths, dots and erasure on a cleared transparent layer',()=>{
  const ctx=canvasContext();
  const line=stroke([[0,0],[12,12],[20,20]]);
  const erase={...stroke([[200,210]]),width:16,color:'erase',opacity:1};
  drawStrokes(ctx,[line,erase]);
  assert.deepEqual(ctx.log[0],['clear',0,0,1024,1024]);
  assert.deepEqual(ctx.log[1],['curve',12,12,16,16]);
  const layers=ctx.log.filter(e=>e[0]==='stroke'&&e[1]==='source-over');
  const coverage=1-layers.reduce((v,[,,a])=>v*(1-a),1);
  assert.ok(Math.abs(coverage-.75)<1e-8);
  assert.deepEqual(ctx.log.at(-2).slice(0,4),['dot',200,210,8]);
  assert.deepEqual(ctx.log.at(-1),['stroke','destination-out',1]);
  drawStrokes(ctx,[]);
  assert.deepEqual(ctx.log.at(-1),['clear',0,0,1024,1024]);
});

test('Brush loads the map on demand and commits only completed gestures, with undo and clear',async t=>{
  const nodes=[],saves=[];
  function createElement(tag){
    const el={tag,append(){},setAttribute(){},setPointerCapture(){},
      getContext:()=>canvasContext(),getBoundingClientRect:()=>rect};
    nodes.push(el);
    return el;
  }
  const prior={document:globalThis.document,Image:globalThis.Image,requestAnimationFrame:globalThis.requestAnimationFrame};
  t.after(()=>Object.assign(globalThis,prior));
  globalThis.document={createElement};
  globalThis.Image=class {naturalWidth=1024;naturalHeight=1024;async decode(){}};
  globalThis.requestAnimationFrame=fn=>{queueMicrotask(fn);return 1};
  const requests=[];
  const api=async path=>{requests.push(path);return {blob:async()=>new Blob()}};
  let state={makeupStrokes:[]};
  const send=async patch=>{saves.push(patch);state=patch;return true};
  const brush=mountBrush(createElement('div'),api,()=>state,send);
  assert.equal(requests.length,0);
  const panel=nodes.find(n=>n.tag==='details'),canvas=nodes.find(n=>n.tag==='canvas');
  const click=name=>nodes.find(n=>n.textContent===name).onclick();
  const point={clientX:125,clientY:112,pointerId:3,button:0,isPrimary:true,preventDefault(){}};
  panel.open=true;
  await panel.ontoggle();
  assert.deepEqual(requests,['/model/face.png']);
  assert.equal(canvas.hidden,false);
  canvas.onpointerdown(point);
  canvas.onpointercancel(point);
  canvas.onpointerup(point);
  assert.equal(saves.length,0);
  canvas.onpointerdown(point);
  canvas.onpointermove({...point,clientX:150});
  canvas.onpointerup({...point,clientX:170});
  assert.deepEqual(saves[0].makeupStrokes[0].points,[[512,512],[640,512],[742,512]]);
  click('Erase');canvas.onpointerdown(point);canvas.onpointerup(point);
  assert.equal(saves[1].makeupStrokes[1].color,'erase');
  click('Undo');assert.deepEqual(saves[2],saves[0]);
  click('Clear');assert.deepEqual(saves[3].makeupStrokes,[]);
  click('Undo');assert.deepEqual(saves[4],saves[0]);
  await Promise.resolve();
  brush.refresh(state);
  assert.equal(saves.length,5);
});
