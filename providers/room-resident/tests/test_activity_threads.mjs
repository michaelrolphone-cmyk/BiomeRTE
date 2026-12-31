import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const js=fs.readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const html=fs.readFileSync(new URL('../web/index.html',import.meta.url),'utf8');
assert.match(html,/id="thought-streams"/);
const source=js.slice(js.indexOf('function renderThoughtStreams('),js.indexOf('function info(){'));
class Element {
  constructor(){this.children=[];this.textContent='';this.hidden=false;}
  append(...kids){this.children.push(...kids);}
  replaceChildren(...kids){this.children=kids;}
}
const root=new Element();
const context={document:{createElement:()=>new Element()},$:()=>root};
vm.createContext(context);vm.runInContext(source,context);
const threads=Array.from({length:4},(_,i)=>({slot:i+1,status:'thinking',attention:'Topic '+(i+1),started:Date.now()/1000,last:{intent:'Previous '+(i+1),action:'walk',result:'started'}}));
context.renderThoughtStreams({threads},false);
assert.equal(root.children.length,5);
for(let i=0;i<4;i++){
 const card=root.children[i+1];
 assert.equal(card.children[0].textContent,'Thread '+(i+1)+' · Thinking');
 assert.equal(card.children[1].textContent,'Topic '+(i+1));
 assert.match(card.children[3].textContent,new RegExp('Previous '+(i+1)));
}
threads[0].depth='quick';threads[0].reasoning=false;threads[1].depth='deep';threads[1].reasoning=true;threads[2].depth='critical';threads[2].reasoning=true;
context.renderThoughtStreams({threads},false);
assert.equal(root.children[1].children[0].textContent,'Thread 1 · Thinking · Quick (reasoning off)');
assert.equal(root.children[2].children[0].textContent,'Thread 2 · Thinking · Deep');
assert.equal(root.children[3].children[0].textContent,'Thread 3 · Thinking · Critical');
context.renderThoughtStreams({threads},true);
assert.equal(root.children[4].children[0].textContent,'Thread 4 · Paused');
context.renderThoughtStreams({},false);
assert.equal(root.hidden,true);
console.log('Four distinct activity threads render and update independently');
