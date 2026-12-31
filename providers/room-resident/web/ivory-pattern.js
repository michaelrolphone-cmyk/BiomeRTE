// Cut-and-sew sleeveless jersey. All dimensions, including material UVs,
// are metres. Draft once on the enrolled block. Moving skin is a collider,
// never a new material reference or a prescribed garment trajectory.
import {PRESETS} from './textile_presets.js';
const {PI, hypot, min, max, ceil, abs} = Math;
const mix = (a,b,t) => a + (b-a)*t;
const interpolate = (a,b,t) => a.map((u,i) => mix(u,b[i],t));
const distance = (a,b) => hypot(...a.map((x,i) => x-b[i]));
const samples = (n,fn) => Array.from({length:n+1},(_,i) => fn(i/n,i));
function requireCut(test,reason) {
  if (!test) throw new RangeError('Ivory pattern: '+reason);
}

function path(points) {
  const s=[0];
  for (let i=1;i<points.length;i++) s.push(s[i-1]+distance(points[i-1],points[i]));
  const length=s.at(-1);
  requireCut(length>0 && Number.isFinite(length),'invalid contour');
  function at(t) {
    if (t<=0) return points[0].slice();
    if (t>=1) return points.at(-1).slice();
    const d=t*length;
    let lo=0, hi=points.length-1;
    while (hi>lo+1) {
      const mid=(lo+hi)>>1;
      if (d<s[mid]) hi=mid;
      else lo=mid;
    }
    return interpolate(points[lo],points[hi],(d-s[lo])/(s[hi]-s[lo]));
  }
  return {points,length,at};
}

