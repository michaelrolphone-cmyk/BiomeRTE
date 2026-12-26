import {mountFit} from '../web/fit.js';
const state=window.fixtureState,requests=[];
const get=id=>document.getElementById(id);
const assert=(v,m)=>{if(!v)throw Error(m)};
try{
 state.wardrobe.LongFutureLook='AnEvenLongerFutureWardrobeNameWithoutAnyBreaks'.repeat(3);
 get('home').hidden=false;
 const fit=mountFit(async(path,opts)=>{requests.push({path,body:JSON.parse(opts.body)});return {json:async()=>({ok:true})}},()=>state,()=> 'room');
 fit.refresh();get('style-toggle').click();
 window.fixture={
   ready:true,
   check(width){
     assert(innerWidth===width,'viewport '+innerWidth+' != '+width);
     const buttons=[...get('outfits').querySelectorAll('button')],boxes=[];
     assert(buttons.length===30,'all outfits plus future long label');
     for(const b of buttons){
       const r=b.getBoundingClientRect(),label=b.querySelector('.choice-label'),l=label.getBoundingClientRect();
       assert(r.height>=44,'small touch target '+b.value);
       assert(l.left>=r.left&&l.right<=r.right+.5&&l.top>=r.top&&l.bottom<=r.bottom+.5,'label escapes '+b.value);
       assert(label.scrollWidth<=label.clientWidth+1,'horizontal text overflow '+b.value);
       assert(b.getAttribute('aria-label')===state.wardrobe[b.value],'full accessible label');
       for(const q of boxes)assert(!(Math.min(q.right,r.right)-Math.max(q.left,r.left)>.5&&Math.min(q.bottom,r.bottom)-Math.max(q.top,r.top)>.5),'overlap '+b.value);
       boxes.push(r);
     }
     assert(get('outfits').scrollWidth<=get('outfits').clientWidth+1,'outfit grid horizontal overflow');
     assert([...get('wardrobe-top').options].some(o=>o.value==='OatmealSweaterJeans'&&o.text==='Oatmeal ribbed sweater'),'top option missing');
     assert([...get('wardrobe-bottom').options].some(o=>o.value==='LagoonCropSkirt'&&o.text==='Navy pleated skirt'),'bottom option missing');
     assert(![...get('wardrobe-top').options].some(o=>o.value==='EclipseGymLeotard'),'one piece offered as top');
     return {width,buttons:buttons.length,tops:get('wardrobe-top').options.length,bottoms:get('wardrobe-bottom').options.length};
   },
   async choose(){
     get('wardrobe-top').value='OatmealSweaterJeans';get('wardrobe-bottom').value='LagoonCropSkirt';
     get('assist-items').click();await new Promise(r=>setTimeout(r,150));
     assert(requests.at(-1).path==='/api/style','native owner style route missing');
     assert(requests.at(-1).body.top==='OatmealSweaterJeans'&&requests.at(-1).body.bottom==='LagoonCropSkirt','wrong identity');
     return requests.at(-1);
   }
 };
}catch(e){document.documentElement.dataset.error=e.stack}
