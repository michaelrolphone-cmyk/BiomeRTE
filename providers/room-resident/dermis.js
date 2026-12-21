// The neutral scan already includes standing gravity. Model the change
// in load as the head rotates. A captured camera can move independently
// of the subject, so playback may supply gravity directly in head space.
const ease=t=>t<=0?0:t>=1?1:t*t*(3-2*t);
const bell=x=>Math.exp(-x*x);
const upright=[0,-1,0];
export function headGravity(root,override){
  let x,y,z;
  if((Array.isArray(override)||ArrayBuffer.isView(override))&&override.length===3){
    [x,y,z]=override;
  }else{
    // The face solver just wrote this local matrix. Its parent is the
    // yaw-only room frame, and matrixWorld still holds the previous pose.
    const m=root?.matrix?.elements;
    if(!m)return upright;
    x=-m[1]/Math.hypot(m[0],m[1],m[2]);
    y=-m[5]/Math.hypot(m[4],m[5],m[6]);
    z=-m[9]/Math.hypot(m[8],m[9],m[10]);
  }
  if(!Number.isFinite(x)||!Number.isFinite(y)||!Number.isFinite(z))return upright;
  const length=Math.hypot(x,y,z);
  return length>1e-8&&Number.isFinite(length)?[x/length,y/length,z/length]:upright;
}

export function bindDermis({m,pos,g},root){
  const base=m.mv,output=pos.array;
  if(base.length!==output.length||base.length<468*3)throw Error('Missing facial surface');
  const at=(i,k)=>base[3*i+k];
  const scale=(at(17,1)-at(152,1))/12;
  if(!(scale>0&&Number.isFinite(scale)))throw Error('Invalid dermis scale');
  const cx=.5*(at(61,0)+at(291,0)),cy=at(152,1),cz=at(152,2);
  const eyes=(Math.min(at(33,1),at(263,1))-cy)/scale;
  const lipY=(at(13,1)-cy)/scale;
  const lipWidth=.5*Math.abs(at(291,0)-at(61,0))/scale;
  const rows=[];
  // Rest-space support keeps the mouth seam, eyelids, nasal bridge,
  // chin tip and scalp pinned through jaw rotation and expression edits.
  for(let i=0;i<base.length;i+=3){
    const x=(base[i]-cx)/scale,y=(base[i+1]-cy)/scale,z=(base[i+2]-cz)/scale;
    const side=Math.abs(x),lip=Math.abs(y-lipY);
    const border=ease((eyes-y-3)/6)*ease((y-3)/9)*ease((z+29)/12)*ease((side-6)/8);
    const free=border*(1-ease((lipWidth+6-side)/5)*ease((10-lip)/4));
    if(!free)continue;
    // The cheek and lower jaw have different support. A rounded normal
    // field shared across texture seams lets more tissue slide along the
    // surface than into the skull. The bony rim moves much less.
    const cheek=bell((side-17)/10)*bell((y-23)/7.5);
    const jaw=bell((side-18)/9)*bell((y-15)/7);
    const weight=scale*free*(.80*cheek+.54*jaw);
    const nx=x/27,ny=(y-28)/39,nz=(z+25)/33;
    const shear=.16/(nx*nx+ny*ny+nz*nz);
    rows.push({i,weight,nx,ny,nz,shear,release:.38+.47*jaw});
  }
  const saved=new Float32Array(3*rows.length);
  let active=false;
  function restore(){
    if(!active)return;
    let j=0;
    for(const {i} of rows){
      output[i]=saved[j++];output[i+1]=saved[j++];output[i+2]=saved[j++];
    }
  }
  function apply(state={}){
    const [dx,gy,dz]=headGravity(root,state.headGravity),dy=1+gy;
    const strength=Number.isFinite(state.dermisStrength)?Math.max(0,Math.min(1.5,state.dermisStrength)):1;
    // Ignore tiny idle sways and smoothly engage by about 20 degrees.
    const gain=strength*ease((dy-.004)/.056);
    if(!active&&!gain)return;
    active=!!gain;
    if(active){
      let j=0;
      for(const {i,weight,nx,ny,nz,shear,release} of rows){
        saved[j++]=output[i];saved[j++]=output[i+1];saved[j++]=output[i+2];
        const up=dy*release,pressure=shear*(dx*nx+up*ny+dz*nz),w=gain*weight;
        output[i]+=w*(dx-nx*pressure);
        output[i+1]+=w*(up-ny*pressure);
        output[i+2]+=w*(dz-nz*pressure);
      }
    }
    pos.needsUpdate=true;
    g.computeVertexNormals();
    g.boundingBox=g.boundingSphere=null;
  }
  return {restore,apply};
}
