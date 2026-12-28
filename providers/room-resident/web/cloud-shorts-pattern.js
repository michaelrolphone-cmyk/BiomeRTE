// CloudSweaterShorts / Blush lower. Dimensions in metres, warp along u.
// Draft with separate front/back rise and seat allowance. Section curves
// locate the unrelaxed cut for dressing only. No body bindings survive.
const PI = Math.PI, lerp = (a, b, t) => a + t * (b - a);
const blend = (a, b, t) => a.map((x, i) => lerp(x, b[i], t));
const range = n => Array.from({length:n}, (_, i) => i);
const dist = (a,b) => Math.hypot(...a.map((x,i)=>x-b[i]));
const arcLength = (a,w=1,d=1) => a.reduce((sum,p,i) => i ?
  sum+Math.hypot(w*(p[0]-a[i-1][0]),d*(p[2]-a[i-1][2])) : 0,0);
function arc(section, a, b, gap, n) {
  return range(n+1).map(i => {
    // Use the same number at both sides of a centre or leg join. The
    // floating point sines at -pi and pi need not be identical.
    let theta=i===0?a:i===n?b:lerp(a,b,i/n);
    if(theta===-PI)theta=PI;
    if(Math.abs(theta)===1.5*PI)theta=-Math.sign(theta)*PI/2;
    return section.point(theta,gap);
  });
}
function resample(curve, n) {
  const lengths=[0];
  for(let i=1;i<curve.length;i++) lengths.push(lengths.at(-1)+dist(curve[i-1],curve[i]));
  const points=[curve[0]];
  for(let j=1,k=1;j<n;j++){
    const s=j*lengths.at(-1)/n;
    while(lengths[k]<s) k++;
    points.push(blend(curve[k-1],curve[k],(s-lengths[k-1])/(lengths[k]-lengths[k-1])));
  }
  points.push(curve.at(-1));
  return points;
}
// Roll from a two-leg cross section to one open waist. Route the free
// cloth around the convex support between a centre seam and its outseam.
function support(curve,sign) {
  const p=[];
  for(const c of curve){
    while(p.length>=2){
      const a=p.at(-2),b=p.at(-1);
      if(sign*((b[0]-a[0])*(c[2]-b[2])-(b[2]-a[2])*(c[0]-b[0])) < -1e-13)break;
      p.pop();
    }
    p.push(c);
  }
  return p;
}
const region = side => side<0?'left':'right';
function gapAt(body,y){
  const l=body.section(y,'left'),r=body.section(y,'right');
  if(l.ring&&r.ring)
    return Math.min(...r.ring.map(p=>p[0]))-Math.max(...l.ring.map(p=>p[0]));
  return r.point(-PI/2,0)[0]-l.point(PI/2,0)[0];
}
function splitHeight(body,lo,hi){
  const enough=y=>gapAt(body,y)>.006;
  if(!enough(lo))throw RangeError('Insufficient two-leg clearance at shorts opening');
  for(let k=0;k<18;k++){
    const mid=(lo+hi)/2;
    if(enough(mid))lo=mid;else hi=mid;
  }
  return lo;
}
function grid(id, curves, widths, drops, sign, material){
  const n=curves[0].length-1, cols=n+1;
  const p=curves.flat(),uv=[],faces=[];
  for(let i=0;i<curves.length;i++)for(let j=0;j<=n;j++){
    uv.push([drops[i],sign*(j/n-1)*widths[i]]);
    if(!i||!j)continue;
    const d=i*cols+j,b=d-1,c=d-cols,a=c-1;
    // Use the shorter material diagonal through strongly tapered cuts.
    // This leaves the seam notches, grain, area and triangle count intact.
    if(dist(uv[b],uv[c])<dist(uv[a],uv[d])){
      if(sign===1)faces.push([a,b,c],[b,d,c]);
      else faces.push([a,c,b],[b,c,d]);
    }else if(sign===1)faces.push([a,b,d],[a,d,c]);
    else faces.push([a,d,b],[a,c,d]);
  }
  return {id,p,uv,faces,material};
}
// A warp tape spans local hollows. Fair the dressing loft a bounded
// distance within the opening clearance. End rows stay fixed during
// drafting only. This changes neither the cut metric nor runtime forces.
function fair(rows,first,last,budget=.0025) {
 const raw=rows.map(line=>line.map(p=>p.slice()));
 const n=rows[0].length-1;
 for(let k=0;k<20;k++)for(let i=first+1;i<last;i++) {
   const a=rows[i-1],b=rows[i],c=rows[i+1], t=(a[0][1]-b[0][1])/(a[0][1]-c[0][1]);
   for(let j=0;j<=n;j++){
     const q=b[j],r=raw[i][j];
     let x=lerp(a[j][0],c[j][0],t)-r[0], z=lerp(a[j][2],c[j][2],t)-r[2];
     // Longer rows span more of a convex body section. Leave room for
     // that chord even when the row endpoints both clear the section.
     const limit=Math.min(budget,.000010/(a[j][1]-c[j][1]));
     const w=limit/Math.max(limit,Math.hypot(x,z));
     q[0]=r[0]+w*x;q[2]=r[2]+w*z;
   }
 }
}
export function cloudShorts({body,axes=[1,1,1],source}) {
  const {waistY,hemY,bandHeight,columns,rows}=source;
  if(![waistY,hemY,bandHeight,columns,rows].every(Number.isFinite)||
      !(waistY>hemY && bandHeight>0 && columns>=4 && rows>=3)||
      axes.length!==3||!axes.every(x=>Number.isFinite(x)&&x>0))
    throw RangeError('Invalid Cloud shorts measurements or grade');
  const [width,length,depth]=axes;
  const top=waistY-bandHeight, bottom=waistY-length*(waistY-hemY);
  const split=splitHeight(body,bottom,Math.min(top,body.crotchY??top));
  const rise=split-Math.min(.07,(split-bottom)*.45);
  if(top<=split||rise-bottom<.014)
    throw RangeError('Requested length cannot enclose the measured rise and turnback');
  const n=Math.max(12,Math.ceil(columns/2)), cols=n+1;
  const pitch=Math.min(.006,(waistY-hemY)/rows);
  const count=h=>Math.max(2,Math.ceil(h/pitch));
  const bandRows=Math.max(source.bandRows-1||0,count(bandHeight)),upperRows=count(top-split);
  const saddleRows=count(Math.max(split-rise,body.section(rise,'hip').rz));
  const legRows=Math.max(count(rise-bottom-.009),rows-1-upperRows-saddleRows), crotch=upperRows+saddleRows;
  const hemRow=crotch+legRows, last=hemRow+2;
  const row=i=>range(cols).map(j=>cols*i+j);
  const edge=(j,from,to)=>range(to-from+1).map(i=>(from+i)*cols+j);
  const panels=[], seams=[], cuts=new Map();
  const sew=(name,a,ai,b,bi,options)=>seams.push({name,a:[a.id,ai],b:[b.id,bi],...options});
  const gap=y=>{
    const available=gapAt(body,y);
    if(available<.005) throw RangeError('Insufficient medial clearance for both leg cuttings');
    return Math.min(.0045,.39*available);
  };
  const saddle=(()=>{
    const l=body.section(rise,'left').point(PI/2,0);
    const r=body.section(rise,'right').point(-PI/2,0);
    return blend(l,r,.5);
  })();
  for(const side of [-1,1]) for(const face of [1,-1]){
    const key=(side<0?'left':'right')+'-'+(face===1?'front':'back');
    const sign=side*face, theta=face===1?0:side*PI;
    const outside=side*PI/2,inside=face===1?-side*PI/2:side*3*PI/2;
    const hip=(y,g)=>arc(body.section(y,'hip'),theta,outside,g,2*n);
    const leg=(y,g)=>arc(body.section(y,region(side)),inside,outside,g,2*n);
    const belt=[],beltW=[],beltD=[];
    for(let k=0;k<=bandRows;k++){
      const y=lerp(waistY,top,k/bandRows);
      belt.push(resample(hip(y,.003),n));
      // Separate elastic waistband, with a shorter free length at the top.
      beltW.push(arcLength(hip(y,0),width,depth)*lerp(.962,1.02,k/bandRows));
      beltD.push(1.15*(waistY-y));
    }
    fair(belt,0,bandRows);
    // Taper the elastic between the two measured openings. Cut extra
    // axial length to pass over the high hip without overstraining it.
    for(let k=1;k<bandRows;k++)beltW[k]=lerp(beltW[0],beltW.at(-1),k/bandRows);
    const band=grid('cloud-waist-'+key,belt,beltW,beltD,sign,'elastane');
    const curves=[],widths=[],drops=[];
    for(let k=0;k<=upperRows;k++){
      const y=lerp(top,split,k/upperRows);
      curves.push(k===0?belt.at(-1):resample(hip(y,.003),n));
      widths.push(arcLength(hip(y,0),width,depth)*1.02);
      drops.push(top-y);
    }
    const hipWidth=widths.at(-1), legWidth=arcLength(leg(rise,0),width,depth)*1.045;
    const joint=curves.at(-1);
    // Account for longitudinal material around the seat and abdomen. A
    // purely horizontal width increment at the fork leaves a rise much
    // shorter than the distance under the pelvis. The fork extension
    // contributes to this distance, so don't add that part twice.
    const reach=Math.abs(hip(split,0)[0][2]-saddle[2])*depth;
    const extension=legWidth-hipWidth, height=split-rise;
    const extra=Math.hypot(height,Math.sqrt(Math.max(0,reach**2-extension**2)))-height;
    // Taper the fork allowance to zero slope and curvature at the side.
    const allowance=j=>extra*(1-j/n)**5*(1+5*j/n);
    const forkFraction=t=>t===1?1:1-Math.cos(t*PI/2);
    for(let k=1;k<=saddleRows;k++){
      const t=k/saddleRows, y=lerp(split,rise,t);
      const centre=t===1?saddle.slice():blend(joint[0],saddle,forkFraction(t));
      centre[1]=y;
      const line=leg(y,gap(y));
      line[0]=centre;
      const half=resample(support(line,sign),n);
      curves.push(half);
      widths.push(lerp(hipWidth,legWidth,forkFraction(t)));
      drops.push(top-y);
    }
    const turn=.009;
    for(let k=1;k<=legRows+2;k++){
      const y=k<=legRows?lerp(rise,bottom+turn,k/legRows):bottom+turn*(legRows+2-k)/2;
      curves.push(resample(leg(y,gap(y)),n));
      widths.push(legWidth);
      drops.push(top-y);
    }
    fair(curves,0,crotch);
    fair(curves,crotch,hemRow);
    const panel=grid('cloud-'+key,curves,widths,drops,sign,'cotton');
    for(let i=upperRows+1;i<=last;i++){
      const fraction=forkFraction(Math.min(1,(i-upperRows)/saddleRows));
      for(let j=0;j<=n;j++)panel.uv[i*cols+j][0]+=fraction*allowance(j);
    }
    panel.grain='warp along outseam';
    panel.measurements={hipWidth,legWidth,waistWidth:widths[0],rise:top-rise,inseam:rise-bottom,
      reach,extension,extra};
    // Turn the cotton edge to the inside and sew through the parent cloth.
    const fold=[curves[last]], fd=[0], fw=[legWidth];
    let priorT=0,priorOffset=0;
    const threadSpan=.001;
    for(const [t,offset] of [[.18,.0015],[.5,.0015],[.82,.0015],[1,threadSpan]]){
      const sec=body.section(bottom+t*turn,region(side));
      const pts=curves[last].map((v,j)=>{
        const q=t===1?curves[hemRow][j]:blend(v,curves[hemRow][j],t);
        const dx=q[0]-sec.x,dz=q[2]-sec.z;
        const ratio=offset/Math.hypot(dx,dz);
        return [q[0]-dx*ratio,q[1],q[2]-dz*ratio];
      });
      fd.push(fd.at(-1)+Math.hypot(turn*(t-priorT),offset-priorOffset));
      priorT=t; priorOffset=offset;
      fold.push(pts);fw.push(legWidth);
    }
    const hem=grid('cloud-turnback-'+key,fold,fw,fd,sign,'cotton');
    for(let i=0;i<fold.length;i++)for(let j=0;j<=n;j++)hem.uv[i*cols+j][0]-=allowance(j);
    panels.push(panel,band,hem);
    sew(key+' waistband',panel,row(0),band,row(bandRows));
    sew(key+' hem fold',panel,row(last),hem,row(0),{foldAngle:Math.PI});
    // This stitch pierces the panel interior. Keep the two layers
    // physically apart and in contact discovery, joined by thread only.
    sew(key+' hem stitch',panel,row(hemRow),hem,row(fold.length-1),
      {boundaryJoin:false,slack:threadSpan});
    cuts.set(2*side+face,{panel,band,hem});
  }
  for(const s of [-1,1]){
    const front=cuts.get(2*s+1),rear=cuts.get(2*s-1);
    const left=cuts.get(-2+s),right=cuts.get(2+s);
    const join=(label,a,b,j,from,to)=>sew(label,a,edge(j,from,to),b,edge(j,from,to));
    const legName=s<0?'left':'right', middle=s<0?'rear':'front';
    join(legName+' outseam',front.panel,rear.panel,n,0,last);
    join(legName+' inseam',front.panel,rear.panel,0,crotch,last);
    join(legName+' side waist',front.band,rear.band,n,0,bandRows);
    join(legName+' outer turnback',front.hem,rear.hem,n,0,4);
    join(legName+' inner turnback',front.hem,rear.hem,0,0,4);
    join(middle+' centre rise',left.panel,right.panel,0,0,crotch);
    join(middle+' centre waist',left.band,right.band,0,0,bandRows);
  }
  return {panels,seams};
}