// Ordered around a sagittal shoulder section, in the z,y plane.
function convexHull(points) {
  const cross=(a,b,c) => (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
  function half(sorted) {
    const hull=[];
    for (const p of sorted) {
      while (hull.length>1 && cross(hull.at(-2),hull.at(-1),p)<=0) hull.pop();
      hull.push(p);
    }
    hull.pop();
    return hull;
  }
  points.sort((a,b) => a[0]-b[0] || a[1]-b[1]);
  return half(points).concat(half(points.reverse()));
}

// Exact intersection of the enrolled triangles with a vertical tape
// station. Taking a neighbourhood of skin vertices alone misses long faces.
function shoulderSection(triangles,x,low) {
  const out=[];
  for (const tri of triangles) {
    if (tri[0][1]<low && tri[1][1]<low && tri[2][1]<low) continue;
    for (let i=0;i<3;i++) {
      const a=tri[i], b=tri[(i+1)%3];
      if (a[0]===x) out.push([a[2],a[1]]);
      if ((a[0]-x)*(b[0]-x)<0) {
        const t=(x-a[0])/(b[0]-a[0]);
        out.push([mix(a[2],b[2],t),mix(a[1],b[1],t)]);
      }
    }
  }
  return out;
}

// Taut measuring tape from the front join, over the actual shoulder, to
// the back join. The lower hull is the line between the two join marks.
function shoulderPath(section,a,b,gap) {
  const front=[a[2],a[1]], back=[b[2],b[1]], cloud=[front,back];
  requireCut(front[0]>back[0],'inverted shoulder');
  const line=z=>mix(a[1],b[1],(z-a[2])/(b[2]-a[2]));
  const offsets=gap ? samples(12,t=>[gap*Math.cos(2*PI*t),gap*Math.sin(2*PI*t)]).slice(0,-1) : [[0,0]];
  for (const [z,y] of section) {
    for (const [dz,dy] of offsets) if (y+dy>line(z+dz)+1e-9) cloud.push([z+dz,y+dy]);
  }
  const hull=convexHull(cloud), start=hull.indexOf(front);
  requireCut(start>=0 && hull.includes(back) && hull.length>=3,'no shoulder support');
  const arc=hull.slice(start).concat(hull.slice(0,start));
  requireCut(arc.at(-1)===back,'invalid shoulder section');
  const projected=path(arc);
  return {
    length:hypot(projected.length,b[0]-a[0]),
    at(t) {
      if (t===0) return a.slice();
      if (t===1) return b.slice();
      const [z,y]=projected.at(t);
      return [mix(a[0],b[0],t),y,z];
    }
  };
}

function grid(id,nx,ny,back,create) {
  const panel={id,uv:[],p:[],faces:[],material:'wardrobe'};
  const {uv,p,faces}=panel, stride=nx+1;
  const tri=(a,b,c)=>{
    const [u,v]=uv[a], [s,t]=uv[b], [x,y]=uv[c];
    requireCut((s-u)*(y-v)-(t-v)*(x-u)<0,'folded or degenerate cut in '+id);
    faces.push(back?[a,c,b]:[a,b,c]);
  };
  for (let r=0;r<=ny;r++) for (let c=0;c<=nx;c++) {
    const k=p.length, [cut,placed]=create(c,r);
    requireCut(cut.every(Number.isFinite) && placed.every(Number.isFinite),'non-finite '+id);
    uv.push(cut);
    p.push(placed);
    if (!r || !c) continue;
    const i=k-stride-1, j=i+1, h=k-1;
    if (distance(uv[i],uv[k])<=distance(uv[j],uv[h])) {
      tri(i,j,k); tri(i,k,h);
    } else {
      tri(i,j,h); tri(j,k,h);
    }
  }
  return panel;
}

function garmentBlock(source) {
  const {positions,labels}=source;
  let at=0;
  const parts=labels.map(([name,faces,n])=>{
    const p=positions.slice(at,at+n);
    at+=n;
    return {name,faces,p};
  });
  requireCut(at===positions.length,'source label address mismatch');
  const isTape=/^(Strap|Shoulder tape)/i;
  const isTrim=/hem|bind|bound|trim|edge|piping/i;
  const shell=parts.filter(p=>!isTape.test(p.name) && !isTrim.test(p.name));
  const cloth=shell.flatMap(p=>p.p);
  const tapes=parts.filter(p=>isTape.test(p.name)).flatMap(p=>p.p);
  requireCut(cloth.length && tapes.length,'missing torso or shoulder material');
  const extent=(p,i)=>p.reduce(([lo,hi],q)=>[min(lo,q[i]),max(hi,q[i])],[Infinity,-Infinity]);
  const mid=([a,b])=>(a+b)*.5, span=([a,b])=>b-a;
  const [lo,hi]=extent(cloth,0), x=(lo+hi)/2, z=mid(extent(cloth,2));
  const shoulderY=extent(tapes,1)[1];
  const marks=[-1,1].map(side=>{
    const sideTape=tapes.filter(p=>(p[0]-x)*side>0);
    requireCut(sideTape.length,'missing shoulder tape');
    const summit=extent(sideTape,1)[1];
    const crown=sideTape.filter(p=>p[1]>=summit-.012);
    const xs=extent(crown,0);
    return {center:abs(mid(xs)-x), width:span(xs)};
  });
  const shoulder=(marks[0].center+marks[1].center)/2;
  const tapeWidth=(marks[0].width+marks[1].width)/2;
  requireCut(shoulder>tapeWidth/2 && tapeWidth>0,'invalid shoulder marks');
  const radius=(hi-lo)/2;
  const top=(predicate)=>{
    const points=cloth.filter(([u,,v])=>predicate(abs(u-x),v-z));
    requireCut(points.length,'missing top boundary');
    return extent(points,1)[1];
  };
  const hem=source.hemY;
  // Preserve the owner's original length datum independently of the
  // armhole cut. Leave two strap widths below the shoulder tape join.
  const lengthDatum=top((d,v)=>d>radius*.55 && abs(v)<.15*radius);
  const side=min(lengthDatum,extent(tapes,1)[0] - 2*tapeWidth);
  const neck=[1,-1].map(sign=>top((d,v)=>d<radius*.12 && v*sign>0));
  const join=[1,-1].map(sign=>top((d,v)=>abs(d-shoulder)<tapeWidth && v*sign>0));
  const hemTrim=parts.filter(q=>isTrim.test(q.name) && mid(extent(q.p,1))<mid(extent(cloth,1)));
  const binding=hemTrim.length?span(extent(hemTrim.flatMap(q=>q.p),1)):.009;
  const count=filter=>parts.filter(filter).reduce((n,p)=>n+p.faces,0);
  return {lengthDatum,side,neck,join,hem,shoulder,shoulderY,tapeWidth,binding,
    sourceFaces:count(()=>true),tapeFaces:count(p=>isTape.test(p.name)),trimFaces:count(p=>hemTrim.includes(p))};
}

// A measuring tape between side seams, parameterised by arc length.
// Use the actual contours only for measurements and dressing. The cut
// below interpolates bust, waist and hem stations as a flat block.
function sectionPaths(section,clearance) {
  const left=section.point(-PI/2,clearance), right=section.point(PI/2,clearance);
  return [false,true].map(back=>path(samples(128,(t,i)=>{
    if (!i) return left;
    if (i===128) return right;
    return section.point(back ? -PI/2-PI*t : -PI/2+PI*t,clearance);
  })));
}
function gradedLength(curve,w,d) {
  let length=0;
  for (let i=1;i<curve.points.length;i++) {
    const a=curve.points[i-1], b=curve.points[i];
    length+=hypot((a[0]-b[0])*w,(a[2]-b[2])*d);
  }
  return length;
}
function seam(seams,name,a,ai,b,bi) {
  requireCut(ai.length===bi.length && ai.length>=2,'unpaired '+name);
  seams.push({name,a:[a.id,ai],b:[b.id,bi]});
}

// Two binding strips. Stagger their joins onto the back to avoid a
// four-way seam with the body side seams. Strips are cut across the knit
// so the more compliant weft follows the circumference.
function bindHem(panels,seams,body,binding,rows,hemY,clearance,nx) {
  const [front,back]=panels;
  const k=Math.floor(nx/4);
  const ids=(a,b)=>Array.from({length:abs(b-a)+1},(_,i)=>a+Math.sign(b-a)*i);
  const runs=[
    [[back,ids(k,0)],[front,ids(0,nx)],[back,ids(nx,nx-k)]],
    [[back,ids(nx-k,k)]]
  ];
  const rings=samples(rows,t=>sectionPaths(body.section(hemY+t*binding,'torso'),clearance));
  const strips=runs.map((run,i)=>{
    const columns=[];
    for (const [panel,vertices] of run) {
      for (const j of vertices.slice(columns.length?1:0)) {
        const that=panel.uv[j];
        const last=columns.at(-1);
        columns.push({panel,j,s:last?last.s+distance(that,panel.uv[j+(panel===front?-1:1)]):0});
      }
    }
    const n=columns.length-1;
    const strip=grid('ivory-binding-'+i,n,rows,false,(c,r)=>{
      const {panel,j,s}=columns[c];
      const t=(panel.uv[j][1]-panel.uv[0][1])/(panel.uv[nx][1]-panel.uv[0][1]);
      const pt=r===rows?panel.p[j].slice():rings[r][panel===front?0:1].at(t);
      return [[binding*r/rows,s],pt];
    });
    let start=rows*(n+1);
    for (const [index,[piece,edge]] of run.entries()) {
      seam(seams,'bind-'+i+'-'+index,strip,ids(start,start+edge.length-1),piece,edge);
      start+=edge.length-1;
    }
    panels.push(strip);
    return {strip,left:samples(rows,(_,r)=>r*(n+1)),right:samples(rows,(_,r)=>r*(n+1)+n)};
  });
  for (const [i,s] of strips.entries()) {
    const other=strips[1-i];
    seam(seams,'binding-join-'+i,s.strip,s.right,other.strip,other.left);
  }
}

export function ivoryPattern({body,axes=[1,1,1],source,placementLayout=null}) {
  requireCut(axes.length===3 && axes.every(x=>Number.isFinite(x)&&x>0),'invalid grade');
  const [width,length,depth]=axes;
  const block=garmentBlock(source);
  const {side,hem,neck,join,shoulder,tapeWidth,binding,sourceFaces,tapeFaces,trimFaces}=block;
  const hemY=block.lengthDatum-(block.lengthDatum-hem)*length;
  const baseY=hemY+binding;
  const height=side-baseY;
  requireCut(binding>0 && height>0 && min(...neck,...join)>baseY,'length leaves no room above hem binding');
  const clearance=.0045;
  const memo=new Map();
  function section(y) {
    if (!memo.has(y)) memo.set(y,body.section(y,'torso'));
    return memo.get(y);
  }
  // Split front and back at the bust. Keep the difference between their
  // widths as an across-front adjustment, with equal side-seam shaping.
  const stations=samples(6,t=>{
    const y=mix(baseY,side,t);
    const arcs=sectionPaths(section(y),0);
    const graded=arcs.map(p=>gradedLength(p,width,depth));
    const bodyGirth=arcs[0].length+arcs[1].length;
    const circumference=graded[0]+graded[1];
    return {y,bodyGirth,graded,circumference};
  });
  // Zero ease on the neutral jersey block. A smaller or larger requested
  // girth introduces negative or positive ease in the cut, not the skin.
  const chest=stations.slice(3).reduce((hi,s)=>s.circumference>=hi.circumference?s:hi);
  const bust=chest.graded, half=chest.circumference/2;
  const waist=stations.filter(s=>s.y<=chest.y).reduce((lo,s)=>s.circumference<lo.circumference?s:lo);
  const hemWidth=stations[0].circumference/2;
  const crossTape=tapeWidth*width, pitch=.006;
  // Equal or finer than the authored article, including at the short
  // setting. Keep rows on the material when changing only its length.
  const nTop=ceil(half/pitch);
  const nRow=ceil((side-hem-binding)/pitch);
  const refine=max(1,Math.sqrt(sourceFaces/(4*nTop*nRow)));
  const tapeCols=placementLayout?.tapeCols??max(2,ceil(crossTape*refine/pitch));
  const nx=placementLayout?.nx??max(2*tapeCols+8,ceil(nTop*refine/2)*2);
  const rows=placementLayout?.rows??max(3,ceil(nRow*refine),ceil(height/pitch),ceil(sourceFaces/(4*nx)));
  const freeCols=(nx-2*tapeCols)/2;
  const sideCols=placementLayout?.sideCols??max(2,min(freeCols-2,Math.round(freeCols*(.5-shoulder*width/half)*2)));
  const stride=nx+1, panels=[], seams=[];
  const top=max(side,...neck,...join);
  const sections=samples(ceil((top-baseY)/pitch),t=>sectionPaths(section(mix(baseY,top,t)),clearance));
  // A loose knit bridges short changes of curvature. Fair the dressing
  // rails over neighbouring tape stations, keeping both endpoints fixed.
  for(let pass=0;pass<2;pass++){
    const last=sections.slice();
    for(let j=1;j<last.length-1;j++){
      sections[j]=last[j].map((a,f)=>path(a.points.map((p,i)=>
        interpolate(p,interpolate(last[j-1][f].points[i],last[j+1][f].points[i],.5),.5))));
    }
  }
  function at(y,face,t) {
    const h=(y-baseY)/(top-baseY)*(sections.length-1);
    const a=max(0,min(sections.length-2,Math.floor(h)));
    const q=interpolate(sections[a][face].at(t),sections[a+1][face].at(t),h-a);
    return body.dressingPoint?.(q,PRESETS.wardrobe.thickness)??q;
  }
  const limit=min(chest.y,...join,...neck);
  const waistY=min(waist.y,limit);
  function halfWidth(y) {
    if (y>=limit) return half;
    if (waistY===limit) return mix(hemWidth,half,(y-baseY)/(limit-baseY));
    const middle=waist.circumference/2;
    return y<waistY ? mix(hemWidth,middle,(y-baseY)/(waistY-baseY)) :
      mix(middle,half,(y-waistY)/(limit-waistY));
  }
  const frontBack=[false,true].map((back,f)=>{
    const across=bust[f];
    const shoulderCenter=min(shoulder*width,across/2-crossTape/2-sideCols*pitch/refine*.6);
    const outer=across/2-shoulderCenter-crossTape/2;
    const inner=outer+crossTape;
    requireCut(outer>0 && inner<across/2,'no room for armholes and neck');
    const cuts=samples(nx,(_,c)=>{
      const j=min(c,nx-c);
      const fromEdge=j<=sideCols?outer*j/sideCols:j<=sideCols+tapeCols?
        outer+crossTape*(j-sideCols)/tapeCols:mix(inner,across/2,(j-sideCols-tapeCols)/(nx/2-sideCols-tapeCols));
      const curve=(a,b,t)=>mix(a,b,.5-.5*Math.cos(PI*t));
      const y=j<sideCols?curve(side,join[f],j/sideCols):j<=sideCols+tapeCols?
        join[f]:curve(join[f],neck[f],(j-sideCols-tapeCols)/(nx/2-sideCols-tapeCols));
      return {t:c<=nx/2 ? fromEdge/across : 1-fromEdge/across,y};
    });
    // Measure vertical balance under the strap. Spread the extra front
    // length across the bust, tapering to zero at both sewn side edges.
    // The front and rear side lengths and all strap notches still match.
    const marks=sections.map(r=>r[f].at(.5-shoulderCenter/across)),excess=[0];
    for(let i=1;i<marks.length;i++)
      excess.push(excess.at(-1)+distance(marks[i-1],marks[i])-(marks[i][1]-marks[i-1][1]));
    function balance(u,t){
      if(back)return 0;
      const h=u/(top-baseY)*(marks.length-1),i=min(Math.floor(h),marks.length-2);
      return mix(excess[i],excess[i+1],h-i)*min(1,min(t,1-t)*across/outer);
    }
    const piece=grid('ivory-'+(back?'back':'front'),nx,rows,back,(c,r)=>{
      const {t,y}=cuts[c];
      const u=(y-baseY)*r/rows;
      const span=halfWidth(baseY+u)+across-half;
      return [[u+balance(u,t),(t-.5)*span],at(baseY+u,f,t)];
    });
    panels.push(piece);
    return piece;
  });
  const [front,back]=frontBack;
  for (const [label,c] of [['R',0],['L',nx]]) {
    const ids=samples(rows,(_,r)=>r*stride+c);
    seam(seams,'side-'+label,front,ids,back,ids);
  }
  const straps=[],strapRows={};
  for (const [label,start] of [['R',sideCols],['L',nx-sideCols-tapeCols]]) {
    const edge=samples(tapeCols,(_,i)=>rows*stride+start+i);
    const shoulderCuts=edge.map(i=>{
      const a=front.p[i], b=back.p[i], low=min(a[1],b[1])-clearance;
      const near=shoulderSection(body.triangles,a[0],low);
      if (a[0]!==b[0]) near.push(...shoulderSection(body.triangles,b[0],low));
      return near;
    });
    const routes=gap=>edge.map((i,k)=>shoulderPath(shoulderCuts[k],front.p[i],back.p[i],gap));
    const rails=routes(clearance), relaxed=routes(0);
    const stripLength=relaxed.reduce((s,p)=>s+p.length,0)/relaxed.length;
    const nr=placementLayout?.strapRows?.[label]??max(3,ceil(stripLength*refine/pitch),ceil(tapeFaces/(4*tapeCols)));strapRows[label]=nr;
    const band=grid('ivory-strap-'+label,tapeCols,nr,false,(c,r)=>
      [[stripLength*r/nr,crossTape*c/tapeCols],rails[c].at(r/nr)]);
    panels.push(band);
    seam(seams,'front-strap-'+label,front,edge,band,samples(tapeCols,(_,c)=>c));
    seam(seams,'back-strap-'+label,back,edge,band,samples(tapeCols,(_,c)=>nr*(tapeCols+1)+c));
    straps.push({label,width:crossTape,stripLength,overShoulder:rails[Math.floor(tapeCols/2)].length});
  }
  const bindingRows=placementLayout?.bindingRows??max(1,ceil(binding/pitch),ceil(trimFaces/(4*nx)));
  bindHem(panels,seams,body,binding,bindingRows,hemY,clearance,nx);
  for (const station of stations) station.ease=2*halfWidth(station.y)-station.bodyGirth;
  return {panels,seams,layout:{tapeCols,nx,rows,sideCols,bindingRows,strapRows},measurements:{block,axes,hemY,side,stations,bust,straps,binding,clearance}};
}
