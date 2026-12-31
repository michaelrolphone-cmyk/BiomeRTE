// College-bedroom inventory. Every visible assembly is registered through
// the same native object catalog, independently transformed and graspable.
// Shape describes actual geometry only; no simulated electronics, opening,
// drinking, wearing or other behavior is implied by its mesh.
import * as THREE from 'three';

export function buildCollegeInventory(catalog,root,{item,box,oval,cylinder,rod,line,part}){
  const wood=0xc19a75,ash=0xdfc5a8,cream=0xf1e4d5,paper=0xfff5df,
        navy=0x334e61,teal=0x527c78,ink=0x333b43,rose=0xb97c7f,metal=0x9fa7a9;
  function torus(p,x,y,z,r,t,c,flat=false){
    const o=part(p,new THREE.TorusGeometry(r,t,8,28),c,x,y,z);
    if(flat)o.rotation.x=Math.PI/2;
    return o;
  }
  for(const [id,entry] of Object.entries(catalog)){
    // This factory owns only model-described assemblies; custom assemblies
    // (for example the physically modeled hairbrush) share the capture version
    // but are constructed by their own renderer.
    if(entry.inventoryVersion!=='college-v1'||!entry.model)continue;
    const [w,h,d]=entry.size,p=item(id,root,...entry.center);
    switch(entry.model){
      case 'desk':
      case 'side_table': {
        const top=.045,leg=.038;
        box(p,0,h/2-top/2,0,w,top,d,ash,.012);
        for(const x of [-1,1])for(const z of [-1,1]){
          box(p,x*(w/2-.042),-top/2,z*(d/2-.035),leg,h-top,leg,wood,.008);
        }
        if(entry.model==='desk'){
          box(p,0,h/2-.086,d/2-.04,w-.084,.075,.033,wood,.006);
        }else{
          box(p,0,-h/2+.095,0,w-.083,.032,d-.07,wood,.005);
        }
        break;
      }
      case 'chair': {
        const seatY=-.012,seatH=.064;
        box(p,0,seatY,0,w,d*.0+seatH,d,teal,.027);
        const legH=h/2+seatY-seatH/2;
        for(const x of [-1,1])for(const z of [-1,1]){
          rod(p,[x*(w/2-.038),-h/2+.012,z*(d/2-.038)],
                [x*(w/2-.052),-h/2+legH,z*(d/2-.052)],.014,wood);
        }
        for(const x of [-1,1]){
          rod(p,[x*(w/2-.055),seatY,-d/2+.034],[x*(w/2-.055),h/2-.11,-d/2+.034],.017,wood);
        }
        box(p,0,h/2-.13,-d/2+.033,w-.035,.26,.066,teal,.022);
        break;
      }
      case 'laptop':
        box(p,0,-.006,0,w,.016,d,metal,.008);
        box(p,0,.008,0,w-.003,.012,d-.003,0x6c777d,.006);
        box(p,0,-.001,d/2-.006,w-.035,.006,.009,ink,.002);
        // Closed lid and hinge; no fake display or active keyboard.
        box(p,0,.002,-d/2+.008,w*.70,.011,.016,ink,.004);
        break;
      case 'book': {
        const cover=.004;
        box(p,0,-h/2+cover/2,0,w,cover,d,navy,.002);
        box(p,0,h/2-cover/2,0,w,cover,d,navy,.002);
        box(p,.004,0,0,w-.012,h-cover*2,d-.012,paper,.001);
        box(p,-w/2+.004,0,0,.008,h,d,navy,.002);
        box(p,.023,h/2+.0001,-.038,w*.61,.0003,.025,0xd7c5a8);
        box(p,.023,h/2+.0001,.00,w*.42,.0003,.007,0xd7c5a8);
        break;
      }
      case 'notebook':
        box(p,0,-h/2+.002,0,w,.004,d,rose,.002);
        box(p,0,0,0,w-.009,h-.008,d-.008,paper,.002);
        box(p,0,h/2-.002,0,w,.004,d,rose,.002);
        for(let i=0;i<11;i++){
          const z=(i-5)*d/12;
          const ring=torus(p,-w/2+.008,0,z,.010,.0014,metal);
          ring.rotation.y=0;
        }
        break;
      case 'pen': {
        const barrel=cylinder(p,0,0,-.004,w/2,d-.022,navy,w/2,undefined,12);
        barrel.rotation.x=Math.PI/2;
        const tip=cylinder(p,0,0,d/2-.009,.001,d*.12,metal,w*.40,undefined,12);
        tip.rotation.x=Math.PI/2;
        box(p,0,.004,-.039,.008,.004,.044,metal,.001);
        break;
      }
      case 'headphones':
        for(const side of [-1,1]){
          oval(p,side*(w/2-.030),0,.04,.060,h,.086,ink);
          oval(p,side*(w/2-.031),h/2-.010,.04,.051,.019,.074,0x515a5d);
        }
        line(p,[[-w/2+.027,0,.001],[-w*.38,0,-d*.23],[-w*.20,0,-d/2+.01],
          [0,0,-d/2+.008],[w*.20,0,-d/2+.01],[w*.38,0,-d*.23],[w/2-.027,0,.001]],.009,ink);
        break;
      case 'charger':
        box(p,0,0,-d/2+.023,w-.01,h,.046,cream,.008);
        for(let i=0;i<3;i++)torus(p,0,-h/2+.005,.020,.026-i*.005,.0022,ink,true);
        box(p,.028,-h/2+.006,.038,.018,.011,.018,metal,.002);
        break;
      case 'mug':
        cylinder(p,-.019,0,0,.043,h,cream,.034);
        cylinder(p,-.019,h/2-.002,0,.036,.004,0x534b41,.036);
        torus(p,.029,.006,0,.025,.009,cream);
        break;
      case 'postcard':
        box(p,0,0,.004,w,h,.017,wood,.004);
        box(p,0,0,-.006,w-.014,h-.014,.004,paper,.002);
        box(p,0,.016,-.009,w-.025,.052,.0015,0x82a19b);
        oval(p,.024,.031,-.010,.023,.023,.002,0xf0bd7f);
        box(p,0,-.022,-.009,w-.025,.041,.0015,0xc18169);
        rod(p,[0,h/2-.023,.014],[0,-h/2+.006,d/2-.005],.005,wood);
        break;
      case 'backpack':
        box(p,0,-.020,-.015,w,h-.04,d-.055,navy,.048);
        box(p,0,-.078,d/2-.039,w*.78,h*.43,.078,0x486477,.031);
        line(p,[[-w*.32,.026,d/2-.004],[0,.045,d/2-.002],[w*.32,.026,d/2-.004]],.0025,metal);
        for(const side of [-1,1])line(p,[[side*.078,.15,-d/2+.006],[side*.12,.05,-d/2+.004],[side*.105,-.13,-d/2+.008]],.014,ink);
        line(p,[[-.050,h/2-.043,-.024],[-.035,h/2-.006,-.024],[.035,h/2-.006,-.024],[.050,h/2-.043,-.024]],.006,ink);
        break;
      case 'hamper':
        box(p,0,-.015,0,w-.01,h-.03,d-.01,0xc9ae86,.030);
        box(p,0,h/2-.016,0,w,.032,d,wood,.016);
        for(let i=0;i<9;i++){
          const y=-h/2+.042+i*(h-.08)/9;
          box(p,0,y,d/2-.003,w-.067,.006,.006,0xa48462,.002);
          box(p,0,y,-d/2+.003,w-.067,.006,.006,0xa48462,.002);
        }
        for(const side of [-1,1])box(p,side*(w/2-.005),.16,0,.010,.030,.10,0x7b6049,.004);
        break;
      case 'bottle':
        cylinder(p,0,-.017,0,w/2,h-.034,teal,w/2-.004);
        cylinder(p,0,h/2-.017,0,w*.43,.034,ink,w*.43);
        cylinder(p,0,-.045,0,w/2+.0001,.012,0xc1d6cf,w/2+.0001);
        break;
      case 'pouch':
        box(p,0,0,0,w,h,d,rose,.018);
        line(p,[[-w/2+.012,h/2-.003,0],[0,h/2-.002,0],[w/2-.012,h/2-.003,0]],.002,metal);
        box(p,w/2-.008,h/2-.006,.008,.012,.007,.018,metal,.002);
        break;
      case 'comb':
        box(p,-w/2+.008,0,0,.016,h,d,0x815c47,.003);
        for(let i=0;i<13;i++)box(p,.005,0,-d/2+.007+i*(d-.014)/12,w-.012,h*.75,.0045,0x815c47,.002);
        break;
      case 'hair_tie':
        torus(p,0,0,0,w/2-.006,.006,ink,true);
        break;
      case 'clip':
        for(const side of [-1,1]){
          box(p,side*.014,.006,0,.028,.022,d,0xbe956d,.008);
          for(let i=0;i<3;i++)box(p,side*.018,-.011,(i-1)*.013,.012,.014,.006,0xbe956d,.002);
        }
        rod(p,[0,0,-d/2],[0,0,d/2],.002,metal);
        break;
      case 'lotion':
        box(p,0,-.010,0,w,h-.02,d,cream,.012);
        cylinder(p,0,h/2-.010,0,w*.36,.020,teal,w*.36);
        box(p,0,-.027,d/2+.0001,w*.64,.025,.0004,0xa0b8ae);
        break;
      case 'towel':
        for(let i=0;i<3;i++)box(p,0,-h/2+(i+.5)*h/3,0,w,h/3,d,0xddd3c4,.008);
        for(const y of [-h/2+.017,h/2-.012])box(p,0,y,d/2-.0002,w-.032,.004,.0006,0xc2b5a5);
        break;
      default:throw Error('Unknown college inventory model '+entry.model);
    }
  }
}
