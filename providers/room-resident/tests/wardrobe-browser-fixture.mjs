import {mountFit} from '../web/fit.js';
const state=window.fixtureState,requests=[];
const views=window.fixtureWardrobeStates;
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
     assert(get('outfits').scrollWidth<=get('outfits').clientWidth+1,'outfit grid horizontal overflow');for(const input of document.querySelectorAll('#wardrobe-fit-scale input[type=number]'))assert(!input.hasAttribute('min')&&!input.hasAttribute('max')&&input.step==='any','artificial sizing bounds');
     assert([...get('wardrobe-top').options].some(o=>o.value==='OatmealSweaterJeans'&&o.text==='Oatmeal ribbed sweater'),'top option missing');
     assert([...get('wardrobe-bottom').options].some(o=>o.value==='LagoonCropSkirt'&&o.text==='Navy pleated skirt'),'bottom option missing');
     assert(![...get('wardrobe-top').options].some(o=>o.value==='EclipseGymLeotard'),'one piece offered as top');
     for(const b of document.querySelectorAll('[data-fit-scale]')){const row=b.parentElement,r=row.getBoundingClientRect(),u=b.getBoundingClientRect(),i=row.querySelector('input').getBoundingClientRect();if(r.height>0)assert(u.height>=44&&u.right<=r.right+1&&i.width>40&&i.right<=u.left,'scale control layout '+b.dataset.fitScale+' '+b.dataset.fitAxis+' '+i.width);}
     return {width,buttons:buttons.length,tops:get('wardrobe-top').options.length,bottoms:get('wardrobe-bottom').options.length};
   },
   selection(){
     for(const [outfit,items] of Object.entries(views)){
       state.outfit=outfit;state.wardrobeItems=items;state.wardrobeFit=window.fixtureFitStates?.[outfit];fit.refresh();
       if(state.wardrobeFit){const v=state.wardrobeFit;assert(get('fit-scale-top-row').hidden===(v.top===null),'wrong top sizing visibility');assert(get('fit-scale-bottom-row').hidden===(v.bottom===null),'wrong bottom sizing visibility');assert(get('fit-scale-outfit').value===String(v.whole??''),'wrong whole size');assert(get('wardrobe-scale-effective').textContent.includes('Effective width / length / depth:'),'missing effective sizing');if(v.effectiveDimensions.top)assert(get('wardrobe-scale-effective').textContent.includes('Top '+Number(v.effectiveDimensions.top.width.toPrecision(6))+'×'),'wrong effective top');assert(get('fit-default-outfit').hidden===!v.onePiece,'whole article defaults visibility');}
       for(const slot of ['top','bottom']){const menu=get('wardrobe-'+slot);assert(menu.value===(items.onePiece?'':items[slot]),'worn identity '+outfit+' '+slot);if(items.onePiece)assert(menu.selectedOptions[0].textContent.includes(items.label),'whole outfit not identified')}
       assert(get('assist-items').disabled===items.onePiece,'whole replacement requires explicit pieces');
     }
     return Object.keys(views);
   },
   async scale(){
     const outfit='HarborTankJeans';state.outfit=outfit;state.wardrobeItems=views[outfit];state.wardrobeFit=window.fixtureFitStates[outfit];fit.refresh();
     for(const [scope,scale] of [['top',1.2],['bottom',.9],['outfit',1.35]]){get('fit-scale-'+scope).value=String(scale);document.querySelector('[data-fit-scale='+scope+']:not([data-fit-axis])').click();await new Promise(r=>setTimeout(r,150));const q=requests.at(-1);assert(q.path==='/api/style'&&q.body.action==='fit_scale'&&q.body.scope===scope&&q.body.scale===scale&&q.body.outfit===outfit,'native scale request');}
     get('fit-scale-top-length').value='1.35';document.querySelector('[data-fit-scale=top][data-fit-axis=length]').click();await new Promise(r=>setTimeout(r,150));
     assert(requests.at(-1).body.axis==='length'&&requests.at(-1).body.scale===1.35,'axis request');
     for(const operation of ['save','restore']){document.querySelector('[data-fit-default=top][data-fit-operation='+operation+']').click();await new Promise(r=>setTimeout(r,150));assert(requests.at(-1).body.action==='fit_default'&&requests.at(-1).body.operation===operation,'default request');}
     const anchor=get('fit-body-anchor');assert(anchor.checked,'anchoring initially enabled');anchor.click();await new Promise(r=>setTimeout(r,150));assert(requests.at(-1).body.action==='fit_anchor'&&requests.at(-1).body.enabled===false,'anchor off request');anchor.click();await new Promise(r=>setTimeout(r,150));assert(requests.at(-1).body.enabled===true,'anchor on request');return requests.slice(-8);
   },
   async choose(){
     get('wardrobe-top').value='OatmealSweaterJeans';get('wardrobe-bottom').value='LagoonCropSkirt';
     get('wardrobe-top').dispatchEvent(new Event('change'));get('wardrobe-bottom').dispatchEvent(new Event('change'));
     get('assist-items').click();await new Promise(r=>setTimeout(r,150));
     assert(requests.at(-1).path==='/api/style','native owner style route missing');
     assert(requests.at(-1).body.top==='OatmealSweaterJeans'&&requests.at(-1).body.bottom==='LagoonCropSkirt','wrong identity');
     return requests.at(-1);
   }
 };
}catch(e){document.documentElement.dataset.error=e.stack}
