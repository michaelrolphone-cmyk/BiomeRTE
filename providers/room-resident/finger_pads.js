// The authored hands have wrist bones. Joint edits bend the digits directly
// in the position buffer before skinning, so a wrist offset misses that bend.
// Locate the distal cap once in the bind pose and follow its skinned vertices.
function tipIndices(src,start,end,thumb){
  let lo=Infinity,hi=-Infinity;
  for(let i=start;i<end;i++){
    lo=Math.min(lo,src[3*i+1]);
    hi=Math.max(hi,src[3*i+1]);
  }
  if(!(hi>lo))return [];
  // In the neutral cast fingers point down. The thumb runs obliquely
  // across the palm, so use the actual digit axis to exclude the webbing.
  const edge=.12*(hi-lo);
  let dx=0,dy=0,dz=0,nx=0,ny=0,nz=0,n=0,m=0;
  for(let i=start;i<end;i++){
    const j=i*3,y=src[j+1];
    if(y<lo+edge){dx+=src[j];dy+=y;dz+=src[j+2];n++}
    if(y>hi-edge){nx+=src[j];ny+=y;nz+=src[j+2];m++}
  }
  dx=dx/n-nx/m;dy=dy/n-ny/m;dz=dz/n-nz/m;
  const along=i=>src[3*i]*dx+src[3*i+1]*dy+src[3*i+2]*dz;
  let low=Infinity,high=-Infinity;
  for(let i=start;i<end;i++){
    const v=along(i);
    low=Math.min(low,v);high=Math.max(high,v);
  }
  const cut=high-(thumb?.18:.15)*(high-low),ids=[];
  for(let i=start;i<end;i++)if(along(i)>=cut)ids.push(i);
  const count=Math.min(48,ids.length);
  return Array.from({length:count},(_,i)=>ids[Math.floor((i+.5)*ids.length/count)]);
}

export function createFingerPads(face,sim,list=sim?.list){
  const root=face?.root,hands=[];
  if(!root?.matrix||!root.position)return ()=>[];
  for(const {id,o,labels,source} of list||[]){
    if(!/^Surface_Hand[LR]\|\d+$/.test(id)||!o?.getVertexPosition)continue;
    const src=source??o.geometry.attributes.position.array,digits=[];
    let start=0;
    for(const [label,,count] of labels){
      if(/^(Thumb|Finger[0-3])\.[LR]$/.test(label)){
        const ids=tipIndices(src,start,start+count,label.startsWith('Thumb'));
        if(ids.length>=3)digits.push({id:label,ids});
      }
      start+=count;
    }
    if(digits.length)hands.push({o,digits});
  }
  const p=root.position.clone(),toFace=root.matrix.clone(),inverse=root.matrix.clone();
  return function sample(){
    const pads=[];
    inverse.copy(root.matrix).invert();
    for(const {o,digits} of hands){
      // face.render just wrote root.matrix. The world matrix still describes
      // the previous frame until the rest of the Room is drawn.
      toFace.identity();
      let node=o;
      while(node&&node!==root.parent&&node.visible){
        toFace.premultiply(node.matrix);
        node=node.parent;
      }
      if(node!==root.parent)continue;
      toFace.premultiply(inverse);
      for(const {id,ids} of digits){
        let x=0,y=0,z=0,r2=0;
        for(const i of ids){
          o.getVertexPosition(i,p).applyMatrix4(toFace);
          x+=p.x;y+=p.y;z+=p.z;r2+=p.lengthSq();
        }
        const n=ids.length;
        x/=n;y/=n;z/=n;
        const radius=Math.sqrt(r2/n-x*x-y*y-z*z);
        if(radius>0&&Number.isFinite(radius))pads.push({x,y,z,radius,id});
      }
    }
    return pads;
  };
}
